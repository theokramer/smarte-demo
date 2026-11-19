"""What the video page (`/video`) shows: the clock, the sun and its clouds, the machines' plan and one big caption.

Like `views`, everything is read off the running engine and nothing here decides anything. The caption says what the
house does with its power (from the decision), the list says what the plan says, and the sky is the sun the house
really gets compared with a clear sky. Change a scenario's inputs and all of it changes with them.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional

from smarte.planner import SLOT, floor_slot
from smarte.today import money
from smarte.weather import sun_elevation_deg

from . import views
from .session import DemoSession
from .watch import Line, Watch

SLOT_MIN = 15
CLOUD_FROM_KW = 0.1         # share of the panels' size: below this much clear-sky sun, clouds can't be told from dusk
HEADLINES = 12              # headline stories kept for the page

# the big caption: what the house does with its power (one of six), in the words of the Director's stories
TITLES = {
    "sun": "RUNNING ON SUNSHINE",
    "car_sun": "SUNSHINE CHARGES THE CAR",
    "buy": "BUYING FROM THE GRID",
    "car_powers": "THE CAR POWERS THE HOUSE",
    "car_grid": "THE GRID CHARGES THE CAR",
    "throttle": "PANELS TURNED DOWN",
}
MARKS = {"sun": "SUNSHINE", "car_sun": "SUNSHINE", "buy": "GRID", "car_powers": "CAR", "car_grid": "GRID",
         "throttle": "TURNED DOWN"}
KINDS = {"sun": "sun", "car_sun": "sun", "buy": "grid", "car_powers": "car", "car_grid": "grid", "throttle": "grid"}


def _r(x: float, n: int = 2) -> float:
    return round(float(x), n)


def _min(t: datetime, day0: datetime) -> int:
    """Minutes from the day's midnight (more than 1440 = tomorrow), by the clock on the wall."""
    return (t.date() - day0.date()).days * 1440 + t.hour * 60 + t.minute


def _day0(w: Watch, d) -> datetime:
    """Midnight of the day the Watch follows: a scripted day's last decision is midnight, and still belongs to it."""
    return datetime.combine(w.day, datetime.min.time(), tzinfo=d.time.tzinfo)


def _hm(t: Optional[datetime]) -> Optional[str]:
    return t.strftime("%H:%M") if t else None


def clear_sky_kw(cfg, t: datetime) -> float:
    """What the panels make under a cloudless sky (the same curve the offline forecast uses)."""
    elev = sun_elevation_deg(t, cfg.home.latitude, cfg.home.longitude)
    return max(0.0, math.sin(math.radians(elev))) ** 1.15 * 1.05 * cfg.solar.peak_kw * cfg.solar.performance_ratio


_SKIES: dict = {}


def dents_filled(ys: list[float]) -> list[float]:
    """A day's sun with the dips filled in: it only rises until its best moment and only falls after it."""
    up, down, top = [], [], 0.0
    for y in ys:
        top = max(top, y)
        up.append(top)
    top = 0.0
    for y in reversed(ys):
        top = max(top, y)
        down.append(top)
    return [min(a, b) for a, b in zip(up, reversed(down))]


def clear_sky(r, day0: datetime):
    """The sun this house gets on this day without clouds, as a function of time.
    A scripted or live day: the clear-sky model. A measured day knows better than the model (real panels, real air):
    its clear sky is the measured curve with the dips filled in, so a passing cloud shows and a slow hazy morning
    doesn't. Only if a measured day stays grey from morning to evening is there nothing to fill in, and the model
    stands in."""
    cfg, sc = r.cfg, getattr(r.forecast, "sc", None)
    curve = getattr(sc, "sun_actual", None)
    if curve is None:
        return lambda t: clear_sky_kw(cfg, t)
    key = (id(sc), day0.date())
    if key not in _SKIES:
        mids = [day0 + timedelta(minutes=SLOT_MIN * i + SLOT_MIN / 2) for i in range(96)]
        hull = dents_filled([curve.at(t) or 0.0 for t in mids])
        model = [clear_sky_kw(cfg, t) for t in mids]
        grey = max(hull) < 0.5 * max(model)
        _SKIES[key] = [max(h, m) for h, m in zip(hull, model)] if grey else hull
    sky = _SKIES[key]

    def at(t: datetime) -> float:
        x = max(0.0, min(95.0, (_min(t, day0) + t.second / 60) / SLOT_MIN - 0.5))
        i = min(94, int(x))
        return sky[i] + (sky[i + 1] - sky[i]) * (x - i)
    return at


