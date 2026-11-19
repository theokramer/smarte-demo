"""What the app and the Director see: the live frame (docs/SPEC.md §6.4) and the Today / Week / Savings answers (§6.3).

Everything is computed from the running engine. Nothing here makes a decision, and no number is made up.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from smarte.arduino import sensor_light
from smarte.controller import EPS
from smarte.house import is_dark
from smarte.today import cents, default_lang, money, today_items, windows
from smarte.weather import sun_elevation_deg

from .session import DemoSession, scenarios as all_scenarios


def _r(x: float, n: int = 2) -> float:
    return round(float(x), n)


_DAYLIGHT: dict = {}


def daylight(cfg, t: datetime) -> tuple[Optional[datetime], Optional[datetime]]:
    """Sunrise and sunset of t's day (10-minute steps, cached)."""
    key = (cfg.home.latitude, cfg.home.longitude, t.date(), str(t.tzinfo))
    if key not in _DAYLIGHT:
        day0 = t.replace(hour=0, minute=0, second=0, microsecond=0)
        up = [day0 + timedelta(minutes=10 * i) for i in range(144)
              if sun_elevation_deg(day0 + timedelta(minutes=10 * i), cfg.home.latitude, cfg.home.longitude) > 0]
        _DAYLIGHT[key] = (up[0], up[-1]) if up else (None, None)
    return _DAYLIGHT[key]


def sun_position(cfg, t: datetime) -> tuple[float, Optional[datetime], Optional[datetime]]:
    """0 at sunrise … 1 at sunset (clamped), with today's sunrise and sunset."""
    rise, set_ = daylight(cfg, t)
    if rise is None:
        return 0.0, None, None
    x = (t - rise).total_seconds() / max(1.0, (set_ - rise).total_seconds())
    return max(0.0, min(1.0, x)), rise, set_


def phase(cfg, t: datetime) -> str:
    """Sky colour for the app: night | morning | day | evening."""
    if is_dark(cfg, t) and sun_elevation_deg(t, cfg.home.latitude, cfg.home.longitude) < 0:
        return "night"
    if t.hour < 10:
        return "morning"
    if t.hour >= 18:
        return "evening"
    return "day"


def flows(d) -> dict:
    """Where the power goes right now (kW), for the energy-flow dots."""
    sun = max(0.0, d.solar_kw - d.curtailed_kw)
    to_house = min(sun, d.house_kw)
    left = sun - to_house
    to_car = min(left, d.ev_charge_kw)
    return {"to_house": _r(to_house), "to_car": _r(to_car), "to_water": _r(min(d.water_kw, to_house)),
            "to_grid": _r(d.grid_export_kw), "from_grid": _r(d.grid_import_kw), "from_car": _r(d.ev_discharge_kw),
            "grid_to_car": _r(max(0.0, d.ev_charge_kw - to_car))}


def now_line(d) -> dict:
    """What the house does with its power right now, as cause and effect (from the decision, no numbers)."""
    sun = d.solar_kw > 0.3
    if d.ev_discharge_kw > EPS:
        return {"cause": "POWER IS PRICEY NOW" if not sun else "NOT ENOUGH SUN", "effect": "THE CAR POWERS THE HOUSE", "kind": "price"}
    if d.grid_import_kw > EPS:
        return {"cause": "NOT ENOUGH SUN" if sun else "NO SUN", "effect": "WE BUY FROM THE GRID", "kind": "price"}
    if d.ev_charge_kw > EPS:
        return {"cause": "THE SUN IS SHINING", "effect": "SPARE SUN GOES INTO THE CAR", "kind": "sun"}
    if d.curtailed_kw > EPS:
        return {"cause": "SELLING WOULD COST MONEY", "effect": "THE PANELS ARE TURNED DOWN", "kind": "price"}
    if d.grid_export_kw > EPS:
        return {"cause": "THE SUN IS SHINING", "effect": "WE USE IT AND SELL WHAT'S LEFT", "kind": "sun"}
    return {"cause": "THE HOUSE RUNS ON ITS OWN POWER", "effect": "", "kind": "home"}


