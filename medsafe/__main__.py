"""`python -m medsafe` starts the app."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="MedSafe - medication safety and interaction review")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="auto-reload on code changes")
    parser.add_argument("--reset", action="store_true", help="delete the database and reseed")
    args = parser.parse_args()

    from . import db

    if args.reset:
        path = Path(db.db_path())
        if path.exists():
            path.unlink()
        print(f"removed {path}")

    db.bootstrap()
    print(f"MedSafe running on http://{args.host}:{args.port}  (Ctrl+C to stop)")

    from .app import run

    run(host=args.host, port=args.port, reload=args.reload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