def cloud_cover(solar_kw: float, clear_kw: float, peak_kw: float) -> Optional[float]:
    """0 = clear … 1 = the sun is gone, from what the panels get. None around sunrise, sunset and at night."""
    if clear_kw < CLOUD_FROM_KW * peak_kw:
        return None
    c = 1.0 - solar_kw / clear_kw
    return 0.0 if c < 0.12 else min(1.0, _r(c))     # under 12 %: the curves' own steps, not a cloud


# ---------- the caption ----------

def _the(names: list[str]) -> str:
    return " and ".join(f"the {n.lower()}" for n in names)


def now(s: DemoSession) -> dict:
    """The big caption and one plain line under it. No numbers: money and times live in the list."""
    r, w = s.runner, s.watch
    d = r.last_decision
    key = w.key or "sun"
    running = [a.name for a in r.cfg.appliances if w.lines[a.name].state == "running"]
    runs = f"{_the(running)} {'is' if len(running) == 1 else 'are'} running" if running else ""
    parts: list[str] = []
    if key == "sun":
        if runs:
            parts.append(runs)
        if w.code("water") == "store_sun":
            parts.append("the water heats for free")
        if w.code("climate") == "store_sun":
            parts.append("spare sun warms the house" if d.codes.get("climate_mode") == "heat" else "spare sun cools the house")
        if w.mostly("sell"):
            parts.append("we sell what's left")
        if not parts:
            grey = (cloud_cover(d.solar_kw, clear_sky(r, _day0(w, d))(d.time), r.cfg.solar.peak_kw) or 0.0) >= 0.6
            parts.append("even this grey sky covers what the house needs" if grey
                         else "the roof covers everything the house needs")
    elif key == "car_sun":
        parts.append("selling pays nothing right now" if w.mostly("free") else "the house is covered, the rest goes into the car")
        if runs:
            parts.append(runs)
    elif key == "buy":
        parts.append("no sun right now" if w.mostly("no_sun") else "not enough sun right now")
        parts.append(runs or ("power is cheap at this hour" if w.mostly("cheap") else "only what the house needs"))
    elif key == "car_powers":
        parts.append("grid power is pricey right now")
        if runs:
            parts.append(runs)
    elif key == "car_grid":
        parts.append("power costs nothing right now" if w.code("car") == "grid_free"
                     else "the cheapest hours, so it is ready for the next trip")
    elif key == "throttle":
        parts.append("selling would cost money right now")
    sub = " · ".join(parts[:2])
    # `mark`: the one word of the title the page colours (sun gold, grid red, car blue)
    return {"key": key, "kind": KINDS[key], "title": TITLES[key], "mark": MARKS[key], "sub": sub[:1].upper() + sub[1:]}


# ---------- the list under the clock ----------

def _why_moved(s: DemoSession, a, ln: Line) -> Optional[str]:
    """Why a machine's start moved, when the engine said so: a new forecast (its own story), or it follows another."""
    at = ln.moved_at.isoformat(timespec="minutes")
    if any(st["kind"] == "replan" and st["t"] == at for st in s.stories):
        return "new forecast"
    if a.after:
        return f"after the {a.after.lower()}"
    return None