def frame(s: DemoSession) -> dict:
    """The LiveFrame: everything that changes every simulated minute."""
    r = s.runner
    if r is None or r.last_decision is None:
        return {"state": s.status.state, "board": s.board, "scenarios": scenarios(s)}
    d, cfg, st = r.last_decision, r.cfg, r.state
    o = d.outputs
    t = r.compare.today
    pos, rise, set_ = sun_position(cfg, d.time)
    car = None
    if cfg.ev:
        mode = "away" if not d.car_home else "charging" if d.ev_charge_kw > EPS else \
            "powering" if d.ev_discharge_kw > EPS else "idle"
        car = {"home": d.car_home, "soc": _r(d.ev_soc, 3), "mode": mode,
               "kw": _r(d.ev_charge_kw if d.ev_charge_kw > EPS else -d.ev_discharge_kw)}
    machines = []
    for a in cfg.appliances:
        j = st.jobs.get(a.name)
        machines.append({"name": a.name, "state": j.state if j else "not loaded", "status": d.devices.get(a.name, ""),
                         "running": bool(j and j.state == "running"),
                         "done_at": j.end.strftime("%H:%M") if j and j.state == "running" and j.end else None})
    return {
        "t": d.time.isoformat(timespec="minutes"), "clock": d.time.strftime("%a %H:%M"),
        "state": s.status.state, "scenario": s.status.scenario, "speed": s.status.speed,
        "mode": "live" if s.live else "demo",
        # where the numbers come from (live: the real services; a demo day: the script)
        "sources": {"weather": r.forecast.source, "prices": r.prices.spot_source if r.prices.needs_spot else "tariff",
                    "sun": r.sun_source, "place": cfg.home.name,
                    "sensor_raw": None if getattr(r.link, "raw", None) is None else round(r.link.raw),
                    # the light on the photo sensor in percent: the raw reading can fall when it gets brighter
                    "sensor_light": None if getattr(r.link, "raw", None) is None
                    else round(100 * sensor_light(r.link.raw, cfg.sensor, direct=s.live))},
        "chapter": s.chapter_now(), "chapters": s.chapters(),
        "phase": phase(cfg, d.time), "sun_position": _r(pos, 3),
        "sunrise": rise.strftime("%H:%M") if rise else None, "sunset": set_.strftime("%H:%M") if set_ else None,
        "sun_kw": _r(d.solar_kw), "sun_peak_kw": cfg.solar.peak_kw, "sun_source": r.sun_source,
        "cloud": r.cloud_until is not None,
        "t_out": _r(d.t_out, 1), "t_in": _r(d.indoor_c, 1), "tank_c": round(d.tank_c),
        "people": {"home": d.home, "awake": d.awake},
        "car": car, "house_kw": _r(d.house_kw),
        "flows": flows(d),
        "devices": d.devices, "machines": machines, "codes": d.codes,
        "prices": {"buy": _r(d.buy, 3), "sell": _r(d.sell, 3), "buy_text": cents(cfg, d.buy),
                   "sell_text": cents(cfg, d.sell)},
        "currency": cfg.home.currency,
        "money": {"today": _r(-t.smarte_cost) if t else 0.0, "baseline_today": _r(-t.baseline_cost) if t else 0.0,
                  "saved_today": _r(t.saved) if t else 0.0},
        "leds": {str(k): v for k, v in o.leds.items()}, "motor": o.motor, "ev_level": o.ev_level, "grid": o.grid,
        "light": o.light, "board": s.board,
        "overrides": {"home": r.home_override, "temp": r.temp_override, "buy": r.prices.buy_override},
        "reason": d.reason, "now": now_line(d),
        "story_count": len(s.stories),
    }


def scenarios(s: Optional[DemoSession] = None) -> list[dict]:
    days = all_scenarios(s.scenario_dir if s else None)
    return [{"id": k, "title": v["title"], "subtitle": v["subtitle"]} for k, v in days.items()]


# ---------- Today ----------

