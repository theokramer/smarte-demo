"""A tiny live dashboard (standard library only): http://localhost:8000

Shows the virtual house and lets you move a "sun" slider that replaces the photo sensor,
so the whole logic can be tested without any hardware.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HTML = (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")


def snapshot(runner) -> dict:
    cfg, d, st, plan = runner.cfg, runner.last_decision, runner.state, runner.plan
    if d is None:
        return {"ready": False}
    o = d.outputs
    return {
        "ready": True,
        "home": cfg.home.name,
        "currency": cfg.home.currency,
        "time": d.time.strftime("%a %H:%M"),
        "speed": runner.clock.speed,
        "solar_kw": round(d.solar_kw, 2),
        "peak_kw": cfg.solar.peak_kw,
        "house_kw": round(d.house_kw, 2),
        "washer": {"state": st.washer_state, "kw": d.washer_kw,
                   "planned": plan.washer_start.strftime("%H:%M") if plan and plan.washer_start else None},
        "rooms": [{"name": r.name, "led": r.led, "on": bool(o.room_leds.get(r.led))} for r in cfg.rooms],
        "motor": o.motor,
        "ev": None if not cfg.ev else {
            "soc": round(d.ev_soc, 3), "level": o.ev_level, "bars": cfg.ev_bar_leds, "mode": o.ev_mode,
            "charge_kw": round(d.ev_charge_kw, 2), "discharge_kw": round(d.ev_discharge_kw, 2),
            "target": round(plan.ev_target_soc, 3) if plan else None,
            "keep_value": plan.keep_value if plan else None},
        "grid": {"state": o.grid, "import_kw": round(d.grid_import_kw, 2), "export_kw": round(d.grid_export_kw, 2),
                 "curtailed_kw": round(d.curtailed_kw, 2)},
        "buy": d.buy, "sell": d.sell,
        "money": round(st.money, 2),
        "reason": d.reason,
        "notes": plan.notes if plan else [],
        "sun_source": runner.sun_source,
        "sun_override": runner.sun_override,
        "history": runner.history[-120:],
        "sources": f"Weather: {runner.forecast.source} · Prices: {runner.prices.describe()}",
    }


def start_dashboard(runner, port: int = 8000) -> str:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal clean
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                self._send(200, HTML.encode(), "text/html; charset=utf-8")
            elif path == "/state":
                self._send(200, json.dumps(snapshot(runner)).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            u = urlparse(self.path)
            if u.path == "/sun":
                v = parse_qs(u.query).get("value", ["auto"])[0]
                runner.sun_override = None if v == "auto" else max(0.0, min(1.0, float(v)))
                self._send(200, b"ok", "text/plain")
            else:
                self._send(404, b"not found", "text/plain")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://localhost:{port}"
