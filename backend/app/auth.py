"""Run a platform's OAuth flow locally and store tokens in .env.

    python -m app.auth youtube
"""
from __future__ import annotations

import sys


def main() -> None:
    plat = sys.argv[1] if len(sys.argv) > 1 else ""
    if plat == "youtube":
        from .platforms.youtube import authorize
    else:
        raise SystemExit("usage: python -m app.auth youtube")
    authorize()


if __name__ == "__main__":
    main()
