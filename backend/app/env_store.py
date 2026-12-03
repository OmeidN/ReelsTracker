"""Read/write secrets in the gitignored .env file (tokens are refreshed in place)."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .config import ENV_PATH


def get(key: str, default: str | None = None) -> str | None:
    v = os.getenv(key)
    return v if v not in (None, "") else default


def set_many(values: dict[str, str], path: Path = ENV_PATH) -> None:
    """Update or append KEY=value lines, keeping everything else (comments, order)."""
    lines = path.read_text().splitlines() if path.exists() else []
    remaining = dict(values)
    out = []
    for line in lines:
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if m and m.group(1) in remaining:
            k = m.group(1)
            out.append(f"{k}={remaining.pop(k)}")
        else:
            out.append(line)
    out.extend(f"{k}={v}" for k, v in remaining.items())
    path.write_text("\n".join(out) + "\n")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    for k, v in values.items():
        os.environ[k] = v
