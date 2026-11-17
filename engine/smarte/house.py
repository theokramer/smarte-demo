"""Everything about the house itself: who is home, the rooms, the heat pump and water tank physics,
the machine jobs and the (simulated) car."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Optional

from .clock import elapsed
from .config import Appliance, Config, in_any
from .weather import sun_elevation_deg


# ---------- who is home? (from the routine) ----------

def _between(t: datetime, a: time, b: time) -> bool:
    m, ma, mb = t.hour * 60 + t.minute, a.hour * 60 + a.minute, b.hour * 60 + b.minute
    return ma <= m < mb if ma <= mb else (m >= ma or m < mb)


def is_awake(cfg: Config, t: datetime) -> bool:
    d = cfg.routine.day(t)
    return _between(t, d.wake, d.sleep)


def is_home(cfg: Config, t: datetime) -> bool:
    d = cfg.routine.day(t)
    return not (d.leave and d.back and _between(t, d.leave, d.back))


def car_home(cfg: Config, t: datetime) -> bool:
    return cfg.routine.day(t).car_stays or is_home(cfg, t)   # the car leaves and returns with the commute


def next_back(cfg: Config, t: datetime) -> Optional[datetime]:
    """When someone comes home next (None if someone is home)."""
    if is_home(cfg, t):
        return None
    d = cfg.routine.day(t)
    back = t.replace(hour=d.back.hour, minute=d.back.minute, second=0, microsecond=0)
    return back if back > t else back + timedelta(days=1)


def next_departure(cfg: Config, t: datetime) -> Optional[datetime]:
    """Next time the car leaves (looks up to a week ahead)."""
    for i in range(8):
        day = (t + timedelta(days=i)).date()
        r = cfg.routine.weekend if day.weekday() >= 5 else cfg.routine.weekdays
        if r.leave and not r.car_stays:
            dep = datetime.combine(day, r.leave, tzinfo=t.tzinfo)
            if dep > t:
                return dep
    return None


def is_dark(cfg: Config, t: datetime) -> bool:
    return sun_elevation_deg(t, cfg.home.latitude, cfg.home.longitude) < 6


@dataclass
class People:
    home: bool
    awake: bool
    back_at: Optional[datetime]

    @property
    def active(self) -> bool:       # someone is home and awake
        return self.home and self.awake


def people(cfg: Config, t: datetime, override_home: Optional[bool] = None) -> People:
    home = is_home(cfg, t) if override_home is None else override_home
    return People(home, is_awake(cfg, t), None if home else next_back(cfg, t))


# ---------- loads that can't be moved ----------

def fixed_loads(cfg: Config, t: datetime, p: People) -> tuple[float, dict[int, bool], bool]:
    """Fridge etc. + lights (home, awake, dark) + cooking at mealtimes. Returns (kW, {led: on}, cooking)."""
    dark = is_dark(cfg, t)
    cooking = p.active and in_any(cfg.routine.meals, t)
    leds = {}
    for r in cfg.rooms:
        on = p.active and dark
        if r.name.lower().startswith("kitchen") and cooking:
            on = True
        leds[r.led] = on
    kw = cfg.always_on_kw + sum(r.kw for r in cfg.rooms if leds[r.led]) + (cfg.cooking_kw if cooking else 0.0)
    return kw, leds, cooking


# ---------- heat pump / AC ----------

@dataclass
class Band:
    lo: float
    hi: float
    label: str
    hours_left: Optional[float] = None    # "getting ready for you": until people need it


RECOVER_H = 2.0     # someone is up and it's too cold: get back to comfort within this time
MAX_LEAD_H = 10.0   # on very cold days the heat pump alone would need days: the backup heater closes the gap


def preheat_hours(cfg: Config, indoor: float, t_out: float) -> float:
    """How long the heat pump needs to bring the house back to comfort (plus a little margin)."""
    c = cfg.climate
    if t_out < c.heat_below:
        gap, mode, target = (c.heat_to - c.tolerance + 0.5) - indoor, "heat", c.heat_to
    elif t_out > c.cool_above:
        gap, mode, target = indoor - (c.cool_to + c.tolerance - 0.5), "cool", c.cool_to
    else:
        return 0.0
    if gap <= 0:
        return 0.0
    net_kw = c.max_kw * cop(cfg, mode, t_out) - c.heat_loss_kw_per_k * abs(target - t_out)
    return min(MAX_LEAD_H, gap * c.heat_capacity_kwh_per_k / max(0.3, net_kw) + 0.5)


def comfort_band(cfg: Config, t: datetime, p: People, indoor: Optional[float] = None,
                 t_out: Optional[float] = None) -> Band:
    c = cfg.climate
    lead = c.preheat_before_back_h
    if indoor is not None and t_out is not None:
        lead = max(lead, preheat_hours(cfg, indoor, t_out))
    ready_at = p.back_at
    back_soon = p.back_at is not None and (p.back_at - t) <= timedelta(hours=lead)
    if p.home and not p.awake:                       # sleeping: be warm again when people get up
        d = cfg.routine.day(t)
        wake = t.replace(hour=d.wake.hour, minute=d.wake.minute, second=0, microsecond=0)
        wake = wake if wake > t else wake + timedelta(days=1)
        ready_at = wake
        back_soon = (wake - t) <= timedelta(hours=lead)
    if p.active or back_soon:
        return Band(c.heat_to - c.tolerance, c.cool_to + c.tolerance,
                    "comfort" if p.active else "getting ready for you",
                    None if p.active else (ready_at - t).total_seconds() / 3600)
    if p.home:
        return Band(c.sleep_min, c.sleep_max, "night")
    return Band(c.away_min, c.away_max, "away")


def season(cfg: Config, t_out: float) -> str:
    c = cfg.climate
    return "heat" if t_out < c.heat_below else "cool" if t_out > c.cool_above else "mild"


def cop(cfg: Config, mode: str, t_out: float) -> float:
    c = cfg.climate
    if mode == "heat":
        return c.cop_heat * max(0.6, min(1.4, 1 + 0.025 * (t_out - 7)))
    return c.cop_cool * max(0.6, min(1.3, 1 - 0.02 * (t_out - 27)))


def backup_needed(cfg: Config, indoor: float, t_out: float, target: float, hours_left: Optional[float] = None) -> float:
    """Electric backup heater: only what the heat pump at full power can't deliver in time. Returns kW."""
    c = cfg.climate
    if not c.backup_kw:
        return 0.0
    hours = RECOVER_H if hours_left is None else max(0.25, hours_left)
    wanted = c.heat_loss_kw_per_k * (target - t_out) + (target - indoor) * c.heat_capacity_kwh_per_k / hours
    return max(0.0, min(c.backup_kw, wanted - c.max_kw * cop(cfg, "heat", t_out)))


