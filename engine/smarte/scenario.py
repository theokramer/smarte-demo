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
SCHEMA = {
    "date": None, "market": None, "base_config": None, "seconds_per_day": None, "start": None,
    # a cloud is a surprise unless `forecast: true` (the weather service saw it coming)
    "sun": {"curve": None, "peak_kw": None,
            "clouds": [{"at": None, "minutes": None, "factor": None, "forecast": None}]},
    "temperature": {"min": None, "max": None},
    "prices": {"import": None, "negative_hours": None, "export": None},
    "routine": {"weekdays": _DAY, "weekend": _DAY},
    "loads": "machine names",                      # {Washer: "10:45"}: when a machine is loaded
    "hot_water": [{"at": None, "kwh": None}],      # when people shower
    "start_state": {"ev_soc": None, "tank_c": None, "t_in": None},
    "chapters": [{"at": None, "title": None}],
}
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
        if key == "negative_hours":
            if not isinstance(value, list):
                raise ScenarioError(f"{where}.{key}: expected a list of time windows")
            continue
        check_schema(value, schema[key], f"{where}.{key}")


def check_chapters(chapters: list[dict]) -> None:
    for c in chapters:
        word = ENGINE_WORDS.search(c.get("title", ""))
        if word:
            raise ScenarioError(f"chapter {c.get('at')} says \"{word.group(0)}\": titles describe the world, "
                                f"not what the engine does: {c['title']!r}")


@dataclass
class Scenario:
    raw: dict
    cfg: Config
    start: datetime
    seconds_per_day: float = 360
    clouds: list[tuple[datetime, datetime, float]] = field(default_factory=list)            # surprises
    forecast_clouds: list[tuple[datetime, datetime, float]] = field(default_factory=list)   # in the forecast too
    chapters: list[tuple[str, str]] = field(default_factory=list)

    def forecast(self) -> "ScenarioForecast":
        return ScenarioForecast(self)

    def prices(self) -> "ScenarioPrices":
        return ScenarioPrices(self)


class ScenarioForecast(SolarForecast):
    """The forecast knows the clear sky and the clouds marked `forecast: true`; other clouds are a surprise."""

    def __init__(self, sc: Scenario):
        super().__init__(sc.cfg, offline=True)
        self.sc = sc
        self.refresh(sc.start)

    def refresh(self, now: datetime) -> None:
        cfg, raw = self.sc.cfg, self.sc.raw
        day0 = self.sc.start.replace(hour=0, minute=0) - timedelta(days=1)
        self.solar, self.clouds, _ = synthetic_forecast(cfg, day0, hours=120, cloudiness={d: 0.0 for d in range(6)})
        t = raw.get("temperature", {"min": 13, "max": 24})
        mid, amp = (t["min"] + t["max"]) / 2, (t["max"] - t["min"]) / 2
        steps = []
        for i in range(120 * 4):
            s = day0 + timedelta(minutes=15 * i)
            hour = s.hour + s.minute / 60
            steps.append(Step(s, s + timedelta(minutes=15), mid + amp * math.cos(2 * math.pi * (hour - 15) / 24)))
        self.temps = StepSeries(steps)
        self.source = "scenario"

    def solar_kw(self, t: datetime) -> float:
        kw = super().solar_kw(t)
        for start, end, factor in self.sc.forecast_clouds:
            if start <= t < end:
                kw *= factor
        return kw

    def actual_solar_kw(self, t: datetime) -> float:
        kw = self.solar_kw(t)
        for start, end, factor in self.sc.clouds:
            if start <= t < end:
                kw *= factor
        return kw


class ScenarioPrices(PriceBook):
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
        steps = []
        for i in range(120):
            s = day0 + timedelta(hours=i)
            v = SPOT_PROFILES[name][s.hour]
            if s.date() == self.sc.start.date() and any(w.contains(s) for w in negative):
                v = NEGATIVE_SPOT
            steps.append(Step(s, s + timedelta(hours=1), v))
        self.spot = StepSeries(steps)
        self.spot_source = "scenario"


def _overrides(raw: dict) -> dict:
    """Turn the scenario's world into config settings."""
    out: dict = {}
    if "routine" in raw:
        out["routine"] = raw["routine"]
    s = raw.get("start_state", {})
    if "ev_soc" in s:
        out.setdefault("ev", {})["start_soc"] = s["ev_soc"]
    if "tank_c" in s:
        out.setdefault("water_heater", {})["start_c"] = s["tank_c"]
    if "t_in" in s:
        out.setdefault("climate", {}).setdefault("building", {})["start_temp"] = s["t_in"]
    if "hot_water" in raw:
        out.setdefault("water_heater", {})["draws"] = raw["hot_water"]
    if "peak_kw" in raw.get("sun", {}):
        out.setdefault("solar", {})["peak_kw"] = raw["sun"]["peak_kw"]
    if "export" in raw.get("prices", {}):
        out.setdefault("prices", {}).setdefault("export", {})["mode"] = raw["prices"]["export"]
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
    tz = cfg.home.tz
    day = datetime.strptime(str(raw["date"]), "%Y-%m-%d").date()
    at = lambda hhmm: datetime.combine(day, hhmm_to_time(hhmm), tzinfo=tz)
    span = lambda c: (at(c["at"]), at(c["at"]) + timedelta(minutes=c["minutes"]), c["factor"])
    cl = raw.get("sun", {}).get("clouds", [])
    return Scenario(raw, cfg, at(raw.get("start", "05:30")), float(raw.get("seconds_per_day", 360)),
                    clouds=[span(c) for c in cl if not c.get("forecast")],
                    forecast_clouds=[span(c) for c in cl if c.get("forecast")],
                    chapters=[(c["at"], c["title"]) for c in raw.get("chapters", [])])
