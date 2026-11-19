"""Scripted days. Only the world is simulated: a scenario holds inputs (routine, load times, start
temperatures, weather, prices) and never outcomes. What the house does is decided by the engine.

The schema below is a whitelist, so anything that isn't a known input is rejected.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import yaml

from .config import Config, DayTime, Window, hhmm_to_time, load_config
from .prices import PriceBook
from .series import Step, StepSeries
from .weather import SolarForecast, synthetic_forecast


class ScenarioError(ValueError):
    pass


_DAY = {"wake": None, "sleep": None, "leave": None, "back": None, "car": None}
_CURVE = lambda unit: {"step_minutes": None, unit: "numbers"}      # one day of values, e.g. 96 quarter hours
SCHEMA = {
    "date": None, "market": None, "base_config": None, "seconds_per_day": None, "start": None,
    "title": None, "subtitle": None,               # the day's name in the Director and the app
    "home": {"name": None, "latitude": None, "longitude": None, "timezone": None},
    # The sun: a clear sky, or the power the panels really made (`actual`, measured). `forecasts` is what the weather
    # service promised each time it was asked; without them the forecast is the clear sky / the measured curve.
    # A cloud is a surprise unless the weather service sees it: `forecast: true` = all day long,
    # `forecast_from: "11:00"` = only from then on (until then the forecast is too rosy)
    "sun": {"curve": None, "peak_kw": None, "tilt": None, "azimuth": None,
            "actual": _CURVE("kw"),
            "forecasts": [{"asked_at": None, "step_minutes": None, "kw": "numbers"}],
            "clouds": [{"at": None, "minutes": None, "factor": None, "forecast": None, "forecast_from": None}]},
    "temperature": {"min": None, "max": None, "actual": _CURVE("c")},
    # `exchange`: the exchange price that really applied (fees and VAT come on top, as on a dynamic tariff)
    "prices": {"import": None, "negative_hours": "strings", "export": None, "exchange": _CURVE("ct_per_kwh"),
               "fees_ct_per_kwh": None, "vat_percent": None, "sell_ct_per_kwh": None},
    "routine": {"weekdays": _DAY, "weekend": _DAY, "quiet_hours": None, "meals": "strings"},
    "loads": "machine names",                      # {Washer: "10:45"}: when a machine is loaded
    # what the machines are like and when they have to be done (never when they run: the engine decides that)
    "machines": "machine settings",
    "hot_water": [{"at": None, "kwh": None}],      # when people shower
    # `keep_percent`: the least the car keeps, for the next trip and as a reserve; the house never takes it lower
    "car": {"battery_kwh": None, "keep_percent": None},
    "start_state": {"ev_soc": None, "tank_c": None, "t_in": None},
    "chapters": [{"at": None, "title": None}],
}
MACHINE_SETTINGS = {"done_by", "kw", "minutes", "start", "noisy"}
# a chapter title says what happens in the world, not what the engine does
ENGINE_WORDS = re.compile(r"\b(charg\w*|starts?|started|heats?|heating|warms?|warming|cools?|cooling|stores?|storing|"
                          r"powers?\s+the|sav\w+|sells?|selling|buys?|buying|waits?|waiting|rests?|resting|pauses?|"
                          r"runs?|running|plan)\b|[€$¢]", re.I)
BASE_CONFIGS = {"DE": "germany.yaml", "CA": "california.yaml"}
CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

# exchange price over a day, €/kWh, hour by hour
SPOT_PROFILES = {
    "dynamic_typical_summer": [0.092, 0.088, 0.085, 0.083, 0.085, 0.092, 0.105, 0.118, 0.112, 0.095, 0.075, 0.055,
                               0.040, 0.032, 0.035, 0.050, 0.078, 0.112, 0.145, 0.158, 0.158, 0.145, 0.120, 0.100],
}
NEGATIVE_SPOT = -0.05


def check_schema(data, schema=SCHEMA, where: str = "scenario") -> None:
    """Reject everything that isn't a known input."""
    if schema is None:
        if isinstance(data, (dict, list)):
            raise ScenarioError(f"{where}: expected a plain value")
        return
    if schema == "machine names":
        if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
            raise ScenarioError(f"{where}: expected machine names with load times")
        return
    if schema == "machine settings":
        if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
            raise ScenarioError(f"{where}: expected machine names with their settings")
        for name, settings in data.items():
            for key in settings:
                if key not in MACHINE_SETTINGS:
                    raise ScenarioError(f"{where}.{name}.{key} is not an input ({', '.join(sorted(MACHINE_SETTINGS))}). "
                                        "When a machine runs is decided by the engine (see docs/SPEC.md §8.4).")
        return
    if schema == "numbers":
        if not isinstance(data, list) or not all(v is None or isinstance(v, (int, float)) for v in data):
            raise ScenarioError(f"{where}: expected a list of numbers")
        return
    if schema == "strings":
        if not isinstance(data, list) or not all(isinstance(v, str) for v in data):
            raise ScenarioError(f"{where}: expected a list of time windows")
        return
    if isinstance(schema, list):
        if not isinstance(data, list):
            raise ScenarioError(f"{where}: expected a list")
        for i, item in enumerate(data):
            check_schema(item, schema[0], f"{where}[{i}]")
        return
    if not isinstance(data, dict):
        raise ScenarioError(f"{where}: expected a section")
    for key, value in data.items():
        if key not in schema:
            raise ScenarioError(f"{where}.{key} is not an input. Scenarios describe the world, never what the "
                                "engine does (see docs/SPEC.md §8.4).")
        check_schema(value, schema[key], f"{where}.{key}")