def _headline(cfg, d, plan, lang: str, buying: bool = False) -> tuple[str, list[str]]:
    """One calm line for the top of Today. It follows the big things of the day (a machine runs, the sun comes, power is
    pricey), not every flicker of the grid, so it changes a handful of times a day.
    buying: the house has been buying from the grid for a while (not just this minute)."""
    de = lang == "de"
    running = [a.name for a in cfg.appliances if d.devices.get(a.name, "").startswith("running")]
    w = windows(plan, d.time, cheap_only=False, sky=True)
    pricey = next(((a, b) for a, b in w["pricey"] if a <= d.time < b), None)
    # the next stretch of sun that lasts more than an hour (a gap in the clouds doesn't count), today only
    sun = next(((a, b) for a, b in w["sunny"] if b - a > timedelta(hours=1) and a.date() == d.time.date()), None)
    sub: list[str] = []
    if running:
        on_sun = d.outputs.light != "R" and d.solar_kw > 0.5
        head = ("Läuft mit Sonnenstrom" if de else "Running on sunshine") if on_sun else \
               (f"{_machine(running[0], lang)} läuft" if de else f"The {_machine(running[0], lang)} is running")
        for name in running:
            j = d.devices[name].split("done ")[-1]
            sub.append(f"{_machine(name, lang)} fertig um {j}" if de else f"{name} done at {j}")
    elif sun and d.time.hour < 10 and not (sun[0] <= d.time and pricey is None):
        head = _weather_line(cfg, sun[0], de)                # the morning: what kind of day it will be
    elif pricey:
        head = f"Teure Stunden bis {pricey[1]:%H:%M}" if de else f"Pricey hours until {pricey[1]:%H:%M}"
        if cfg.ev and cfg.ev.bidirectional and d.car_home and d.buy >= plan.discharge_threshold:
            sub.append("Dein Auto versorgt das Haus" if de else "Your car is powering your home")
    elif sun and sun[0] <= d.time:
        head = "Gute Zeit, Dinge laufen zu lassen" if de else "Great time to run things"
    elif sun:
        head = f"Bewölkt, Sonne ab {sun[0]:%H:%M}" if de else f"Cloudy, sun from {sun[0]:%H:%M}"
    elif buying:
        head = "Gerade kommt Strom aus dem Netz" if de else "Power comes from the grid right now"
    else:
        head = "Dein Haus läuft mit eigenem Strom" if de else "Your home runs on its own power"
    return head, sub


def _machine(name: str, lang: str) -> str:
    from smarte.today import NAMES
    return NAMES.get(lang, {}).get(name, name.lower() if lang == "en" else name)


def _weather_line(cfg, sun_from: datetime, de: bool) -> str:
    """"Sunny day ahead", or "Cloudy, sun from 12:00" when the sun only gets through hours after sunrise."""
    rise, _ = daylight(cfg, sun_from)
    if rise is not None and sun_from > rise + timedelta(hours=4):
        return f"Bewölkt, Sonne ab {sun_from:%H:%M}" if de else f"Cloudy, sun from {sun_from:%H:%M}"
    return "Sonniger Tag" if de else "Sunny day ahead"


def _buying_for_a_while(r) -> bool:
    """Bought from the grid at each of the last three status points (about 45 minutes of a demo day)."""
    last = r.history[-3:]
    return len(last) == 3 and all(h["grid"] > EPS for h in last)


