"""Year validation: run the real engine through continuous days of synthetic weather and prices, a decision
every 5 minutes, and check the promises SmartE makes every single tick.

The world is seeded, so a run is repeatable. It is deliberately rougher than the demo day: cloudy spells, a cold
snap, a heatwave, and forecasts that are wrong (the planner sees the forecast, the house gets the real weather).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from .clock import DemoClock
from .config import Config, in_any, load_config
from .controller import EPS, Decision
from .prices import PriceBook
from .runner import Runner
from .series import Step, StepSeries
from .weather import SolarForecast, sun_elevation_deg

STEP_S = 300
COMFORT_MARGIN_K = 0.1      # the thermostat reacts after crossing the line, one tick later
TANK_MARGIN_K = 0.05
BALANCE_TOL_KW = 1e-9

RULES = {
    "comfort": "comfort whenever someone is home and awake",
    "hot_water": "hot water never below minimum",
    "car_departure": "car never leaves below its departure level",
    "deadline": "machines finish by their deadline",
    "quiet_hours": "no noisy machine in quiet hours",
    "manual_start": "no manual start with nobody home",
    "negative_export": "no export when it costs money",
    "energy_balance": "exact energy balance",
}

# monthly mean temperatures, daily swing, cloudiness in winter/summer
CLIMATES = {
    "DE": dict(means=[0.5, 1.5, 5, 10, 14.5, 18, 20, 19.5, 15, 10, 5, 1.5], swing=4.5, cloud=(0.72, 0.42), sigma=3.2),
    "US": dict(means=[10.5, 11.5, 12.5, 13.5, 15, 16.5, 17, 17.5, 18, 16.5, 13, 10.5], swing=5.0, cloud=(0.5, 0.15), sigma=2.0),
}
# stress events: (first day, days, added °C)
EXTREMES = {
    "DE": [(date(2026, 1, 14), 5, -11.0), (date(2026, 7, 14), 5, 11.0)],
    "US": [(date(2026, 1, 13), 3, -7.0), (date(2026, 7, 14), 5, 14.0)],
}
WEEKS = [date(2026, 1, 12), date(2026, 4, 13), date(2026, 7, 13), date(2026, 10, 12)]   # Mondays


class World:
    """A year of weather and prices: what is forecast, and what really happens."""

    def __init__(self, cfg: Config, first: date, days: int, seed: int = 2026):
        self.cfg, self.first, self.days = cfg, first, days
        rng = random.Random(f"{seed}-{cfg.home.country}")
        cl = CLIMATES[cfg.home.country]
        tz = cfg.home.tz
        n = days + 3
        cloud, temp_off, c, a = [], [], 0.5, 0.0
        for d in range(n):
            day = first + timedelta(days=d)
            summer = 0.5 - 0.5 * math.cos(2 * math.pi * (day.timetuple().tm_yday - 15) / 365)
            mean = cl["cloud"][0] + (cl["cloud"][1] - cl["cloud"][0]) * summer
            c = min(1.0, max(0.0, 0.6 * c + 0.4 * mean + rng.gauss(0, 0.2)))
            a = 0.8 * a + rng.gauss(0, cl["sigma"] * 0.6)
            extra = sum(k for s, length, k in EXTREMES.get(cfg.home.country, []) if s <= day < s + timedelta(days=length))
            cloud.append(c)
            temp_off.append(a + extra)
        cloud_fc = [min(1.0, max(0.0, x + rng.gauss(0, 0.18))) for x in cloud]
        temp_err = [rng.gauss(0, 1.0) for _ in range(n)]
        wind = [rng.gauss(0, 0.03) for _ in range(n)]

        sol_fc, sol_real, t_fc, t_real, spot = [], [], [], [], []
        peak = cfg.solar.peak_kw * cfg.solar.performance_ratio
        start = datetime(first.year, first.month, first.day, tzinfo=tz)
        passing = 1.0
        for i in range(n * 96):
            s = start + timedelta(minutes=15 * i)
            e = s + timedelta(minutes=15)
            d = i // 96
            hour = s.hour + s.minute / 60
            elev = sun_elevation_deg(s + timedelta(minutes=7.5), cfg.home.latitude, cfg.home.longitude)
            sun = max(0.0, math.sin(math.radians(elev)))
            clear = sun ** 1.15 * 1.05 * peak
            passing = min(1.15, max(0.4, 0.7 * passing + 0.3 + rng.gauss(0, 0.12)))    # clouds passing by
            sol_fc.append(Step(s, e, clear * (1 - 0.75 * cloud_fc[d])))
            sol_real.append(Step(s, e, clear * (1 - 0.75 * cloud[d]) * passing))
            base = self._monthly(s, cl["means"]) + cl["swing"] * math.cos(2 * math.pi * (hour - 15) / 24)
            t_real.append(Step(s, e, base + temp_off[d]))
            t_fc.append(Step(s, e, base + temp_off[d] + temp_err[d]))
            evening = math.exp(-((hour - 19) ** 2) / 4)
            morning = math.exp(-((hour - 8) ** 2) / 3)
            spot.append(Step(s, e, 0.085 + wind[d] + 0.07 * evening + 0.03 * morning - 0.2 * sun * (1 - 0.7 * cloud[d])))
        self.solar_fc, self.solar_real = StepSeries(sol_fc), StepSeries(sol_real)
        self.temp_fc, self.temp_real, self.spot = StepSeries(t_fc), StepSeries(t_real), StepSeries(spot)

    @staticmethod
    def _monthly(t: datetime, means: list[float]) -> float:
        x = t.month - 1 + (t.day - 15) / 30
        i = math.floor(x)
        return means[i % 12] + (means[(i + 1) % 12] - means[i % 12]) * (x - i)


class WorldForecast(SolarForecast):
    def __init__(self, w: World):
        super().__init__(w.cfg, offline=True)
        self.w, self.solar, self.temps, self.source = w, w.solar_fc, w.temp_fc, "synthetic year"

    def refresh(self, now: datetime) -> None:
        pass

    def actual_solar_kw(self, t: datetime) -> float:
        return self.w.solar_real.at(t) or 0.0

    def actual_temperature(self, t: datetime) -> float:
        return self.w.temp_real.at(t)


class WorldPrices(PriceBook):
    def __init__(self, w: World):
        super().__init__(w.cfg, offline=True)
        if self.needs_spot:          # California has no exchange price, only its schedule
            self.spot, self.spot_source = w.spot, "synthetic year"

    def refresh(self, now: datetime) -> None:
        pass


class NoLink:
    def read_sensor(self, now):
        return None

    def apply(self, out):
        pass

    def close(self):
        pass


@dataclass
class Violation:
    rule: str
    t: datetime
    detail: str
    worst: float = 0.0
    ticks: int = 1


@dataclass
class Report:
    cfg: Config
    first: date
    days: int
    violations: dict = field(default_factory=dict)      # (rule, date) -> Violation
    energy: dict = field(default_factory=dict)
    money: float = 0.0
    ticks: int = 0
    water: dict = field(default_factory=lambda: {"grid_kwh": 0.0, "expensive_kwh": 0.0, "expensive_h": 0.0, "days": set()})
    savings: list = field(default_factory=list)         # DaySavings per day
    baseline_energy: dict = field(default_factory=dict)
    baseline_money: float = 0.0

    def add(self, rule: str, t: datetime, detail: str, worst: float = 0.0) -> None:
        key = (rule, t.date())
        v = self.violations.get(key)
        if v is None:
            self.violations[key] = Violation(rule, t, detail, worst)
        else:
            v.ticks += 1
            if worst > v.worst:
                v.worst, v.detail, v.t = worst, detail, t

    @property
    def ok(self) -> bool:
        return not self.violations

    def count(self, rule: str) -> int:
        return sum(1 for r, _ in self.violations if r == rule)

    def savings_text(self) -> list:
        if not self.savings:
            return []
        cur, b = self.cfg.home.currency, self.baseline_energy
        fair = sum(x.saved for x in self.savings)
        raw = sum(x.raw_saved for x in self.savings)
        months: dict = {}
        for x in self.savings:
            months[x.day.month] = months.get(x.day.month, 0.0) + x.saved
        return [f"  without SmartE: bought {b['bought']:.0f} kWh, sold {b['sold']:.0f} kWh, net {cur}{-self.baseline_money:.0f}",
                f"  saved: {cur}{fair:.0f} fair count ({cur}{raw:.0f} before the carry-over adjustment), "
                f"{sum(1 for x in self.savings if x.saved < 0)} days with a negative result",
                "  by month: " + " ".join(f"{m}:{cur}{v:.0f}" for m, v in months.items())]

    def text(self, max_per_rule: Optional[int] = None) -> str:
        c = self.cfg
        cur = c.home.currency
        e, w = self.energy, self.water
        out = [f"{c.home.name}: {self.days} days from {self.first}, {self.ticks} decisions",
               f"  sun {e['solar']:.0f} kWh · bought {e['bought']:.0f} · sold {e['sold']:.0f} · curtailed {e['curtailed']:.0f} · "
               f"driving {e['driving']:.0f} · backup heater {e['backup']:.0f} · net electricity {cur}{-self.money:.0f}",
               f"  uses: house {e['house']:.0f} kWh (heat pump {e['climate']:.0f}, water {e['water']:.0f}, machines {e['machines']:.0f}) · "
               f"car {e['ev_in']:.0f}",
               f"  hot water from the grid: {w['grid_kwh']:.0f} kWh, of which in expensive hours {w['expensive_kwh']:.0f} kWh "
               f"({w['expensive_h']:.0f} h on {len(w['days'])} days)"] + self.savings_text() + [""]
        for rule, text in RULES.items():
            n = self.count(rule)
            out.append(f"  {'OK  ' if n == 0 else 'FAIL'} {text}: {n} day(s)")
            rows = sorted((v for (r, _), v in self.violations.items() if r == rule), key=lambda v: v.t)
            for v in rows[:max_per_rule] if max_per_rule else rows:
                out.append(f"         {v.t:%a %Y-%m-%d %H:%M}  {v.detail}" + (f"  ({v.ticks} ticks)" if v.ticks > 1 else ""))
            if max_per_rule and len(rows) > max_per_rule:
                out.append(f"         … and {len(rows) - max_per_rule} more days")
        return "\n".join(out)


def check_tick(cfg: Config, rep: Report, d: Decision, runner: Runner, before: dict) -> None:
    """Check one decision against every promise."""
    st, t = runner.state, d.time
    c, w, ev = cfg.climate, cfg.water, cfg.ev
    if c and d.home and d.awake:
        lo, hi = c.heat_to - c.tolerance, c.cool_to + c.tolerance
        miss = max(lo - d.indoor_c, d.indoor_c - hi)
        if miss > COMFORT_MARGIN_K:
            rep.add("comfort", t, f"{d.indoor_c:.1f} °C inside, {d.t_out:.1f} °C outside (band {lo:.0f}–{hi:.0f} °C)", miss)
    if w and d.tank_c < w.min_c - TANK_MARGIN_K:
        rep.add("hot_water", t, f"tank {d.tank_c:.1f} °C (minimum {w.min_c:.0f} °C)", w.min_c - d.tank_c)
    if ev and before["car_home"] and not st.car_home:
        need = ev.needed_soc_at_departure
        if st.ev_soc(cfg) < need - 1e-6:
            rep.add("car_departure", t, f"left with {st.ev_soc(cfg):.1%}, needs {need:.0%}", need - st.ev_soc(cfg))
    for a in cfg.appliances:
        j = st.jobs.get(a.name)
        if not j:
            continue
        started = j.state == "running" and before["jobs"].get(a.name) != ("running", j.cycle)
        if started:
            limit = a.done_by.on(j.cycle, t.tzinfo)
            if j.end > limit:
                late = (j.end - limit).total_seconds() / 60
                rep.add("deadline", t, f"{a.name} done {j.end:%H:%M}, deadline {limit:%a %H:%M}", late)
            if a.start == "manual" and not (d.home and d.awake):
                rep.add("manual_start", t, f"{a.name} started with nobody there to start it")
        if j.state == "waiting" and t > a.done_by.on(j.cycle, t.tzinfo):
            rep.add("deadline", t, f"{a.name} still waiting after its deadline {a.done_by.on(j.cycle, t.tzinfo):%a %H:%M}", 1)
        if j.state == "running" and a.noisy and in_any(cfg.routine.quiet_hours, t):
            rep.add("quiet_hours", t, f"{a.name} running in quiet hours (done {j.end:%H:%M})")
    if d.grid_export_kw > EPS and not runner.prices.export_allowed(t):
        rep.add("negative_export", t, f"sold {d.grid_export_kw:.1f} kW at {d.sell:.3f}", d.grid_export_kw)
    gap = (d.solar_kw + d.grid_import_kw + d.ev_discharge_kw
           - d.house_kw - d.ev_charge_kw - d.grid_export_kw - d.curtailed_kw)
    if abs(gap) > BALANCE_TOL_KW:
        rep.add("energy_balance", t, f"power off by {gap:+.6f} kW", abs(gap))
    if ev:
        dt = before["dt_h"]
        expected = before["soc"] + (d.ev_charge_kw * ev.efficiency - d.ev_discharge_kw / ev.efficiency) * dt \
            - (st.energy["driving"] - before["driving"])
        if abs(expected - st.ev_soc_kwh) > 1e-6:
            rep.add("energy_balance", t, f"car off by {st.ev_soc_kwh - expected:+.6f} kWh", abs(expected - st.ev_soc_kwh))


def count_water(rep: Report, d: Decision, runner: Runner) -> None:
    """Hot water bought from the grid, and how much of it in expensive hours."""
    from_grid = min(d.water_kw, d.grid_import_kw) * STEP_S / 3600
    if from_grid <= 0:
        return
    rep.water["grid_kwh"] += from_grid
    if d.buy >= runner.plan.expensive_price:
        rep.water["expensive_kwh"] += from_grid
        rep.water["expensive_h"] += STEP_S / 3600
        rep.water["days"].add(d.time.date())


def run(cfg: Config, first: date, days: int, world: Optional[World] = None, on_tick=None) -> Report:
    world = world or World(cfg, first, days)
    tz = cfg.home.tz
    start = datetime(first.year, first.month, first.day, tzinfo=tz)
    clock = DemoClock(tz, start, manual=True)
    runner = Runner(cfg, clock, WorldForecast(world), WorldPrices(world), NoLink(), printer=lambda *a: None,
                    status_every_min=10 ** 6, sun_mode="script")
    rep = Report(cfg, first, days)
    for _ in range(days * 86400 // STEP_S):
        st = runner.state
        before = {"car_home": st.car_home, "soc": st.ev_soc_kwh, "driving": st.energy["driving"],
                  "jobs": {k: (v.state, v.cycle) for k, v in st.jobs.items()},
                  "dt_h": 0.0 if runner.last is None else STEP_S / 3600}
        d = runner.step()
        check_tick(cfg, rep, d, runner, before)
        count_water(rep, d, runner)
        if on_tick:
            on_tick(d, runner)
        rep.ticks += 1
        clock.advance(STEP_S)
    rep.energy, rep.money = runner.state.energy, runner.state.money
    rep.savings = runner.compare.all_days()
    rep.baseline_energy, rep.baseline_money = runner.compare.baseline.state.energy, runner.compare.baseline.state.money
    return rep


def run_weeks(cfg: Config, weeks: list[date] = WEEKS) -> list[Report]:
    """The short version: four representative weeks, including the cold snap and the heatwave."""
    world = World(cfg, date(2026, 1, 1), 365)
    return [run(cfg, w, 7, world) for w in weeks]


def validate_one(job: tuple) -> tuple[str, int]:
    path, days, max_per_rule, seed, export = job
    cfg = load_config(path, {"prices": {"export": export}} if export else None)
    rep = run(cfg, date(2026, 1, 1), days, World(cfg, date(2026, 1, 1), days, seed))
    return rep.text(max_per_rule), len(rep.violations)