def machine(s: DemoSession, a, day0: datetime) -> dict:
    ln = s.watch.lines[a.name]
    out = {"name": a.name, "state": ln.state, "minutes": a.minutes, "sunny": ln.sunny, "waits_for": ln.waits_for,
           "planned": None, "planned_min": None, "tomorrow": False, "moved_from": None, "moved_from_min": None,
           "moved_at_min": None, "why": None, "start": _hm(ln.start), "start_min": None, "end": _hm(ln.end),
           "end_min": None, "on_sun": ln.on_sun}
    if ln.state in ("planned", "waiting") and ln.planned:
        out.update(planned=_hm(ln.planned), planned_min=_min(ln.planned, day0),
                   tomorrow=ln.planned.date() > day0.date())
        if ln.moved_from:
            out.update(moved_from=_hm(ln.moved_from), moved_from_min=_min(ln.moved_from, day0),
                       moved_at_min=_min(ln.moved_at, day0), why=_why_moved(s, a, ln))
    if ln.state in ("running", "done") and ln.start and ln.end:
        out.update(start_min=_min(ln.start, day0), end_min=_min(ln.end, day0))
        if ln.moved_from:                                   # it ran where the plan had moved it
            out.update(moved_from=_hm(ln.moved_from), moved_from_min=_min(ln.moved_from, day0))
    return out


def chips(s: DemoSession) -> list[dict]:
    """Car, heat pump and water heater in one or two words each. `tone`: sun (spare sun), grid, car, or quiet."""
    r, w = s.runner, s.watch
    d, cfg, out = r.last_decision, r.cfg, []
    if cfg.ev:
        code = w.code("car", "idle") if d.car_home else "away"
        text, tone = {"sun": ("charging on sun", "sun"), "grid": ("charging", "grid"), "grid_free": ("charging for free", "sun"),
                      "discharge": ("powers the house", "car"), "away": ("away", "quiet"), "full": ("full", "quiet"),
                      }.get(code, ("plugged in", "quiet"))
        out.append({"id": "car", "name": "Car", "value": f"{d.ev_soc:.0%}", "level": _r(d.ev_soc, 3), "text": text, "tone": tone})
    if cfg.climate:
        code, cool = w.code("climate"), d.codes.get("climate_mode") == "cool"
        text, tone = {"store_sun": ("cooling on sun" if cool else "warming on sun", "sun"), "rest_expensive": ("resting", "quiet"),
                      "off": ("off", "quiet")}.get(code, ("cooling" if cool else "heating", "grid"))
        out.append({"id": "heat", "name": "Heat pump", "value": f"{d.indoor_c:.0f}°", "level": None, "text": text, "tone": tone})
    if cfg.water:
        code = w.code("water")
        text, tone = {"store_sun": ("heating on sun", "sun"), "off": ("hot", "quiet")}.get(code, ("heating", "grid"))
        out.append({"id": "water", "name": "Hot water", "value": f"{d.tank_c:.0f}°", "level": None, "text": text, "tone": tone})
    return out


def car(s: DemoSession) -> dict:
    """How full the car is, how full it was this morning, and what it does (charging | powering | away | idle).
    `tone`: where the power comes from or goes: sun, grid, car (it powers the house), quiet.
    `keep`: the level the house never takes it below (the engine's own floor: the reserve, or what the next trip needs)."""
    r, w = s.runner, s.watch
    d, ev = r.last_decision, r.cfg.ev
    code = w.code("car", "idle") if d.car_home else "away"
    state = {"sun": "charging", "grid": "charging", "grid_free": "charging", "discharge": "powering", "away": "away"}.get(code, "idle")
    tone = {"sun": "sun", "grid_free": "sun", "grid": "grid", "discharge": "car"}.get(code, "quiet")
    return {"home": d.car_home, "soc": _r(d.ev_soc, 3), "start": _r(w.car_start if w.car_start is not None else d.ev_soc, 3),
            "keep": _r(max(ev.reserve_soc, ev.needed_soc_at_departure), 3), "state": state, "tone": tone}


# ---------- the day strip ----------

