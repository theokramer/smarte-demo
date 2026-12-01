"""The live page (`/inputs`): what the engine is being told right now and how fresh it is, what it decides, and its plan.

Read-only. It reads the running live house and never asks a service itself, so the page can't show anything the engine
didn't get. Where the engine fell back on something (old forecast, offline curve, no board), the page says so.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from smarte.arduino import sensor_light
from smarte.clock import elapsed
from smarte.prices import AWATTAR_URL, ENTSOE_URL
from smarte.runner import FETCH_EVERY
from smarte.today import cents
from smarte.weather import OPEN_METEO_URL

from .session import DemoSession
from .views import daylight, flows, now_line

STUCK_S = 45            # a download may hold the engine up for two timeouts of 15 s; longer than this means it stopped


def _host(url: str) -> str:
    return url.split("/")[2]


def _minutes(asked: Optional[datetime], now: datetime) -> Optional[int]:
    return None if asked is None else max(0, int(elapsed(asked, now).total_seconds() // 60))


def stopped(s: DemoSession, now: datetime) -> bool:
    """The engine doesn't decide any more (for example the board was unplugged)."""
    if s.autostep and (s._thread is None or not s._thread.is_alive()):
        return True
    return elapsed(s.runner.last_decision.time, now).total_seconds() > STUCK_S


def _facing(azimuth: float) -> str:
    """Open-Meteo's azimuth: 0 = south, -90 = east, 90 = west."""
    return ("south", "south-west", "west", "north-west", "north", "north-east", "east", "south-east")[round(azimuth / 45) % 8]


def _decides(s: DemoSession) -> dict:
    """The house's place, the last decision and the plan, all read off the engine."""
    r = s.runner
    d, plan, cfg, fc = r.last_decision, r.plan, r.cfg, r.forecast
    rise, set_ = daylight(cfg, d.time)
    known = fc.solar.end                                   # later hours repeat another day: say so in the chart
    spot_end = r.prices.spot.end if r.prices.needs_spot else None
    slots = plan.slots
    solar = cfg.solar
    return {
        "where": {"name": cfg.home.name, "country": cfg.home.country,
                  "how": s.place.how if s.place else "the settings", "exact": bool(s.place and s.place.exact),
                  "can_locate": s.find_place is not None,
                  "lat": cfg.home.latitude, "lon": cfg.home.longitude,
                  "panels": f"{solar.peak_kw:g} kW solar roof, facing {_facing(solar.azimuth)}, tilted {solar.tilt:g}°",
                  "sunrise": f"{rise:%H:%M}" if rise else None, "sunset": f"{set_:%H:%M}" if set_ else None},
        "decision": {**now_line(d), "reason": d.reason, "light": d.outputs.light, "washer": d.outputs.motor > 0},
        "power": {**flows(d), "sun": round(d.solar_kw, 2), "house": round(d.house_kw, 2),
                  "machines": round(d.machines_kw, 2), "heat": round(d.climate_kw, 2), "water": round(d.water_kw, 2),
                  "always": round(d.fixed_kw, 2)},
        "house": {"indoor_c": round(d.indoor_c, 1), "tank_c": round(d.tank_c), "car_pct": round(100 * d.ev_soc),
                  "has_car": bool(cfg.ev), "car_home": d.car_home, "people": d.devices.get("Home", "")},
        "devices": [{"name": k, "text": v} for k, v in d.devices.items() if k != "Home"],
        "plan": {"unit": " ct" if cfg.home.currency == "€" else "¢", "made": f"{plan.made_at:%H:%M}", "notes": list(plan.notes),
                 "expensive": cents(cfg, plan.expensive_price) if plan.slots else None,
                 "cheap": cents(cfg, plan.cheap_price) if plan.slots else None,
                 "jobs": [{"name": k, "from": (j.start - slots[0].start).total_seconds() / 900,
                           "slots": next((a.minutes for a in cfg.appliances if a.name == k), 0) / 15}
                          for k, j in plan.jobs.items()],
                 "slots": [{"t": f"{x.start:%a %H:%M}", "sun": round(x.solar_kw, 2), "use": round(x.base_kw, 2),
                            "buy": round(100 * x.buy, 1), "out": round(x.t_out, 1),
                            "sun_known": known is not None and x.start < known,
                            "price_known": not r.prices.needs_spot or (spot_end is not None and x.start < spot_end)}
                           for x in slots]},
        "events": [{"t": t, "text": e} for t, e in list(r.events)[-6:]][::-1],
    }