def today(s: DemoSession, lang: Optional[str] = None) -> dict:
    r = s.runner
    if r is None or r.last_decision is None or r.plan is None:
        return {"ready": False, "state": s.status.state, "scenarios": scenarios(s)}
    d, cfg, plan = r.last_decision, r.cfg, r.plan
    lang = lang or default_lang(cfg)
    running = {n: j.end for n, j in r.state.jobs.items() if j.state == "running"}
    items = today_items(cfg, plan, d.time, lang, running)
    w = windows(plan, d.time, until_h=18)
    head, sub = _headline(cfg, d, plan, lang, _buying_for_a_while(r))
    t = r.compare.today
    spans = sorted(((a, b, k) for k in ("sunny", "pricey") for a, b in w[k]), key=lambda x: x[0])
    segments = [{"kind": k, "start": a.strftime("%H:%M"), "end": b.strftime("%H:%M"),
                 "label": ("Sonnig & günstig" if lang == "de" else "Sunny & cheap") if k == "sunny"
                 else ("Teuer" if lang == "de" else "Pricey")} for a, b, k in spans]
    pos, _, _ = sun_position(cfg, d.time)
    return {
        "ready": True, "lang": lang, "t": d.time.isoformat(timespec="minutes"), "now": d.time.strftime("%H:%M"),
        "phase": phase(cfg, d.time), "sun_position": _r(pos, 3), "headline": head, "sublines": sub,
        "timeline": {"from": d.time.strftime("%H:%M"),
                     "to": (d.time + timedelta(hours=18)).strftime("%H:%M"), "segments": segments},
        "items": [i.to_dict() for i in items if i.kind != "info"],
        "info": [i.to_dict() for i in items if i.kind == "info"],
        "chips": [{"icon": "sun", "text": cents(cfg, d.sell) + (" verkaufen" if lang == "de" else " to sell")},
                  {"icon": "bolt", "text": cents(cfg, d.buy) + (" kaufen" if lang == "de" else " to buy")}]
                 + ([{"icon": "car", "text": f"{d.ev_soc:.0%}"}] if cfg.ev else []),
        "savings": {"so_far": _r(t.saved) if t else 0.0,
                    "so_far_text": money(cfg, t.saved if t else 0.0, lang),
                    "expected": _r(sum(i.saves for i in items)),
                    "expected_text": money(cfg, sum(i.saves for i in items), lang)},
        "currency": cfg.home.currency,
    }


# ---------- Week ----------

def week(s: DemoSession, lang: Optional[str] = None) -> dict:
    """7 days from the forecast the engine has (a scenario knows ~5 days; later days count as unknown)."""
    r = s.runner
    if r is None:
        return {"ready": False}
    cfg, fc = r.cfg, r.forecast
    lang = lang or default_lang(cfg)
    day0 = r.clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
    days = []
    for i in range(7):
        d = day0 + timedelta(days=i)
        kwh = sum(fc.solar_kw(d + timedelta(minutes=30 + 60 * h)) for h in range(24))
        known = len(fc.solar) and fc.solar.at(d + timedelta(hours=12)) is not None
        best = max(range(6, 20), key=lambda h: fc.solar_kw(d + timedelta(hours=h, minutes=30)))
        days.append({"date": d.date().isoformat(), "weekday": d.strftime("%a"), "known": bool(known),
                     "sun_kwh": _r(kwh, 1), "sun_score": min(5, round(kwh / (cfg.solar.peak_kw * 1.2))) if known else None,
                     "best_window": f"{best:02d}:00–{best + 3:02d}:00" if known else None})
    known = [x for x in days if x["known"]]
    big = max(known, key=lambda x: x["sun_kwh"]) if known else None
    if big:
        big["big_laundry_day"] = True
    return {"ready": True, "days": days,
            "headline": (f"{big['weekday']} ist Waschtag" if lang == "de" else f"{big['weekday']} is laundry day")
            if big else ""}


# ---------- Savings ----------

def savings(s: DemoSession, lang: Optional[str] = None) -> dict:
    """Fair counts of the days this demo has run (no invented history)."""
    r = s.runner
    if r is None:
        return {"ready": False}
    cfg = r.cfg
    lang = lang or default_lang(cfg)
    days = r.compare.all_days()
    e = r.state.energy
    sun = max(e["solar"], 1e-9)
    used_home = max(0.0, sun - e["sold"])
    share = round(10 * used_home / sun) if e["solar"] > 0.1 else None
    total = sum(x.saved for x in days)
    best = max(days, key=lambda x: x.saved) if days else None
    return {"ready": True, "period": "demo", "total": _r(total), "total_text": money(cfg, total, lang),
            "days": [{"date": x.day.isoformat(), "saved": _r(x.saved), "baseline_cost": _r(x.baseline_cost),
                      "smarte_cost": _r(x.smarte_cost)} for x in days],
            "sunshine_used_share": share,
            "sunshine_used_text": (f"{share} von 10 Teilen deiner Sonne im Haus genutzt" if lang == "de"
                                   else f"Sunshine used at home: {share} of 10") if share is not None else None,
            "biggest_win": ({"date": best.day.isoformat(), "saved": _r(best.saved)} if best else None)}