def strip(s: DemoSession, day0: datetime) -> dict:
    """The day in 15-minute slots: the sun that came (`seen`), the sun the forecast promises for the rest (`ahead`),
    the clear sky above both, and the expensive hours."""
    r, w = s.runner, s.watch
    d, plan = r.last_decision, r.plan
    start = min(w.first_seen.hour if w.first_seen else 5, 5) * 60
    this = floor_slot(d.time)
    promised = {sl.start: sl for sl in plan.slots}
    sky = clear_sky(r, day0)
    seen, ahead, clear, pricey = [], [], [], []
    for m in range(start, 1440, SLOT_MIN):
        t = day0 + timedelta(minutes=m)
        sl = promised.get(t)
        seen.append(None if t > this or w.sun_seen(t) is None else _r(w.sun_seen(t)))
        ahead.append(_r(sl.solar_kw) if sl is not None and t >= this else None)
        clear.append(_r(sky(t + SLOT / 2)))
        pricey.append(t in w.pricey if t < this else bool(sl and sl.buy >= plan.expensive_price))
    spans, run = [], None
    for i, on in enumerate(pricey + [False]):
        if on and run is None:
            run = i
        elif not on and run is not None:
            spans.append([start + run * SLOT_MIN, start + i * SLOT_MIN])
            run = None
    return {"start_min": start, "end_min": 1440, "step_min": SLOT_MIN, "seen": seen, "ahead": ahead, "clear": clear,
            "pricey": spans, "peak_kw": _r(max(max(clear), r.cfg.solar.peak_kw * 0.5))}


# ---------- everything ----------

def video(s: DemoSession) -> dict:
    r, w = s.runner, s.watch
    if r is None or r.last_decision is None or r.plan is None or w is None or not w.lines:
        return {"state": s.status.state, "scenarios": views.scenarios(s)}
    d, cfg = r.last_decision, r.cfg
    day0 = _day0(w, d)
    rise, set_ = views.daylight(cfg, day0 + timedelta(hours=12))
    clear = clear_sky(r, day0)(d.time)
    t = next((x for x in r.compare.all_days() if x.day == w.day), None)      # the fair count of the day shown
    days = {x["id"]: x for x in views.scenarios(s)}
    today = w.day.isoformat()
    headlines = [{"id": st["id"], "t": st["t"][11:16], "min": int(st["t"][11:13]) * 60 + int(st["t"][14:16]),
                  "kind": st["cause"]["kind"], "severity": st["severity"],
                  "cause": st["cause"]["label"], "effect": st["effect"]["label"]}
                 for st in s.stories if st["severity"] != "info" and st["t"][:10] == today
                 and st["effect"]["kind"] != "phone"][-HEADLINES:]        # the morning message is the phone's
    return {
        "state": s.status.state, "scenario": s.status.scenario, "mode": "live" if s.live else "demo",
        "title": days.get(s.status.scenario, {}).get("title", ""), "place": cfg.home.name,
        "date": f"{day0:%A} {day0.day} {day0:%B}",
        # the clock: the page moves it itself between two messages, `speed` house-seconds per real second
        "t": d.time.isoformat(timespec="seconds"), "clock": d.time.strftime("%H:%M"),
        "min": _r(_min(d.time, day0) + d.time.second / 60, 2),
        "speed": _r(r.clock.speed if s.status.state == "playing" else 0.0, 1),
        "speed_x": s.status.speed,
        "sun": {"rise_min": _min(rise, day0) if rise else None, "set_min": _min(set_, day0) if set_ else None,
                "kw": _r(d.solar_kw), "clear_kw": _r(clear),
                "cloud": cloud_cover(d.solar_kw, clear, cfg.solar.peak_kw), "source": r.sun_source},
        "phase": views.phase(cfg, d.time),
        "now": now(s),
        "why": d.reason,
        "stories": headlines,
        "machines": [machine(s, a, day0) for a in cfg.appliances],
        "chips": chips(s),
        "strip": strip(s, day0),
        "flows": views.flows(d),
        "people": {"home": d.home, "awake": d.awake},
        "car": car(s) if cfg.ev else None,
        "saved": {"amount": _r(t.saved) if t else 0.0, "text": money(cfg, t.saved if t else 0.0, "en")},
        "scenarios": views.scenarios(s),
    }
