# Zyxel GS1200-8 CLI

A [Typer](https://typer.tiangolo.com/) + [Rich](https://rich.readthedocs.io/) CLI
for managing a **Zyxel GS1200-8** web-managed gigabit switch from the command line:
802.1Q VLAN, QoS, IGMP snooping, link aggregation and port mirroring.

The GS1200-8 has **no native SNMP**. This tool drives the switch's web interface
directly, so it works on stock firmware with no extra agent. It targets the
GS1200-8 web protocol (login obfuscation + static `*_data.js` state files +
`*.cgi` write endpoints). The separate `(X)GS-1200` **v2** product (RSA login,
`cgi/get.cgi`/`set.cgi`) is **not** supported.

Two GS1200-8 login generations are handled, selected with `firmware:` /
`--firmware`:

- **`secure`** *(default)* — Patch 3 (`V2.00(ABME.3)C0`) and later. Its "web
  access security" update issues a session **`token` cookie** on login; success
  is detected from that cookie.
- **`legacy`** — pre-Patch-3 firmware, which had no token cookie and reports
  login success/failure in the response body.

The password obfuscation is identical across both, so only the login
success-check differs.

## Requirements

- Python 3.10+
- `pip install -r requirements.txt` (`typer`, `rich`, `requests`, `PyYAML`)

## Credentials

Reads `~/.config/switch/zyxel.gs1200.yaml`:

```yaml
ipaddress: 192.168.180.120
password: yourpassword
firmware: secure        # optional: 'secure' (Patch 3+, default) or 'legacy'
```

Override with `--config /path/to/file.yaml` or `$ZYXEL_GS1200_CONFIG`. Override
the login generation per-invocation with `--firmware secure|legacy` (`-f`).

> The switch allows only **one** management session at a time. Close the web UI
> before running write commands, or they may fail with "another session is active".

## Usage

Run as a module from this directory:

```bash
python -m zyxel_gs1200 --help
python -m zyxel_gs1200 status
```

### Read

```bash
python -m zyxel_gs1200 status            # system info + live per-port link table
python -m zyxel_gs1200 monitor           # live per-port RX/TX traffic graphs (Ctrl-C to stop)
python -m zyxel_gs1200 vlan list         # 802.1Q VLAN membership + PVIDs
python -m zyxel_gs1200 qos show
python -m zyxel_gs1200 igmp show
python -m zyxel_gs1200 trunk show
python -m zyxel_gs1200 mirror show
python -m zyxel_gs1200 port show
```

### Write

Every config-changing command supports:

- `--dry-run` — print the exact CGI endpoint and form payload, send nothing.
- `--yes` / `-y` — skip the interactive confirmation prompt.

```bash
# VLANs
python -m zyxel_gs1200 vlan create --vid 100 --untagged 1,2 --tagged 3,4
python -m zyxel_gs1200 vlan delete --vid 100
python -m zyxel_gs1200 vlan pvid --port 5 --vid 100

# QoS
python -m zyxel_gs1200 qos mode --mode 802.1p
python -m zyxel_gs1200 qos map --index 0 --queue 3      # priority/port -> queue
python -m zyxel_gs1200 qos weight --queue 3 --weight 8  # WRR scheduler weight

# IGMP snooping
python -m zyxel_gs1200 igmp set --enable --unknown-drop --static-port 1

# Link aggregation (LAG1 = ports 3-4, LAG2 = ports 7-8)
python -m zyxel_gs1200 trunk set --lag1 --hash sa-da

# Port mirroring
python -m zyxel_gs1200 mirror set --monitor 8 --source 1,2 --direction both
python -m zyxel_gs1200 mirror disable

# Port admin state
python -m zyxel_gs1200 port disable 3
python -m zyxel_gs1200 port enable 3,4
```

Port lists accept comma ranges, e.g. `1,2,5-7`.

### Live traffic monitor

```bash
python -m zyxel_gs1200 monitor                 # poll every 3s, keep 10 min of history
python -m zyxel_gs1200 monitor -i 1 -w 300     # 1s poll, 5 min window
```

Renders a per-port table with separate RX and TX sparklines (`▁▂▃▄▅▆▇█`) and the
current rate in bytes/s. Rates are the per-second delta of the switch's cumulative
port counters. Keeps one session open for the whole run and logs out on exit
(Ctrl-C or `SIGTERM`). Options: `--interval/-i` (seconds, default 3), `--window/-w`
(history seconds, default 600), `--width` (max sparkline characters, default 60).

## How it works (protocol notes)

| Concern | GS1200-8 mechanism |
|---|---|
| Login | `POST /login.cgi` with the firmware's char-shift obfuscated `password`; `GET /logout.html` to release the session. Patch 3+ (`secure`) returns a session `token` cookie on success; older (`legacy`) signals success in the body |
| Read | static JS files: `system_data.js`, `link_data.js`, `VLAN_1Q_List_data.js`, `qos_data.js`, `mirror_data.js`, `igmp_data.js`, `port_state_data.js` |
| VLAN | `vlan_new.cgi` (`vid`, `lplist`, `tpbmp`), `vlan_del.cgi`, `pvid_set.cgi` |
| QoS | `qos_type_set.cgi`, `qospb_weight_set.cgi`, `qos1p_weight_set.cgi` |
| IGMP | `igmp_type_set.cgi` |
| Link aggregation | `static_trunk_set.cgi` |
| Mirroring | `mirror_set.cgi` |
| Port state | `port_state_set.cgi` |

Port membership and tag bitmaps are little-endian by port index (bit *i* = port *i+1*).

Inspired by the read-only projects `robinelfrink/gs1200-exporter` (Prometheus
exporter, same v1 login) and `ctu-vras/zyxel_gs1200_snmp_agent` (v2 firmware).
