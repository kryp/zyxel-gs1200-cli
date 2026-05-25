"""Parse the GS1200's ``*_data.js`` files and bitmap helpers.

The switch exposes all state as static JavaScript files containing a handful of
``var name = value;`` assignments (strings, ints, ``0x`` hex strings and nested
arrays). These files are regular enough that a full JS engine is unnecessary: we
split on statement terminators and evaluate each right-hand side as a Python
literal.
"""

from __future__ import annotations

import ast
import re
from typing import Any

_COMMENT_BLOCK = re.compile(r"/\*.*?\*/", re.DOTALL)
_COMMENT_LINE = re.compile(r"^\s*//.*$", re.MULTILINE)


def parse_js(text: str) -> dict[str, Any]:
    """Return a dict of variable name -> Python value for a ``*_data.js`` file."""
    text = _COMMENT_BLOCK.sub("", text)
    text = _COMMENT_LINE.sub("", text)

    result: dict[str, Any] = {}
    for statement in text.split(";"):
        stmt = statement.strip()
        if not stmt or "=" not in stmt:
            continue
        if stmt.startswith("var "):
            stmt = stmt[4:]
        name, _, rhs = stmt.partition("=")
        name = name.strip()
        rhs = rhs.strip()
        if not name or not rhs:
            continue
        try:
            value: Any = ast.literal_eval(rhs)
        except (ValueError, SyntaxError):
            # Fall back to a bare string (strip surrounding quotes if present).
            value = rhs.strip("'\"")
        result[name] = value
    return result


def to_int(value: Any) -> int:
    """Coerce a parsed value (``'255'``, ``255``, ``'0xFF'``) to ``int``."""
    if isinstance(value, int):
        return value
    s = str(value).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def ports_to_bitmap(ports: list[int]) -> int:
    """1-based port numbers -> bitmap where bit ``i`` represents port ``i+1``."""
    mask = 0
    for p in ports:
        mask |= 1 << (p - 1)
    return mask


def bitmap_to_ports(value: Any, num_ports: int) -> list[int]:
    """Bitmap (int or ``'0xFF'``) -> sorted list of 1-based port numbers."""
    mask = to_int(value)
    return [i + 1 for i in range(num_ports) if (mask >> i) & 1]


def hex_mask(mask: int) -> str:
    """Format a bitmap the way the firmware expects (e.g. ``0xFF``)."""
    return f"0x{mask:X}"
