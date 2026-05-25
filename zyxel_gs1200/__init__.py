"""Management CLI for the Zyxel GS1200-8 (v1 firmware) web-managed switch."""

__all__ = ["GS1200Client", "Gs1200Error", "parse_js", "load_config"]

from .client import GS1200Client, Gs1200Error
from .config import load_config
from .jsparse import parse_js
