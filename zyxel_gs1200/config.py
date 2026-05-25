"""Credential loading for the GS1200-8 CLI.

Reads ``~/.config/switch/zyxel.gs1200.yaml``:

    ipaddress: 192.168.180.120
    password: desaster
    firmware: secure        # optional: 'secure' (Patch 3+) or 'legacy'

Override the path with ``--config`` or ``$ZYXEL_GS1200_CONFIG``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULT_CONFIG = "~/.config/switch/zyxel.gs1200.yaml"

# Login-protocol generations. ``secure`` is the Patch 3 (``V2.00(ABME.3)C0``)
# token-cookie login; ``legacy`` is the pre-Patch-3 string-match login.
FIRMWARES = ("legacy", "secure")
DEFAULT_FIRMWARE = "secure"


@dataclass
class SwitchConfig:
    ipaddress: str
    password: str
    firmware: str = DEFAULT_FIRMWARE


def load_config(path: str | None = None) -> SwitchConfig:
    """Load switch credentials from ``path`` (or the default location)."""
    raw = path or os.environ.get("ZYXEL_GS1200_CONFIG") or DEFAULT_CONFIG
    cfg_path = Path(raw).expanduser()
    if not cfg_path.is_file():
        raise FileNotFoundError(f"Config file not found: {cfg_path}")

    data = yaml.safe_load(cfg_path.read_text()) or {}
    ip = data.get("ipaddress")
    pw = data.get("password")
    if not ip or not pw:
        raise ValueError(
            f"{cfg_path} must define both 'ipaddress' and 'password'."
        )
    firmware = str(data.get("firmware", DEFAULT_FIRMWARE)).lower()
    if firmware not in FIRMWARES:
        raise ValueError(
            f"{cfg_path}: 'firmware' must be one of {', '.join(FIRMWARES)} "
            f"(got {firmware!r})."
        )
    return SwitchConfig(ipaddress=str(ip), password=str(pw), firmware=firmware)
