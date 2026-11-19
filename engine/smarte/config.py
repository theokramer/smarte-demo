"""Load the YAML home config into simple dataclasses."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import yaml


# ---------- times ----------

def _parse_hhmm(s: str) -> int:
    """'07:30' -> minutes after midnight. '24:00' is allowed."""
    h, m = str(s).strip().split(":")
    return int(h) * 60 + int(m)


def hhmm_to_time(s: str) -> time:
    m = _parse_hhmm(s)
    return time(m // 60 % 24, m % 60)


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


def next_occurrence(now: datetime, at: time) -> datetime:
    cand = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    return cand if cand >= now else cand + timedelta(days=1)


@dataclass(frozen=True)
class DayTime:
    """A clock time, optionally on the next day: '17:00' or '+1 17:00'."""
    t: time
    plus_days: int = 0

    @classmethod
    def parse(cls, s: str) -> "DayTime":
        s = str(s).strip()
        if s.startswith("+"):
            d, hm = s[1:].split(" ", 1)
            return cls(hhmm_to_time(hm), int(d))
        return cls(hhmm_to_time(s))

    def on(self, day: date, tz) -> datetime:
        return datetime.combine(day + timedelta(days=self.plus_days), self.t, tzinfo=tz)


# ---------- sections ----------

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
    dark_raw: int = 40                # covered
    bright_raw: int = 900             # room light: on a scripted day this is "the sky as scripted"
    sun_raw: Optional[int] = None     # a lamp or phone light right on it: full sun when the sensor is the sun (live)


@dataclass
class DayRoutine:
    wake: time
    sleep: time
    leave: Optional[time] = None
    back: Optional[time] = None
    car_stays: bool = False           # an outing on foot: people leave, the car stays plugged in


@dataclass
class Routine:
    weekdays: DayRoutine
    weekend: DayRoutine
    quiet_hours: list[Window]
    meals: list[Window]

    def day(self, t: datetime) -> DayRoutine:
        return self.weekend if t.weekday() >= 5 else self.weekdays


@dataclass
class Room:
    name: str
    led: int
    kw: float


@dataclass
class Climate:
    led: Optional[int]
    max_kw: float
    cop_heat: float
    cop_cool: float
    heat_below: float
    cool_above: float
    heat_to: float
    cool_to: float
    tolerance: float
    sleep_min: float
    sleep_max: float
    away_min: float
    away_max: float
    store_heat_up_to: float
    store_cold_down_to: float
    preheat_before_back_h: float
    heat_loss_kw_per_k: float
    heat_capacity_kwh_per_k: float
    start_temp: float
    solar_gain: float
    backup_kw: float = 0.0            # electric backup heater for when the heat pump can't keep up


@dataclass
class WaterHeater:
    led: Optional[int]
    kw: float
    tank_kwh_per_k: float
    min_c: float
    normal_c: float
    max_c: float
    start_c: float
    loss_kw: float
    draws: list[tuple[time, float]]


@dataclass
class Appliance:
    name: str
    kw: float
    minutes: int
    ready: Optional[DayTime]          # None when it depends on another appliance
    after: Optional[str]              # name of the appliance that has to finish first
    done_by: DayTime
    start: str                        # smart | timer | manual
    noisy: bool
    led: Optional[int] = None
    motor_speed: int = 0              # > 0 means this appliance is the Arduino motor
    days: frozenset = frozenset(range(7))   # weekdays it is loaded on (0 = Monday); `after` machines follow

    def runs_on(self, t: datetime) -> bool:
        return t.weekday() in self.days


@dataclass
class EV:
    capacity_kwh: float
    start_soc: float
    max_charge_kw: float
    bidirectional: bool
    max_discharge_kw: float
    efficiency: float
    wear_cost_per_kwh: float
    trip_kwh: float
    needed_soc_at_departure: float
    reserve_soc: float


@dataclass
class Config:
    home: Home
    solar: Solar
    sensor: Sensor
    prices: dict
    routine: Routine
    always_on_kw: float
    cooking_kw: float
    rooms: list[Room]
    climate: Optional[Climate]
    water: Optional[WaterHeater]
    appliances: list[Appliance]
    ev: Optional[EV]
    ev_bar_leds: int = 4
    home_led: Optional[int] = None
    source_path: Optional[Path] = field(default=None, repr=False)

    def appliance(self, name: str) -> Appliance:
        return next(a for a in self.appliances if a.name == name)


def _day(d: dict) -> DayRoutine:
    return DayRoutine(hhmm_to_time(d["wake"]), hhmm_to_time(d["sleep"]),
                      hhmm_to_time(d["leave"]) if d.get("leave") else None,
                      hhmm_to_time(d["back"]) if d.get("back") else None,
                      d.get("car") == "home")


WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_days(value) -> frozenset:
    """`daily` or a list like [Mon, Wed, Sat]."""
    if value is None or value == "daily":
        return frozenset(range(7))
    try:
        return frozenset(WEEKDAYS.index(str(d).strip().lower()[:3]) for d in value)
    except ValueError:
        raise ValueError(f"unknown day in {value}: use Mon, Tue, Wed, Thu, Fri, Sat, Sun or `daily`")


def _merge(base: dict, over: dict) -> dict:
    """Settings in `over` win; nested sections are merged key by key."""
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _read_yaml(path: Path) -> dict:
    """Read a config file. `extends: other.yaml` starts from that file (path relative to this one)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    parent = raw.pop("extends", None)
    return _merge(_read_yaml(path.parent / parent), raw) if parent else raw