def check_chapters(chapters: list[dict]) -> None:
    for c in chapters:
        word = ENGINE_WORDS.search(c.get("title", ""))
        if word:
            raise ScenarioError(f"chapter {c.get('at')} says \"{word.group(0)}\": titles describe the world, "
                                f"not what the engine does: {c['title']!r}")


class DayCurve:
    """One day of values at a fixed step (96 quarter hours, 24 hours, …). The days before and after look the same,
    because a scenario describes one day. A missing value is None."""

    def __init__(self, values: list, step_minutes: Optional[float] = None, where: str = "curve"):
        if not values:
            raise ScenarioError(f"{where}: no values")
        step = float(step_minutes or 1440 / len(values))
        if abs(step * len(values) - 1440) > 1e-6:
            raise ScenarioError(f"{where}: {len(values)} values of {step:g} minutes don't make a day "
                                f"(96 quarter hours or 24 hours do)")
        self.values, self.step = list(values), step

    def at(self, t: datetime) -> Optional[float]:
        return self.values[int((t.hour * 60 + t.minute + t.second / 60) // self.step)]


@dataclass
class Cloud:
    start: datetime
    end: datetime
    factor: float                              # what's left of the sun under it
    known_from: Optional[datetime] = None      # since when the weather service sees it (None = never: a surprise)


@dataclass
class Scenario:
    raw: dict
    cfg: Config
    start: datetime
    seconds_per_day: float = 360
    clouds: list[Cloud] = field(default_factory=list)
    chapters: list[tuple[str, str]] = field(default_factory=list)
    sun_actual: Optional[DayCurve] = None                 # what the panels really made (measured), else the clear sky
    sun_forecasts: list[tuple[datetime, DayCurve]] = field(default_factory=list)   # (asked at, what was promised)
    temp_actual: Optional[DayCurve] = None
    exchange: Optional[DayCurve] = None                   # the exchange price that really applied, €/kWh

    @property
    def title(self) -> str:
        return str(self.raw.get("title") or f"{self.cfg.home.name} · {self.start:%a %d %b %Y}")

    def forecast(self) -> "ScenarioForecast":
        return ScenarioForecast(self)

    def prices(self) -> "ScenarioPrices":
        return ScenarioPrices(self)


class ScenarioForecast(SolarForecast):
    """The scripted weather service. Asked at some time (`refresh`), it answers with what it knew at that time:
    the latest forecast it had given by then (a `forecasts` snapshot, else the clear sky or the measured curve) and the
    clouds it sees. A cloud it doesn't see yet is missing from the forecast; the real sky has every cloud."""
    local = True                # nothing to download, so it can be asked whenever the house's clock says so

    def __init__(self, sc: Scenario):
        super().__init__(sc.cfg, offline=True)
        self.sc = sc
        self.issued = sc.start  # when the forecast we hold was fetched
        self._build()

    def refresh(self, now: datetime) -> None:
        self.issued = now

    def _build(self) -> None:
        cfg, raw = self.sc.cfg, self.sc.raw
        day0 = self.sc.start.replace(hour=0, minute=0) - timedelta(days=1)
        self.solar, self.clouds, _ = synthetic_forecast(cfg, day0, hours=120, cloudiness={d: 0.0 for d in range(6)})
        t = raw.get("temperature", {})
        lo, hi = t.get("min", 13), t.get("max", 24)
        mid, amp = (lo + hi) / 2, (hi - lo) / 2
        steps = []
        for i in range(120 * 4):
            s = day0 + timedelta(minutes=15 * i)
            hour = s.hour + s.minute / 60
            steps.append(Step(s, s + timedelta(minutes=15), mid + amp * math.cos(2 * math.pi * (hour - 15) / 24)))
        self.temps = StepSeries(steps)
        self.source = "scenario (measured day)" if self.sc.sun_actual else "scenario"

    def _sky(self, t: datetime) -> float:
        """The sun without the scripted clouds: the measured curve, else the clear sky."""
        v = self.sc.sun_actual.at(t) if self.sc.sun_actual else None
        return SolarForecast.solar_kw(self, t) if v is None else v

    def _promised(self, t: datetime) -> float:
        """What the weather service last promised for t, as of `issued`. Before its first forecast of the day it holds
        that first one (the forecast from the evening before isn't in the script)."""
        known = [c for asked, c in self.sc.sun_forecasts if asked <= self.issued] or \
                [c for _, c in self.sc.sun_forecasts[:1]]
        for curve in reversed(known):               # an hour a later forecast left empty keeps the earlier value
            v = curve.at(t)
            if v is not None:
                return v
        return self._sky(t)

    def solar_kw(self, t: datetime) -> float:
        kw = self._promised(t)
        for c in self.sc.clouds:
            if c.known_from is not None and c.known_from <= self.issued and c.start <= t < c.end:
                kw *= c.factor
        return kw

    def actual_solar_kw(self, t: datetime) -> float:
        kw = self._sky(t)
        for c in self.sc.clouds:
            if c.start <= t < c.end:
                kw *= c.factor
        return kw

    def temperature(self, t: datetime) -> float:
        v = self.sc.temp_actual.at(t) if self.sc.temp_actual else None
        return super().temperature(t) if v is None else v


class ScenarioPrices(PriceBook):
    local = True

    def __init__(self, sc: Scenario):
        super().__init__(sc.cfg, offline=True)
        self.sc = sc
        self.refresh(sc.start)

    def refresh(self, now: datetime) -> None:
        p = self.sc.raw.get("prices", {})
        name = p.get("import", "dynamic_typical_summer")
        if name not in SPOT_PROFILES:
            raise ScenarioError(f"unknown price profile {name}; known: {', '.join(SPOT_PROFILES)}")
        negative = [Window.parse(w) for w in p.get("negative_hours", [])]
        day0 = self.sc.start.replace(hour=0, minute=0) - timedelta(days=1)
        curve = self.sc.exchange
        step = timedelta(minutes=curve.step) if curve else timedelta(hours=1)
        steps = []
        for i in range(int(timedelta(hours=120) / step)):
            s = day0 + i * step
            v = curve.at(s) if curve else None
            if v is None:                          # no measured price (for this hour): the typical profile
                v = SPOT_PROFILES[name][s.hour]
            if s.date() == self.sc.start.date() and any(w.contains(s) for w in negative):
                v = NEGATIVE_SPOT
            steps.append(Step(s, s + step, v))
        self.spot = StepSeries(steps)
        self.spot_source = "scenario (measured day)" if curve else "scenario"


def _overrides(raw: dict) -> dict:
    """Turn the scenario's world into config settings."""
    out: dict = {}
    if "routine" in raw:
        out["routine"] = raw["routine"]
    if "home" in raw:
        out["home"] = raw["home"]
    s = raw.get("start_state", {})
    if "battery_kwh" in raw.get("car", {}):
        out.setdefault("ev", {})["capacity_kwh"] = raw["car"]["battery_kwh"]
    if "keep_percent" in raw.get("car", {}):
        keep = float(raw["car"]["keep_percent"])
        if not 0 <= keep <= 100:
            raise ScenarioError("car.keep_percent: a share of the battery, 0 to 100")
        out.setdefault("ev", {}).update(reserve_soc=keep / 100, needed_soc_at_departure=keep / 100)
    if "ev_soc" in s:
        out.setdefault("ev", {})["start_soc"] = s["ev_soc"]
    if "tank_c" in s:
        out.setdefault("water_heater", {})["start_c"] = s["tank_c"]
    if "t_in" in s:
        out.setdefault("climate", {}).setdefault("building", {})["start_temp"] = s["t_in"]
    if "hot_water" in raw:
        out.setdefault("water_heater", {})["draws"] = raw["hot_water"]
    for key in ("peak_kw", "tilt", "azimuth"):
        if key in raw.get("sun", {}):
            out.setdefault("solar", {})[key] = raw["sun"][key]
    p = raw.get("prices", {})
    if "export" in p:
        out.setdefault("prices", {}).setdefault("export", {})["mode"] = p["export"]
    if "fees_ct_per_kwh" in p:
        out.setdefault("prices", {}).setdefault("import", {})["fees_per_kwh"] = p["fees_ct_per_kwh"] / 100
    if "vat_percent" in p:
        out.setdefault("prices", {}).setdefault("import", {})["vat"] = p["vat_percent"] / 100
    if "sell_ct_per_kwh" in p:
        out.setdefault("prices", {}).setdefault("export", {})["eeg_rate"] = p["sell_ct_per_kwh"] / 100
    return out


def load_scenario(path, base_dir: Optional[Path] = None) -> Scenario:
    path = Path(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    check_schema(raw)
    check_chapters(raw.get("chapters", []))
    if "date" not in raw:
        raise ScenarioError("scenario.date is missing")
    base = (base_dir or CONFIG_DIR) / raw.get("base_config", BASE_CONFIGS[raw.get("market", "DE")])
    cfg = load_config(base, _overrides(raw))
    names = {a.name for a in cfg.appliances}
    for name, at in raw.get("loads", {}).items():
        if name not in names:
            raise ScenarioError(f"loads.{name}: no such machine ({', '.join(sorted(names))})")
        a = cfg.appliance(name)
        if a.after:
            raise ScenarioError(f"loads.{name}: it is loaded when {a.after} finishes")
        a.ready = DayTime.parse(at)
        a.days = frozenset(range(7))               # the script says it is loaded on this day, whatever the weekday
    for name, settings in raw.get("machines", {}).items():
        if name not in names:
            raise ScenarioError(f"machines.{name}: no such machine ({', '.join(sorted(names))})")
        a = cfg.appliance(name)
        if "done_by" in settings:
            a.done_by = DayTime.parse(settings["done_by"])
        if "kw" in settings:
            a.kw = float(settings["kw"])
        if "minutes" in settings:
            a.minutes = int(settings["minutes"])
        if "start" in settings:
            if settings["start"] not in ("smart", "timer", "manual"):
                raise ScenarioError(f"machines.{name}.start: smart, timer or manual")
            a.start = settings["start"]
        if "noisy" in settings:
            a.noisy = bool(settings["noisy"])
    if raw.get("prices", {}).get("exchange") and cfg.prices["import"]["mode"] != "dynamic":
        raise ScenarioError("prices.exchange needs a home on a dynamic tariff (exchange price + fees). This home pays "
                            f"by {cfg.prices['import']['mode']}: leave the exchange price out.")
    tz = cfg.home.tz
    day = datetime.strptime(str(raw["date"]), "%Y-%m-%d").date()
    at = lambda hhmm: datetime.combine(day, hhmm_to_time(hhmm), tzinfo=tz)
    clouds = []
    for i, c in enumerate(raw.get("sun", {}).get("clouds", [])):
        if c.get("forecast") and c.get("forecast_from"):
            raise ScenarioError(f"sun.clouds[{i}]: `forecast: true` (seen all day) or `forecast_from` (seen from then "
                                "on), not both")
        known = at("00:00") if c.get("forecast") else at(c["forecast_from"]) if c.get("forecast_from") else None
        clouds.append(Cloud(at(c["at"]), at(c["at"]) + timedelta(minutes=c["minutes"]), c["factor"], known))
    sun, curve = raw.get("sun", {}), lambda d, unit, where: DayCurve(d[unit], d.get("step_minutes"), where)
    forecasts = sorted(((at(f["asked_at"]), curve(f, "kw", f"sun.forecasts[{i}]"))
                        for i, f in enumerate(sun.get("forecasts", []))), key=lambda x: x[0])
    ex = raw.get("prices", {}).get("exchange")
    return Scenario(raw, cfg, at(raw.get("start", "05:30")), float(raw.get("seconds_per_day", 360)), clouds=clouds,
                    sun_actual=curve(sun["actual"], "kw", "sun.actual") if sun.get("actual") else None,
                    sun_forecasts=forecasts,
                    temp_actual=curve(raw["temperature"]["actual"], "c", "temperature.actual")
                    if raw.get("temperature", {}).get("actual") else None,
                    exchange=DayCurve([None if v is None else v / 100 for v in ex["ct_per_kwh"]], ex.get("step_minutes"),
                                      "prices.exchange") if ex else None,
                    chapters=[(c["at"], c["title"]) for c in raw.get("chapters", [])])