def hvac_step(cfg: Config, indoor: float, t_out: float, elec_kw: float, mode: str, solar_kw: float, dt_h: float,
              backup_kw: float = 0.0) -> float:
    c = cfg.climate
    q = backup_kw
    if elec_kw > 0:
        q += elec_kw * cop(cfg, mode, t_out) * (1 if mode == "heat" else -1)
    gain = c.heat_loss_kw_per_k * (t_out - indoor) + q + c.solar_gain * solar_kw
    return indoor + gain * dt_h / c.heat_capacity_kwh_per_k


def hvac_need_kw(cfg: Config, indoor_target: float, t_out: float, mode: str) -> float:
    """Electric power that just holds a temperature (used for planning)."""
    c = cfg.climate
    loss = c.heat_loss_kw_per_k * abs(indoor_target - t_out)
    return min(c.max_kw, loss / cop(cfg, mode, t_out))


# ---------- machine jobs ----------

@dataclass
class Job:
    name: str
    cycle: date                 # the day this load of laundry/dishes belongs to
    ready_at: datetime
    done_by: datetime
    state: str = "waiting"      # waiting -> running -> done
    start: Optional[datetime] = None
    end: Optional[datetime] = None

    def latest_start(self, a: Appliance) -> datetime:
        return self.done_by - timedelta(minutes=a.minutes)


def can_start(cfg: Config, a: Appliance, t: datetime, p: People) -> tuple[bool, str]:
    if a.noisy and in_any(cfg.routine.quiet_hours, t):
        return False, "quiet hours"
    if a.start == "manual" and not p.active:
        return False, "needs someone at home to start it"
    return True, ""


# ---------- state ----------

