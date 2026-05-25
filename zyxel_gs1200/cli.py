"""Typer + Rich CLI for managing the Zyxel GS1200-8 switch.

Command groups: ``status``, ``vlan``, ``qos``, ``igmp``, ``trunk``, ``mirror``,
``port``. Every config-changing command supports ``--dry-run`` (print the exact
CGI payload, send nothing) and ``--yes`` (skip the confirmation prompt).
"""

from __future__ import annotations

import math
import signal
import time
from collections import deque
from typing import Any, Optional

import typer
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

from .client import GS1200Client, Gs1200Error
from .config import FIRMWARES, SwitchConfig, load_config
from .jsparse import (
    bitmap_to_ports,
    hex_mask,
    parse_js,
    ports_to_bitmap,
    to_int,
)

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(
    help="Manage a Zyxel GS1200-8 web-managed switch (v1 firmware).",
    no_args_is_help=True,
    add_completion=False,
)
vlan_app = typer.Typer(help="802.1Q VLAN configuration.", no_args_is_help=True)
qos_app = typer.Typer(help="Quality of Service (queues/weights).", no_args_is_help=True)
igmp_app = typer.Typer(help="IGMP snooping.", no_args_is_help=True)
trunk_app = typer.Typer(help="Static link aggregation (LAG).", no_args_is_help=True)
mirror_app = typer.Typer(help="Port mirroring.", no_args_is_help=True)
port_app = typer.Typer(help="Per-port admin state.", no_args_is_help=True)
app.add_typer(vlan_app, name="vlan")
app.add_typer(qos_app, name="qos")
app.add_typer(igmp_app, name="igmp")
app.add_typer(trunk_app, name="trunk")
app.add_typer(mirror_app, name="mirror")
app.add_typer(port_app, name="port")

DIRECTIONS = {"ingress": 1, "egress": 2, "both": 3}
DIRECTION_NAMES = {v: k for k, v in DIRECTIONS.items()}
HASH_ALGS = {"sa-da": 0, "da": 1, "sa": 2}
HASH_NAMES = {0: "MAC SA & DA", 1: "MAC DA", 2: "MAC SA"}


# --------------------------------------------------------------------------- #
# Shared plumbing
# --------------------------------------------------------------------------- #
@app.callback()
def main(
    ctx: typer.Context,
    config: Optional[str] = typer.Option(
        None,
        "--config",
        "-c",
        help="Path to the YAML credentials file "
        "(default ~/.config/switch/zyxel.gs1200.yaml or $ZYXEL_GS1200_CONFIG).",
    ),
    firmware: Optional[str] = typer.Option(
        None,
        "--firmware",
        "-f",
        help="Login protocol: 'secure' (Patch 3+ token-cookie login) or "
        "'legacy' (pre-Patch-3). Overrides the config file's 'firmware' key.",
    ),
) -> None:
    if firmware is not None and firmware.lower() not in FIRMWARES:
        raise typer.BadParameter(f"--firmware must be one of {', '.join(FIRMWARES)}")
    ctx.obj = {
        "config_path": config,
        "firmware": firmware.lower() if firmware else None,
    }