def inputs(s: DemoSession, now: Optional[datetime] = None) -> dict:
    r = s.runner
    if r is None or r.last_decision is None or not s.live:
        return {"live": False, "state": s.status.state, "day": s.status.scenario}
    d, cfg = r.last_decision, r.cfg
    now = now or datetime.now(cfg.home.tz)

    # weather: only a value the service gave for this very hour counts as one
    fc, temp, cloud = r.forecast, r.forecast.temps.at(d.time, 0), r.forecast.clouds.at(d.time, 0)
    age = _minutes(r._last_fetch["forecast"][0], now)
    fresh = age is not None and age <= 2 * FETCH_EVERY["forecast"].total_seconds() / 60
    if fc.source == "Open-Meteo" and temp is not None:
        state, note = ("ok", "") if fresh else ("old", "an old answer")
    elif fc.source.startswith("Open-Meteo"):
        state, note = "old", "the service didn't answer: an earlier forecast"
    else:
        state, note = "none", "the service didn't answer: a made-up standard day"
    weather = {"state": state, "note": note, "source": f"Open-Meteo · {_host(OPEN_METEO_URL)}", "age_min": age,
               "temp_c": round(d.t_out, 1), "cloud": None if cloud is None else round(cloud),
               "sun_kw": round(fc.solar.at(d.time, 0) or 0.0, 2)}

    # prices
    pb, spot = r.prices, r.prices.spot.at(d.time, 0)
    age = _minutes(r._last_fetch["prices"][0], now)
    fresh = age is not None and age <= 2 * FETCH_EVERY["prices"].total_seconds() / 60
    entsoe = pb.imp.get("source", "awattar") == "entsoe"
    source = f"ENTSO-E · {_host(ENTSOE_URL)}" if entsoe else f"aWATTar · {_host(AWATTAR_URL)}"
    if not pb.needs_spot:
        state, note, source, age = "ok", "", "the tariff in the settings, not a live price", None
    elif pb.spot_source.startswith("offline"):
        state, note = "none", "the exchange didn't answer: a made-up standard day"
    elif spot is None:
        state, note = "none", "no price for this hour: another day's price or the standard price"
    else:
        state, note = ("ok", "") if fresh else ("old", "an old answer")
    if s.place and not s.place.prices_fit:
        state, note = "none", "no prices for this place yet: another place's stand in"
    price = {"state": state, "note": note, "source": source, "age_min": age, "buy": cents(cfg, d.buy),
             "sell": cents(cfg, d.sell), "exchange": None if spot is None or not pb.needs_spot else cents(cfg, spot)}

    # the photo sensor
    raw = getattr(r.link, "raw", None)
    if getattr(r.link, "follows_forecast", False):
        state, note = "none", s.link_error or "no board: the forecast stands in for the sensor"
    elif raw is None:
        state, note = "none", "the board sent no reading yet: the forecast stands in for the sensor"
    else:
        state, note = "ok", ""
    light = {"state": state, "note": note, "source": f"Arduino A0 · {s.board}", "raw": None if raw is None else round(raw),
             "percent": None if raw is None else round(100 * sensor_light(raw, cfg.sensor, direct=True)),
             "sun_kw": round(d.solar_kw, 2)}

    return {**_decides(s), "live": True, "stopped": stopped(s, now), "place": cfg.home.name, "clock": f"{d.time:%H:%M:%S}",
            "date": f"{d.time:%a} {d.time.day} {d.time:%b %Y}", "zone": cfg.home.timezone,
            "weather": weather, "price": price, "light": light}
