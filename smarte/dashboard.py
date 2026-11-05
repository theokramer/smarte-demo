"""A tiny live dashboard (standard library only): http://localhost:8000

Shows the virtual house and lets you override the sun (replaces the photo sensor), the outdoor
temperature and whether someone is home — so every situation can be tested without hardware.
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
    machines = []
    for a in cfg.appliances:
        j = st.jobs.get(a.name)
        machines.append({"name": a.name, "running": bool(j and j.state == "running"),
                         "state": j.state if j else "not loaded", "status": d.devices.get(a.name, ""),
                         "is_motor": a.motor_speed > 0, "start": a.start})
    c = cfg.climate
    return {
        "ready": True,
        "home": cfg.home.name, "currency": cfg.home.currency,
        "time": d.time.strftime("%a %H:%M"), "speed": runner.clock.speed,
        "solar_kw": round(d.solar_kw, 2), "peak_kw": cfg.solar.peak_kw,
        "use_kw": round(d.house_kw, 2),
        "parts": {"fixed": round(d.fixed_kw, 2), "climate": round(d.climate_kw, 2), "water": round(d.water_kw, 2),
                  "machines": round(d.machines_kw, 2)},
        "people": {"home": d.home, "awake": d.awake},
        "temps": {"out": round(d.t_out, 1), "in": round(d.indoor_c, 1), "tank": round(d.tank_c, 0),
                  "tank_min": cfg.water.min_c if cfg.water else None, "tank_max": cfg.water.max_c if cfg.water else None,
                  "comfort_lo": c.heat_to - c.tolerance if c else None, "comfort_hi": c.cool_to + c.tolerance if c else None},
        "climate_mode": "cool" if (c and d.t_out > c.cool_above) else "heat",
        "rooms": [{"name": r.name, "on": bool(o.leds.get(r.led))} for r in cfg.rooms],
        "machines": machines,
        "devices": d.devices,
        "events": [f"{t}  {e}" for t, e in runner.events[-8:]][::-1],
        "ev": None if not cfg.ev else {
            "soc": round(d.ev_soc, 3), "level": o.ev_level, "bars": cfg.ev_bar_leds, "mode": o.ev_mode,
            "home": d.car_home, "charge_kw": round(d.ev_charge_kw, 2), "discharge_kw": round(d.ev_discharge_kw, 2)},
        "grid": {"state": o.grid, "import_kw": round(d.grid_import_kw, 2), "export_kw": round(d.grid_export_kw, 2),
                 "curtailed_kw": round(d.curtailed_kw, 2)},
        "buy": d.buy, "sell": d.sell, "money": round(st.money, 2),
        "reason": d.reason,
        "notes": plan.notes if plan else [],
        "overrides": {"sun": runner.sun_override, "temp": runner.temp_override, "home": runner.home_override},
        "sun_source": runner.sun_source,
        "history": runner.history[-120:],
        "sources": f"Weather: {runner.forecast.source} · Prices: {runner.prices.describe()}",
    }


def start_dashboard(runner, port: int = 8000) -> str:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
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
            v = parse_qs(u.query).get("value", ["auto"])[0]
            if u.path == "/sun":
                runner.sun_override = None if v == "auto" else max(0.0, min(1.0, float(v)))
            elif u.path == "/temp":
                runner.temp_override = None if v == "auto" else max(-20.0, min(45.0, float(v)))
                runner.request_replan()
            elif u.path == "/home":
                runner.home_override = None if v == "auto" else v == "1"
                runner.request_replan()
            else:
                return self._send(404, b"not found", "text/plain")
            self._send(200, b"ok", "text/plain")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://localhost:{port}"
