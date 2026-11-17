"""A tiny live dashboard (standard library only): http://localhost:8000

Shows the virtual house and lets you override the sun (replaces the photo sensor), the outdoor
temperature and whether someone is home — so every situation can be tested without hardware.
http://localhost:8000/admin also steers electricity prices and the clock.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .today import today_items

HTML = (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")
ADMIN_HTML = (Path(__file__).parent / "admin.html").read_text(encoding="utf-8")


def apply_control(runner, key: str, value: str) -> None:
    """One change from the dashboard or admin panel. 'auto' hands the factor back to the program.

    Raises KeyError for an unknown control, ValueError for a value it can't use.
    """
    auto = value == "auto"
    if key == "sun":
        runner.sun_override = None if auto else max(0.0, min(1.0, float(value)))
    elif key == "temp":
        runner.temp_override = None if auto else max(-20.0, min(45.0, float(value)))
        runner.request_replan()
    elif key == "home":
        runner.home_override = None if auto else value == "1"
        runner.request_replan()
    elif key == "buy":
        runner.prices.buy_override = None if auto else max(-0.5, min(2.0, float(value)))
        runner.request_replan()
    elif key == "sell":
        runner.prices.sell_override = None if auto else max(-0.5, min(2.0, float(value)))
        runner.request_replan()
    elif key in ("speed", "jump"):
        if not hasattr(runner.clock, "jump_to"):
            raise ValueError("time can only be steered in demo mode")
        if key == "jump":
            runner.jump_to(value)
        else:
            runner.clock.set_speed(max(0.0, min(5000.0, float(value))))
    elif key == "reset":
        for k in ("sun", "temp", "home", "buy", "sell"):
            apply_control(runner, k, "auto")
    else:
        raise KeyError(key)


def snapshot(runner) -> dict:
    cfg, d, st, plan = runner.cfg, runner.last_decision, runner.state, runner.plan
    if d is None:
        return {"ready": False}
    o = d.outputs
    running = {n: j.end for n, j in st.jobs.items() if j.state == "running"}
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
        "stories": [s.to_dict() for s in runner.stories[-6:]][::-1],
        "today": [i.to_dict() for i in today_items(cfg, plan, d.time, "en", running)] if plan else [],
        "saved_today": round(runner.compare.today.saved, 2) if runner.compare.today else None,
        "ev": None if not cfg.ev else {
            "soc": round(d.ev_soc, 3), "level": o.ev_level, "bars": cfg.ev_bar_leds, "mode": o.ev_mode,
            "home": d.car_home, "charge_kw": round(d.ev_charge_kw, 2), "discharge_kw": round(d.ev_discharge_kw, 2)},
        "grid": {"state": o.grid, "import_kw": round(d.grid_import_kw, 2), "export_kw": round(d.grid_export_kw, 2),
                 "curtailed_kw": round(d.curtailed_kw, 2)},
        "buy": d.buy, "sell": d.sell, "money": round(st.money, 2),
        "reason": d.reason,
        "notes": plan.notes if plan else [],
        "overrides": {"sun": runner.sun_override, "temp": runner.temp_override, "home": runner.home_override,
                      "buy": runner.prices.buy_override, "sell": runner.prices.sell_override},
        "can_steer_time": hasattr(runner.clock, "jump_to"),
        "circuit": {"washer": o.motor, "heat_pump": bool(c and o.leds.get(c.led)),
                    "water": bool(cfg.water and o.leds.get(cfg.water.led)), "selling": o.grid == "S"},
        "sun_source": runner.sun_source,
        "light": o.light,
        "board": getattr(runner.link, "hello", None) or ("simulated" if not hasattr(runner.link, "ser") else "no answer"),
        "sensor_raw": runner.link.read_sensor(d.time) if hasattr(runner.link, "ser") else None,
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
            elif path == "/admin":
                self._send(200, ADMIN_HTML.encode(), "text/html; charset=utf-8")
            elif path == "/state":
                self._send(200, json.dumps(snapshot(runner)).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            u = urlparse(self.path)
            v = parse_qs(u.query).get("value", ["auto"])[0]
            try:
                apply_control(runner, u.path.lstrip("/"), v)
            except KeyError:
                return self._send(404, b"not found", "text/plain")
            except ValueError as e:
                return self._send(400, str(e).encode(), "text/plain")
            self._send(200, b"ok", "text/plain")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://localhost:{port}"
