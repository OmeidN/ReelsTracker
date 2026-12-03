"""Run a platform's OAuth flow locally and store tokens in .env.

    python -m app.auth youtube
    python -m app.auth instagram
"""
from __future__ import annotations

import sys


def main() -> None:
    plat = sys.argv[1] if len(sys.argv) > 1 else ""
    if plat == "youtube":
        from .platforms.youtube import authorize
    elif plat == "instagram":
        from .platforms.instagram import authorize
    else:
        raise SystemExit("usage: python -m app.auth youtube|instagram")
    authorize()


if __name__ == "__main__":
    main()
