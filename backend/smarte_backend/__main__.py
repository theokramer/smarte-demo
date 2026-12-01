"""python -m smarte_backend [--port auto] [--day sunny] [--lan]

Starts the backend in demo mode on http://localhost:8000 (Director: /director, API docs: /docs).
"""
from __future__ import annotations

import argparse
import logging
import os


def main() -> None:
    p = argparse.ArgumentParser(prog="smarte_backend")
    p.add_argument("--port", default=os.environ.get("SMARTE_PORT", ""),
                   help="Arduino: 'auto' (find it on USB), a device path, or leave out for a simulated one")
    p.add_argument("--day", default=os.environ.get("SMARTE_AUTOSTART", ""),
                   help="start this right away (sunny | cloudy | live); otherwise start it from the app or Director")
    p.add_argument("--live-config", help="the home for live mode (default: where this computer is)")
    p.add_argument("--day-seconds", type=float, help="real seconds per simulated day (default: the scenario's, 90)")
    p.add_argument("--http-port", type=int, default=8000)
    p.add_argument("--lan", action="store_true", help="listen on the network too (a real iPhone on the same Wi-Fi)")
    p.add_argument("--db", default=os.environ.get("SMARTE_DB", "sqlite:///smarte_backend.sqlite"))
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    import uvicorn

    from .app import create_app
    from .place import find
    from .session import DemoSession

    session = DemoSession(port=args.port or None, day_seconds=args.day_seconds, live_config=args.live_config,
                          find_place=find)
    app = create_app(session=session, db_url=args.db, autostart=args.day)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    print(f"SmartE backend · Director http://localhost:{args.http_port}/director · API docs http://localhost:{args.http_port}/docs"
          f" · Arduino: {session.board if session.runner else (args.port or 'simulated')}")
    uvicorn.run(app, host=host, port=args.http_port, log_level="warning")


if __name__ == "__main__":
    main()
