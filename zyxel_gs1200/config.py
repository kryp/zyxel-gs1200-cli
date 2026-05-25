"""Credential loading for the GS1200-8 CLI.

Reads ``~/.config/switch/zyxel.gs1200.yaml``:

    ipaddress: 192.168.180.120
    password: desaster

Override the path with ``--config`` or ``$ZYXEL_GS1200_CONFIG``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULT_CONFIG = "~/.config/switch/zyxel.gs1200.yaml"


@dataclass
class SwitchConfig:
    ipaddress: str
    password: str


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
    return SwitchConfig(ipaddress=str(ip), password=str(pw))
