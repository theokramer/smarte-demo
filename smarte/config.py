"""Load the YAML home config into simple dataclasses."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


# ---------- time windows like "17:30-23:00" ----------

def _parse_hhmm(s: str) -> int:
    """'07:30' -> minutes after midnight. '24:00' is allowed."""
    h, m = s.strip().split(":")
    return int(h) * 60 + int(m)


@dataclass(frozen=True)
class Window:
    start_min: int
    end_min: int

    @classmethod
    def parse(cls, s: str) -> "Window":
        a, b = s.split("-")
        return cls(_parse_hhmm(a), _parse_hhmm(b))

    def contains(self, t: datetime) -> bool:
        m = t.hour * 60 + t.minute
        if self.start_min <= self.end_min:
            return self.start_min <= m < self.end_min
        return m >= self.start_min or m < self.end_min  # wraps past midnight


def in_any(windows: list[Window], t: datetime) -> bool:
    return any(w.contains(t) for w in windows)


def hhmm_to_time(s: str) -> time:
    m = _parse_hhmm(s)
    return time(m // 60 % 24, m % 60)


def next_occurrence(now: datetime, at: time) -> datetime:
    """Next datetime (>= now) at the given local clock time."""
    cand = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    return cand if cand >= now else cand + timedelta(days=1)


# ---------- config sections ----------

@dataclass
class Home:
    name: str
    country: str
    timezone: str
    latitude: float
    longitude: float
    currency: str = "€"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@dataclass
class Solar:
    peak_kw: float
    tilt: float
    azimuth: float
    performance_ratio: float = 0.85


@dataclass
class Sensor:
    dark_raw: int = 40
    bright_raw: int = 900


@dataclass
class Room:
    name: str
    led: int
    kw: float
    on: list[Window]


@dataclass
class Washer:
    kw: float
    duration_min: int
    motor_speed: int
    ready_at: time
    done_by: time


@dataclass
class EV:
    capacity_kwh: float
    start_soc: float
    max_charge_kw: float
    bidirectional: bool
    max_discharge_kw: float
    efficiency: float
    wear_cost_per_kwh: float
    departure: time
    needed_soc_at_departure: float
    reserve_soc: float
    plugged_in: list[Window]


@dataclass
class Config:
    home: Home
    solar: Solar
    sensor: Sensor
    prices: dict            # interpreted by smarte.prices
    always_on_kw: float
    rooms: list[Room]
    washer: Washer | None
    ev: EV | None
    ev_bar_leds: int = 4
    source_path: Path | None = field(default=None, repr=False)


def load_config(path: str | Path) -> Config:
    path = Path(path)
    raw = yaml.safe_load(path.read_text())

    rooms = [
        Room(r["name"], int(r["led"]), float(r["kw"]), [Window.parse(w) for w in r.get("lights_on", [])])
        for r in raw["house"].get("rooms", [])
    ]
    w = raw.get("appliances", {}).get("washer")
    washer = None
    if w:
        washer = Washer(float(w["kw"]), int(w["duration_min"]), int(w.get("motor_speed", 200)),
                        hhmm_to_time(w["ready_at"]), hhmm_to_time(w["done_by"]))
    e = raw.get("ev")
    ev = None
    if e:
        ev = EV(
            capacity_kwh=float(e["capacity_kwh"]), start_soc=float(e["start_soc"]),
            max_charge_kw=float(e["max_charge_kw"]), bidirectional=bool(e.get("bidirectional", False)),
            max_discharge_kw=float(e.get("max_discharge_kw", 0)), efficiency=float(e.get("efficiency", 0.95)),
            wear_cost_per_kwh=float(e.get("wear_cost_per_kwh", 0.03)), departure=hhmm_to_time(e["departure"]),
            needed_soc_at_departure=float(e["needed_soc_at_departure"]), reserve_soc=float(e["reserve_soc"]),
            plugged_in=[Window.parse(x) for x in e.get("plugged_in", ["00:00-24:00"])],
        )
    return Config(
        home=Home(**raw["home"]),
        solar=Solar(**raw["solar"]),
        sensor=Sensor(**raw.get("sensor", {})),
        prices=raw["prices"],
        always_on_kw=float(raw["house"].get("always_on_kw", 0.0)),
        rooms=rooms,
        washer=washer,
        ev=ev,
        ev_bar_leds=int(raw.get("display", {}).get("ev_bar_leds", 4)),
        source_path=path,
    )