def load_config(path: str | Path, overrides: Optional[dict] = None) -> Config:
    """`overrides` are merged over the file (a scenario changes the world this way)."""
    raw = _merge(_read_yaml(Path(path)), overrides or {})
    r = raw["routine"]
    routine = Routine(_day(r["weekdays"]), _day(r["weekend"]),
                      [Window.parse(r["quiet_hours"])] if r.get("quiet_hours") else [],
                      [Window.parse(w) for w in r.get("meals", [])])

    climate = None
    if raw.get("climate"):
        c = raw["climate"]
        b = c["building"]
        climate = Climate(
            led=c.get("led"), max_kw=float(c["max_kw"]), cop_heat=float(c["cop_heat"]), cop_cool=float(c["cop_cool"]),
            heat_below=float(c["heat_below"]), cool_above=float(c["cool_above"]),
            heat_to=float(c["comfort"]["heat_to"]), cool_to=float(c["comfort"]["cool_to"]),
            tolerance=float(c["comfort"].get("tolerance", 1.0)),
            sleep_min=float(c["sleep"]["min"]), sleep_max=float(c["sleep"]["max"]),
            away_min=float(c["away"]["min"]), away_max=float(c["away"]["max"]),
            store_heat_up_to=float(c["store_heat_up_to"]), store_cold_down_to=float(c["store_cold_down_to"]),
            preheat_before_back_h=float(c.get("preheat_before_back_h", 2)),
            heat_loss_kw_per_k=float(b["heat_loss_kw_per_k"]), heat_capacity_kwh_per_k=float(b["heat_capacity_kwh_per_k"]),
            start_temp=float(b["start_temp"]), solar_gain=float(b.get("solar_gain", 0.0)),
            backup_kw=float(c.get("backup_kw", 0.0)))

    water = None
    if raw.get("water_heater"):
        w = raw["water_heater"]
        water = WaterHeater(w.get("led"), float(w["kw"]), float(w["tank_kwh_per_k"]), float(w["min_c"]),
                            float(w["normal_c"]), float(w["max_c"]), float(w["start_c"]), float(w.get("loss_kw", 0.05)),
                            [(hhmm_to_time(d["at"]), float(d["kwh"])) for d in w.get("draws", [])])

    apps = []
    for a in raw.get("appliances", []):
        ready = str(a["ready"])
        after = ready[len("after "):].strip() if ready.startswith("after ") else None
        apps.append(Appliance(
            name=a["name"], kw=float(a["kw"]), minutes=int(a["minutes"]),
            ready=None if after else DayTime.parse(ready), after=after, done_by=DayTime.parse(a["done_by"]),
            start=a.get("start", "smart"), noisy=bool(a.get("noisy", False)), led=a.get("led"),
            motor_speed=int(a.get("motor_speed", 200)) if a.get("output") == "motor" else 0,
            days=parse_days(a.get("days"))))

    ev = None
    if raw.get("ev"):
        e = raw["ev"]
        ev = EV(float(e["capacity_kwh"]), float(e["start_soc"]), float(e["max_charge_kw"]),
                bool(e.get("bidirectional", False)), float(e.get("max_discharge_kw", 0)), float(e.get("efficiency", 0.95)),
                float(e.get("wear_cost_per_kwh", 0.03)), float(e.get("trip_kwh", 0)),
                float(e["needed_soc_at_departure"]), float(e["reserve_soc"]))

    h = raw["house"]
    disp = raw.get("display", {})
    return Config(
        home=Home(**raw["home"]), solar=Solar(**raw["solar"]), sensor=Sensor(**raw.get("sensor", {})),
        prices=raw["prices"], routine=routine,
        always_on_kw=float(h.get("always_on_kw", 0)), cooking_kw=float(h.get("cooking_kw", 0)),
        rooms=[Room(x["name"], int(x["led"]), float(x["kw"])) for x in h.get("rooms", [])],
        climate=climate, water=water, appliances=apps, ev=ev,
        ev_bar_leds=int(disp.get("ev_bar_leds", 4)), home_led=disp.get("home_led"), source_path=path)