@dataclass
class HouseState:
    ev_soc_kwh: float = 0.0
    car_home: bool = True
    indoor_c: float = 20.0
    tank_c: float = 50.0
    jobs: dict = field(default_factory=dict)
    draws_done: set = field(default_factory=set)
    water_storing: bool = False     # the tank is taking spare sun right now
    money: float = 0.0
    energy: dict = field(default_factory=lambda: {k: 0.0 for k in (
        "solar", "bought", "sold", "ev_in", "ev_out", "curtailed", "house", "climate", "water", "machines", "driving",
        "backup")})

    @classmethod
    def initial(cls, cfg: Config, t: Optional[datetime] = None) -> "HouseState":
        s = cls()
        if cfg.ev:
            s.ev_soc_kwh = cfg.ev.start_soc * cfg.ev.capacity_kwh
        if cfg.climate:
            s.indoor_c = cfg.climate.start_temp
        if cfg.water:
            s.tank_c = cfg.water.start_c
        if t is not None:
            s.car_home = car_home(cfg, t)
            if cfg.water:   # showers earlier today already happened before we started
                for i, (at, _kwh) in enumerate(cfg.water.draws):
                    if datetime.combine(t.date(), at, tzinfo=t.tzinfo) <= t:
                        s.draws_done.add((t.date(), i))
        return s

    def ev_soc(self, cfg: Config) -> float:
        return self.ev_soc_kwh / cfg.ev.capacity_kwh if cfg.ev else 0.0


def update_jobs(cfg: Config, state: HouseState, now: datetime) -> list[str]:
    """Finish running jobs and create new ones once machines are loaded. Returns event texts."""
    events = []
    for a in cfg.appliances:
        j = state.jobs.get(a.name)
        if j and j.state == "running" and elapsed(j.end, now) >= timedelta(0):
            j.state = "done"
            events.append(f"{a.name} finished")
    for a in cfg.appliances:
        j = state.jobs.get(a.name)
        if a.after:
            dep = state.jobs.get(a.after)
            if dep and dep.state == "done" and (j is None or j.cycle != dep.cycle):
                done_by = max(a.done_by.on(dep.cycle, now.tzinfo), dep.end + timedelta(minutes=a.minutes))
                state.jobs[a.name] = Job(a.name, dep.cycle, dep.end, done_by)
                events.append(f"{a.name} is ready (after the {a.after.lower()})")
        else:
            ready = a.ready.on(now.date(), now.tzinfo)
            if a.runs_on(now) and now >= ready and (j is None or (j.cycle != now.date() and j.state == "done")):
                state.jobs[a.name] = Job(a.name, now.date(), ready, a.done_by.on(now.date(), now.tzinfo))
                events.append(f"{a.name} loaded")
    return events


def car_events(cfg: Config, state: HouseState, now: datetime) -> list[str]:
    """Car leaves / comes back with the commute; it comes back with less energy."""
    if not cfg.ev:
        return []
    home = car_home(cfg, now)
    if home == state.car_home:
        return []
    state.car_home = home
    if home:
        used = min(cfg.ev.trip_kwh, state.ev_soc_kwh)
        state.ev_soc_kwh -= used
        state.energy["driving"] += used
        return [f"car is back ({used:.0f} kWh used driving)"]
    return ["car left"]


TANK_MARGIN_K = 0.5   # left above the minimum after a shower
TANK_PLAN_MARGIN_K = 1.0  # the plan aims a little higher, so normal losses don't trigger the last call


def next_draw(cfg: Config, now: datetime) -> tuple[Optional[datetime], float]:
    """The next shower: when, and how many kWh."""
    when, amount = None, 0.0
    for at, kwh in cfg.water.draws:
        d = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        d = d if d > now else d + timedelta(days=1)
        if when is None or d < when:
            when, amount = d, kwh
    return when, amount


def ready_temp(cfg: Config, draw_kwh: float) -> float:
    """Warm enough that this shower doesn't take the tank below its minimum."""
    w = cfg.water
    return max(w.normal_c, w.min_c + TANK_MARGIN_K + draw_kwh / w.tank_kwh_per_k)


def water_draws(cfg: Config, state: HouseState, now: datetime, p: People) -> list[str]:
    """Showers etc. cool the tank down (only if someone is home)."""
    if not cfg.water:
        return []
    events = []
    for i, (at, kwh) in enumerate(cfg.water.draws):
        key = (now.date(), i)
        when = datetime.combine(now.date(), at, tzinfo=now.tzinfo)
        if key not in state.draws_done and now >= when:
            state.draws_done.add(key)
            if p.home:
                state.tank_c = max(15.0, state.tank_c - kwh / cfg.water.tank_kwh_per_k)
                events.append(f"hot water used ({kwh:.1f} kWh)")
    return events