def _cfg(ctx: typer.Context) -> SwitchConfig:
    try:
        return load_config(ctx.obj.get("config_path"))
    except (FileNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Config error:[/] {exc}")
        raise typer.Exit(code=2)


def _firmware(ctx: typer.Context, cfg: SwitchConfig) -> str:
    """Resolve the login protocol: CLI flag > config key > default."""
    return ctx.obj.get("firmware") or cfg.firmware


def _client(ctx: typer.Context) -> GS1200Client:
    cfg = _cfg(ctx)
    return GS1200Client(cfg.ipaddress, cfg.password, firmware=_firmware(ctx, cfg))


def _read(ctx: typer.Context, *files: str) -> dict[str, Any]:
    """Log in, fetch and parse one or more ``*_data.js`` files, log out."""
    merged: dict[str, Any] = {}
    try:
        with _client(ctx) as c:
            for f in files:
                merged.update(parse_js(c.get_js(f)))
    except (Gs1200Error, OSError) as exc:
        err_console.print(f"[red]Switch error:[/] {exc}")
        raise typer.Exit(code=1)
    return merged


def _apply(
    ctx: typer.Context,
    endpoint: str,
    payload: dict[str, Any],
    summary,
    *,
    yes: bool,
    dry_run: bool,
) -> None:
    """Show the intended change, then confirm + POST (unless dry-run)."""
    console.print(summary)
    table = Table("field", "value", title=f"POST /{endpoint}", title_style="bold")
    for k, v in payload.items():
        table.add_row(str(k), str(v))
    console.print(table)

    if dry_run:
        console.print("[yellow]Dry run — nothing was sent to the switch.[/]")
        return
    if not yes and not typer.confirm("Apply this change to the switch?"):
        raise typer.Abort()
    try:
        with _client(ctx) as c:
            c.post_cgi(endpoint, payload)
    except (Gs1200Error, OSError) as exc:
        err_console.print(f"[red]Switch error:[/] {exc}")
        raise typer.Exit(code=1)
    console.print("[green]✓ Change applied.[/]")


def _parse_ports(spec: Optional[str], num_ports: int) -> list[int]:
    """Parse '1,2,5-7' into a sorted unique list of 1-based port numbers."""
    if not spec:
        return []
    ports: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = (int(x) for x in part.split("-", 1))
            ports.update(range(lo, hi + 1))
        else:
            ports.add(int(part))
    for p in ports:
        if not 1 <= p <= num_ports:
            raise typer.BadParameter(f"port {p} out of range 1-{num_ports}")
    return sorted(ports)


def _port_counters(link_data: dict[str, Any], n: int) -> list[tuple[int, int]]:
    """Per-port cumulative (rx, tx) traffic counters from ``link_data.js``.

    The ``65432`` / ``256`` columns in each ``Stats`` row are constants, not
    counters, so the totals sum the data-carrying columns (see ``status``).
    """
    stats = link_data.get("Stats", [])
    out: list[tuple[int, int]] = []
    for i in range(n):
        if i < len(stats) and len(stats[i]) >= 11:
            s = [int(x) for x in stats[i]]
            tx = s[1] + s[2] + s[3]
            rx = s[6] + s[7] + s[8] + s[10]
            out.append((rx, tx))
        else:
            out.append((0, 0))
    return out


_BLOCKS = "▁▂▃▄▅▆▇█"


def _sparkline(values: list[float], width: int) -> str:
    """Render the most recent ``width`` values as unicode block characters."""
    recent = values[-width:]
    if not recent:
        return ""
    peak = max(recent)
    if peak <= 0:
        return _BLOCKS[0] * len(recent)
    out = []
    for v in recent:
        level = int(round((v / peak) * (len(_BLOCKS) - 1)))
        out.append(_BLOCKS[max(0, min(level, len(_BLOCKS) - 1))])
    return "".join(out)


def _human_rate(bytes_per_s: float) -> str:
    """Format a byte/second rate as B/s, KB/s, MB/s or GB/s."""
    rate = float(bytes_per_s)
    for unit in ("B", "KB", "MB", "GB"):
        if rate < 1024 or unit == "GB":
            return f"{rate:.0f} {unit}/s" if unit == "B" else f"{rate:.1f} {unit}/s"
        rate /= 1024
    return f"{rate:.1f} GB/s"


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #
@app.command()
def status(ctx: typer.Context) -> None:
    """Show system info and live per-port link status."""
    data = _read(ctx, "system_data.js", "link_data.js")
    n = to_int(data.get("Max_port", 8))

    info = Table.grid(padding=(0, 2))
    info.add_column(style="bold")
    info.add_column()
    info.add_row("Model", str(data.get("model_name", "?")))
    info.add_row("Firmware", str(data.get("sys_fmw_ver", "?")))
    info.add_row("IP", str(data.get("sys_IP", "?")))
    info.add_row("MAC", str(data.get("sys_MAC", "?")))
    info.add_row("Loop status", str(data.get("loop", "?")))
    console.print(Panel(info, title="System", expand=False))

    status_list = data.get("portstatus", [])
    speed_list = data.get("speed", [])
    loop_list = data.get("loop_status", [])
    counters = _port_counters(data, n)

    table = Table(title="Ports")
    table.add_column("Port", justify="right")
    table.add_column("Link")
    table.add_column("Speed")
    table.add_column("Loop")
    table.add_column("RX", justify="right")
    table.add_column("TX", justify="right")
    for i in range(n):
        up = status_list[i] == "Up" if i < len(status_list) else False
        link = "[green]Up[/]" if up else "[dim]Down[/]"
        speed = speed_list[i] if up and i < len(speed_list) else "-"
        loop = loop_list[i] if i < len(loop_list) else "-"
        rx, tx = counters[i]
        table.add_row(str(i + 1), link, str(speed), str(loop), str(rx), str(tx))
    console.print(table)


@app.command()
def monitor(
    ctx: typer.Context,
    interval: float = typer.Option(
        3.0, "--interval", "-i", help="Seconds between polls."
    ),
    window: float = typer.Option(
        600.0, "--window", "-w", help="History window kept in memory, in seconds."
    ),
    width: int = typer.Option(
        60, "--width", help="Maximum sparkline width (characters)."
    ),
) -> None:
    """Live per-port RX/TX traffic graphs (rolling history). Ctrl-C to stop."""
    if interval <= 0:
        raise typer.BadParameter("--interval must be > 0")
    maxlen = max(2, math.ceil(window / interval))

    cfg = _cfg(ctx)
    rx_hist: list[deque[float]] = []
    tx_hist: list[deque[float]] = []
    prev: Optional[list[tuple[int, int]]] = None
    prev_t: Optional[float] = None

    def render(n: int, status_list: list, speed_list: list) -> Table:
        table = Table(
            title=f"Traffic — poll {interval:g}s, window {window / 60:g}min "
            f"(Ctrl-C to stop)"
        )
        table.add_column("Port", justify="right")
        table.add_column("Link")
        table.add_column("RX rate", justify="right")
        table.add_column("RX graph")
        table.add_column("TX rate", justify="right")
        table.add_column("TX graph")
        for i in range(n):
            up = status_list[i] == "Up" if i < len(status_list) else False
            link = "[green]Up[/]" if up else "[dim]Down[/]"
            if rx_hist[i]:
                rx_rate = _human_rate(rx_hist[i][-1])
                tx_rate = _human_rate(tx_hist[i][-1])
                rx_g = f"[cyan]{_sparkline(list(rx_hist[i]), width)}[/]"
                tx_g = f"[magenta]{_sparkline(list(tx_hist[i]), width)}[/]"
            else:
                rx_rate = tx_rate = "—"
                rx_g = tx_g = ""
            table.add_row(str(i + 1), link, rx_rate, rx_g, tx_rate, tx_g)
        return table

    # Make SIGTERM behave like Ctrl-C so the context manager still logs out
    # (otherwise a killed monitor leaves the switch's single session locked
    # until its idle timeout expires).
    def _on_term(signum, frame):  # noqa: ANN001
        raise KeyboardInterrupt

    old_term = signal.signal(signal.SIGTERM, _on_term)
    try:
        with GS1200Client(
            cfg.ipaddress, cfg.password, firmware=_firmware(ctx, cfg)
        ) as c:
            sys_data = parse_js(c.get_js("system_data.js"))
            n = to_int(sys_data.get("Max_port", 8))
            rx_hist = [deque(maxlen=maxlen) for _ in range(n)]
            tx_hist = [deque(maxlen=maxlen) for _ in range(n)]

            with Live(console=console, screen=False, auto_refresh=False) as live:
                while True:
                    try:
                        link = parse_js(c.get_js("link_data.js"))
                    except (Gs1200Error, OSError):
                        # one re-login attempt before giving up on a blip
                        c.logged_in = False
                        c.login()
                        link = parse_js(c.get_js("link_data.js"))

                    now = time.monotonic()
                    counters = _port_counters(link, n)
                    if prev is not None and prev_t is not None:
                        dt = now - prev_t
                        for i in range(n):
                            d_rx = max(0, counters[i][0] - prev[i][0])
                            d_tx = max(0, counters[i][1] - prev[i][1])
                            rx_hist[i].append(d_rx / dt if dt > 0 else 0.0)
                            tx_hist[i].append(d_tx / dt if dt > 0 else 0.0)
                    prev, prev_t = counters, now

                    live.update(
                        render(n, link.get("portstatus", []), link.get("speed", [])),
                        refresh=True,
                    )
                    time.sleep(interval)
    except KeyboardInterrupt:
        console.print("[dim]monitor stopped.[/]")
    except (Gs1200Error, OSError) as exc:
        err_console.print(f"[red]Switch error:[/] {exc}")
        raise typer.Exit(code=1)
    finally:
        signal.signal(signal.SIGTERM, old_term)


# --------------------------------------------------------------------------- #
# VLAN
# --------------------------------------------------------------------------- #
@vlan_app.command("list")
def vlan_list(ctx: typer.Context) -> None:
    """List 802.1Q VLANs and per-port membership/PVID."""
    data = _read(ctx, "VLAN_1Q_List_data.js")
    n = to_int(data.get("port_nums", 8))
    qvlans = data.get("qvlans", [])
    pvids = data.get("pvids", [])

    table = Table(title="802.1Q VLANs")
    table.add_column("VID", justify="right")
    for i in range(n):
        table.add_column(str(i + 1), justify="center")
    for row in qvlans:
        vid, member_hex, tag_hex = row[0], row[1], row[2]
        member = to_int(member_hex)
        tagged = to_int(tag_hex)
        cells = [str(vid)]
        for i in range(n):
            if not (member >> i) & 1:
                cells.append("[dim]·[/]")
            elif (tagged >> i) & 1:
                cells.append("[orange3]T[/]")
            else:
                cells.append("[green]U[/]")
        table.add_row(*cells)
    console.print(table)
    console.print("[dim]U = untagged egress, T = tagged egress, · = non-member[/]")
    if pvids:
        console.print(
            "PVIDs: "
            + "  ".join(f"p{i + 1}={pvids[i]}" for i in range(min(n, len(pvids))))
        )


@vlan_app.command("create")
def vlan_create(
    ctx: typer.Context,
    vid: int = typer.Option(..., "--vid", help="VLAN ID (1-4094)."),
    untagged: Optional[str] = typer.Option(
        None, "--untagged", help="Untagged egress ports, e.g. '1,2,5-6'."
    ),
    tagged: Optional[str] = typer.Option(
        None, "--tagged", help="Tagged egress ports, e.g. '3,4'."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Create or modify a VLAN (posts member + tagged port bitmaps)."""
    if not 1 <= vid <= 4094:
        raise typer.BadParameter("VID must be 1-4094")
    n = 8
    untag_ports = _parse_ports(untagged, n)
    tag_ports = _parse_ports(tagged, n)
    overlap = set(untag_ports) & set(tag_ports)
    if overlap:
        raise typer.BadParameter(f"ports {sorted(overlap)} cannot be both tagged and untagged")
    members = sorted(set(untag_ports) | set(tag_ports))
    if not members:
        raise typer.BadParameter("specify at least one --tagged or --untagged port")

    lplist = ports_to_bitmap(members)
    tpbmp = ports_to_bitmap(tag_ports)
    payload = {"vid": vid, "lplist": hex_mask(lplist), "tpbmp": hex_mask(tpbmp)}

    summary = Panel(
        f"VLAN [bold]{vid}[/]\n"
        f"untagged: {untag_ports or '-'}\n"
        f"tagged:   {tag_ports or '-'}",
        title="Create / modify VLAN",
        expand=False,
    )
    _apply(ctx, "vlan_new.cgi", payload, summary, yes=yes, dry_run=dry_run)


@vlan_app.command("delete")
def vlan_delete(
    ctx: typer.Context,
    vid: int = typer.Option(..., "--vid", help="VLAN ID to delete."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Delete a VLAN."""
    payload = {"del_vid": vid}
    summary = Panel(f"Delete VLAN [bold red]{vid}[/]", expand=False)
    _apply(ctx, "vlan_del.cgi", payload, summary, yes=yes, dry_run=dry_run)


@vlan_app.command("pvid")
def vlan_pvid(
    ctx: typer.Context,
    port: int = typer.Option(..., "--port", help="Port number (1-based)."),
    vid: int = typer.Option(..., "--vid", help="PVID to assign to the port."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Set a port's PVID (default VLAN for untagged ingress)."""
    data = _read(ctx, "VLAN_1Q_List_data.js")
    n = to_int(data.get("port_nums", 8))
    pvids = [to_int(x) for x in data.get("pvids", [1] * n)][:n]
    while len(pvids) < n:
        pvids.append(1)
    if not 1 <= port <= n:
        raise typer.BadParameter(f"port out of range 1-{n}")
    old = pvids[port - 1]
    pvids[port - 1] = vid
    payload = {f"pvid{i}": pvids[i] for i in range(n)}
    summary = Panel(
        f"Port [bold]{port}[/] PVID: {old} → [green]{vid}[/]", expand=False
    )
    _apply(ctx, "pvid_set.cgi", payload, summary, yes=yes, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# QoS
# --------------------------------------------------------------------------- #
def _qos_state(ctx: typer.Context) -> dict[str, Any]:
    return _read(ctx, "qos_data.js")


@qos_app.command("show")
def qos_show(ctx: typer.Context) -> None:
    """Show QoS mode, priority→queue mapping and queue weights."""
    d = _qos_state(ctx)
    mode = to_int(d.get("QoS_Type", 1))
    qcount = to_int(d.get("QueueCount", 4))
    mode_name = "port-based" if mode == 1 else "802.1p"
    console.print(
        Panel(
            f"Mode: [bold]{mode_name}[/]   Queues: {qcount}   "
            f"Scheduler weights: {d.get('weight_1p', [])}",
            title="QoS",
            expand=False,
        )
    )
    if mode == 1:
        pri = d.get("QoSPb_pri", [])
        table = Table(title="Port → queue")
        table.add_column("Port", justify="right")
        table.add_column("Queue", justify="right")
        for i, q in enumerate(pri):
            table.add_row(str(i + 1), str(q))
    else:
        pri = d.get("QoS1P_pri", [])
        table = Table(title="802.1p priority → queue")
        table.add_column("Priority", justify="right")
        table.add_column("Queue", justify="right")
        for i, q in enumerate(pri):
            table.add_row(str(i), str(q))
    console.print(table)


@qos_app.command("mode")
def qos_mode(
    ctx: typer.Context,
    mode: str = typer.Option(
        ..., "--mode", help="QoS mode: 'port-based' or '802.1p'."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Switch between port-based and 802.1p QoS."""
    mapping = {"port-based": 1, "port": 1, "802.1p": 2, "1p": 2, "dot1p": 2}
    if mode not in mapping:
        raise typer.BadParameter("mode must be 'port-based' or '802.1p'")
    value = mapping[mode]
    payload = {"RadioGroup1": value}
    name = "port-based" if value == 1 else "802.1p"
    summary = Panel(f"Set QoS mode → [bold]{name}[/]", expand=False)
    _apply(ctx, "qos_type_set.cgi", payload, summary, yes=yes, dry_run=dry_run)


@qos_app.command("map")
def qos_map(
    ctx: typer.Context,
    index: int = typer.Option(
        ...,
        "--index",
        help="Port (1-based) in port-based mode, or 802.1p priority (0-7) in 802.1p mode.",
    ),
    queue: int = typer.Option(..., "--queue", help="Target queue (0-based)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Map a port (port-based) or 802.1p priority to an egress queue."""
    d = _qos_state(ctx)
    mode = to_int(d.get("QoS_Type", 1))
    qcount = to_int(d.get("QueueCount", 4))
    if not 0 <= queue < qcount:
        raise typer.BadParameter(f"queue must be 0-{qcount - 1}")

    if mode == 1:
        pri = [to_int(x) for x in d.get("QoSPb_pri", [])]
        slot = index - 1  # 1-based port
        label = f"port {index}"
        endpoint = "qospb_weight_set.cgi"
    else:
        pri = [to_int(x) for x in d.get("QoS1P_pri", [])]
        slot = index  # 0-based priority
        label = f"802.1p priority {index}"
        endpoint = "qos1p_weight_set.cgi"
    if not 0 <= slot < len(pri):
        raise typer.BadParameter(f"--index out of range for current mode")

    old = pri[slot]
    pri[slot] = queue
    weights = [to_int(x) for x in d.get("weight_1p", [1, 2, 4, 8])]
    payload: dict[str, Any] = {f"radiobutton{i}": pri[i] for i in range(len(pri))}
    payload.update({f"select{j}": weights[j] for j in range(qcount)})

    summary = Panel(f"{label} → queue {old} → [green]{queue}[/]", expand=False)
    _apply(ctx, endpoint, payload, summary, yes=yes, dry_run=dry_run)


@qos_app.command("weight")
def qos_weight(
    ctx: typer.Context,
    queue: int = typer.Option(..., "--queue", help="Queue (0-based)."),
    weight: int = typer.Option(..., "--weight", help="Scheduler weight (e.g. 1,2,4,8)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Set a queue's WRR scheduler weight."""
    d = _qos_state(ctx)
    mode = to_int(d.get("QoS_Type", 1))
    qcount = to_int(d.get("QueueCount", 4))
    if not 0 <= queue < qcount:
        raise typer.BadParameter(f"queue must be 0-{qcount - 1}")
    weights = [to_int(x) for x in d.get("weight_1p", [1, 2, 4, 8])]
    old = weights[queue]
    weights[queue] = weight
    if mode == 1:
        pri = [to_int(x) for x in d.get("QoSPb_pri", [])]
        endpoint = "qospb_weight_set.cgi"
    else:
        pri = [to_int(x) for x in d.get("QoS1P_pri", [])]
        endpoint = "qos1p_weight_set.cgi"
    payload: dict[str, Any] = {f"radiobutton{i}": pri[i] for i in range(len(pri))}
    payload.update({f"select{j}": weights[j] for j in range(qcount)})
    summary = Panel(f"Queue {queue} weight: {old} → [green]{weight}[/]", expand=False)
    _apply(ctx, endpoint, payload, summary, yes=yes, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# IGMP snooping
# --------------------------------------------------------------------------- #
@igmp_app.command("show")
def igmp_show(ctx: typer.Context) -> None:
    """Show IGMP snooping configuration."""
    d = _read(ctx, "igmp_data.js")
    sp = to_int(d.get("igmpStaticRouterPort", 0))
    info = Table.grid(padding=(0, 2))
    info.add_column(style="bold")
    info.add_column()
    info.add_row("IGMP snooping", "on" if to_int(d.get("igmp", 0)) else "off")
    info.add_row("Unknown multicast drop", "on" if to_int(d.get("unknow", 0)) else "off")
    info.add_row("Static router port", "auto" if sp == 0 else f"port {sp}")
    console.print(Panel(info, title="IGMP snooping", expand=False))


@igmp_app.command("set")
def igmp_set(
    ctx: typer.Context,
    enable: Optional[bool] = typer.Option(
        None, "--enable/--disable", help="Enable/disable IGMP snooping."
    ),
    unknown_drop: Optional[bool] = typer.Option(
        None, "--unknown-drop/--no-unknown-drop", help="Drop unknown multicast."
    ),
    static_port: Optional[int] = typer.Option(
        None, "--static-port", help="Static router port (0=auto, 1-8)."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Configure IGMP snooping (unspecified options keep their current value)."""
    d = _read(ctx, "igmp_data.js")
    cur_igmp = bool(to_int(d.get("igmp", 0)))
    cur_unknown = bool(to_int(d.get("unknow", 0)))
    cur_sp = to_int(d.get("igmpStaticRouterPort", 0))

    new_igmp = cur_igmp if enable is None else enable
    new_unknown = cur_unknown if unknown_drop is None else unknown_drop
    new_sp = cur_sp if static_port is None else static_port
    if not 0 <= new_sp <= 8:
        raise typer.BadParameter("static-port must be 0 (auto) or 1-8")

    # Checkboxes: present (with their value) when on, omitted when off.
    payload: dict[str, Any] = {"staticport": new_sp}
    if new_igmp:
        payload["igmpenable"] = "igmpenable"
    if new_unknown:
        payload["unknowenable"] = "unknowenable"

    summary = Panel(
        f"IGMP snooping: {'on' if new_igmp else 'off'}\n"
        f"unknown drop:  {'on' if new_unknown else 'off'}\n"
        f"static router port: {'auto' if new_sp == 0 else new_sp}",
        title="IGMP snooping",
        expand=False,
    )
    _apply(ctx, "igmp_type_set.cgi", payload, summary, yes=yes, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# Link aggregation
# --------------------------------------------------------------------------- #
@trunk_app.command("show")
def trunk_show(ctx: typer.Context) -> None:
    """Show link-aggregation (LAG) state."""
    d = _read(ctx, "system_data.js")
    info = Table.grid(padding=(0, 2))
    info.add_column(style="bold")
    info.add_column()
    info.add_row("LAG1 (ports 3-4)", "on" if to_int(d.get("isTrunk0", 0)) else "off")
    info.add_row("LAG2 (ports 7-8)", "on" if to_int(d.get("isTrunk1", 0)) else "off")
    console.print(Panel(info, title="Link aggregation", expand=False))


@trunk_app.command("set")
def trunk_set(
    ctx: typer.Context,
    lag1: Optional[bool] = typer.Option(
        None, "--lag1/--no-lag1", help="LAG group 1 (ports 3 & 4)."
    ),
    lag2: Optional[bool] = typer.Option(
        None, "--lag2/--no-lag2", help="LAG group 2 (ports 7 & 8)."
    ),
    hash_alg: str = typer.Option(
        "sa-da", "--hash", help="Load-balance hash: sa-da | da | sa."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Enable/disable the two static LAG groups (unspecified groups unchanged)."""
    if hash_alg not in HASH_ALGS:
        raise typer.BadParameter("hash must be sa-da, da or sa")
    d = _read(ctx, "system_data.js")
    cur1 = bool(to_int(d.get("isTrunk0", 0)))
    cur2 = bool(to_int(d.get("isTrunk1", 0)))
    new1 = cur1 if lag1 is None else lag1
    new2 = cur2 if lag2 is None else lag2

    payload: dict[str, Any] = {"mac_algorithm": HASH_ALGS[hash_alg]}
    if new1:
        payload["global_g_state0"] = 1
    if new2:
        payload["global_g_state1"] = 1

    summary = Panel(
        f"LAG1 (ports 3-4): {'on' if new1 else 'off'}\n"
        f"LAG2 (ports 7-8): {'on' if new2 else 'off'}\n"
        f"hash: {HASH_NAMES[HASH_ALGS[hash_alg]]}\n"
        f"[dim]Grouped ports must share the same PVID and VLAN membership.[/]",
        title="Link aggregation",
        expand=False,
    )
    _apply(ctx, "static_trunk_set.cgi", payload, summary, yes=yes, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# Port mirroring
# --------------------------------------------------------------------------- #
@mirror_app.command("show")
def mirror_show(ctx: typer.Context) -> None:
    """Show port-mirroring configuration."""
    d = _read(ctx, "mirror_data.js")
    enabled = to_int(d.get("mir_mod", 0)) == 1
    monitor = to_int(d.get("cpt_p", 0)) + 1
    direction = DIRECTION_NAMES.get(to_int(d.get("mode", 3)), "both")
    sources = [i + 1 for i, v in enumerate(d.get("mrd_p", [])) if to_int(v)]
    info = Table.grid(padding=(0, 2))
    info.add_column(style="bold")
    info.add_column()
    info.add_row("Mirroring", "on" if enabled else "off")
    info.add_row("Monitor port", str(monitor))
    info.add_row("Direction", direction)
    info.add_row("Mirrored ports", str(sources) if sources else "-")
    console.print(Panel(info, title="Port mirroring", expand=False))


@mirror_app.command("set")
def mirror_set(
    ctx: typer.Context,
    monitor: int = typer.Option(
        ..., "--monitor", help="Monitor (capture) port, 1-based."
    ),
    source: str = typer.Option(
        ..., "--source", help="Mirrored source ports, e.g. '1,2,5-6'."
    ),
    direction: str = typer.Option(
        "both", "--direction", help="ingress | egress | both."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Enable port mirroring to a monitor port."""
    if direction not in DIRECTIONS:
        raise typer.BadParameter("direction must be ingress, egress or both")
    n = 8
    if not 1 <= monitor <= n:
        raise typer.BadParameter(f"monitor port out of range 1-{n}")
    sources = _parse_ports(source, n)
    if monitor in sources:
        raise typer.BadParameter("monitor port cannot also be a mirrored source port")
    if not sources:
        raise typer.BadParameter("specify at least one --source port")

    payload: dict[str, Any] = {
        "mr_en": 1,
        "mirror_direction": DIRECTIONS[direction],
        "mirroring_port": monitor - 1,
    }
    for p in sources:
        payload[f"mrd{p - 1}"] = p - 1

    summary = Panel(
        f"Monitor port: [bold]{monitor}[/]\n"
        f"Mirrored ports: {sources}\n"
        f"Direction: {direction}",
        title="Enable port mirroring",
        expand=False,
    )
    _apply(ctx, "mirror_set.cgi", payload, summary, yes=yes, dry_run=dry_run)


@mirror_app.command("disable")
def mirror_disable(
    ctx: typer.Context,
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Disable port mirroring."""
    payload = {"mr_en": 0, "mirror_direction": 3, "mirroring_port": 4}
    summary = Panel("Disable port mirroring", expand=False)
    _apply(ctx, "mirror_set.cgi", payload, summary, yes=yes, dry_run=dry_run)


# --------------------------------------------------------------------------- #
# Port admin state
# --------------------------------------------------------------------------- #
@port_app.command("show")
def port_show(ctx: typer.Context) -> None:
    """Show per-port admin (enabled) state."""
    d = _read(ctx, "port_state_data.js")
    n = to_int(d.get("Max_Port", 8))
    state = to_int(d.get("portState", 0))
    table = Table(title="Port admin state")
    table.add_column("Port", justify="right")
    table.add_column("Admin")
    for i in range(n):
        on = (state >> i) & 1
        table.add_row(str(i + 1), "[green]enabled[/]" if on else "[red]disabled[/]")
    console.print(table)


def _port_set_state(ctx: typer.Context, ports: list[int], enable: bool, yes: bool, dry_run: bool) -> None:
    d = _read(ctx, "port_state_data.js")
    n = to_int(d.get("Max_Port", 8))
    state = to_int(d.get("portState", 0))
    flctl = to_int(d.get("portFlctl", 0))
    speeds = [to_int(x) for x in d.get("portSpeed", [0] * n)]
    for p in ports:
        if not 1 <= p <= n:
            raise typer.BadParameter(f"port {p} out of range 1-{n}")
        if enable:
            state |= 1 << (p - 1)
        else:
            state &= ~(1 << (p - 1))
    payload: dict[str, Any] = {"g_port_state": state, "g_port_flwcl": flctl}
    payload.update({f"g_port_speed{i}": speeds[i] for i in range(n)})
    verb = "Enable" if enable else "Disable"
    summary = Panel(f"{verb} port(s) [bold]{ports}[/]", expand=False)
    _apply(ctx, "port_state_set.cgi", payload, summary, yes=yes, dry_run=dry_run)


@port_app.command("enable")
def port_enable(
    ctx: typer.Context,
    ports: str = typer.Argument(..., help="Port(s) to enable, e.g. '3' or '3,4'."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Enable one or more ports."""
    _port_set_state(ctx, _parse_ports(ports, 8), True, yes, dry_run)


@port_app.command("disable")
def port_disable(
    ctx: typer.Context,
    ports: str = typer.Argument(..., help="Port(s) to disable, e.g. '3' or '3,4'."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview, send nothing."),
) -> None:
    """Disable one or more ports."""
    _port_set_state(ctx, _parse_ports(ports, 8), False, yes, dry_run)


if __name__ == "__main__":
    app()
