"""The same house without SmartE, run side by side with the same sun, prices and people.

It behaves like a normal home: machines start as soon as they are loaded, the heat pump is a plain thermostat at the
comfort temperature, the water heater a plain thermostat at 52 °C, the car charges at full power as soon as it is
plugged in, and every spare kWh is sold.

"Saved" is a fair count. Money alone would flatter SmartE, which pays today for a fuller car and pushes jobs into
tomorrow. So both houses are also valued for what they carry into tomorrow: stored energy (car, hot water, warmth) is
worth the price it replaces, and a job not done yet is a cost still to come.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from .clock import elapsed, later
from .config import Config
from .controller import Decision
from .house import (HouseState, backup_needed, can_start, car_events, cop, fixed_loads, hvac_step, people, season,
                    update_jobs, water_draws)
from .planner import SUN_MARGIN_KW, Plan

THERMOSTAT_BAND_K = 0.3     # plain thermostat: on below target - band ...
TANK_BAND_K = 3.0           # ... the tank switches on this far below 52 °C and heats back up to it


class BaselineHouse:
    def __init__(self, cfg: Config, t: datetime):
        self.cfg = cfg
        self.state = HouseState.initial(cfg, t)

    def tick(self, d: Decision, dt_h: float, plan: Plan, override_home: Optional[bool] = None) -> None:
        cfg, st, now = self.cfg, self.state, d.time
        p = people(cfg, now, override_home)
        car_events(cfg, st, now)
        update_jobs(cfg, st, now)
        water_draws(cfg, st, now, p)
        dt = max(dt_h, 1e-9)

        fixed_kw, _, _ = fixed_loads(cfg, now, p)
        machines_kw = 0.0
        for a in cfg.appliances:                       # machines start when they are loaded
            j = st.jobs.get(a.name)
            if j and j.state == "waiting" and can_start(cfg, a, now, p)[0]:
                j.state, j.start, j.end = "running", now, later(now, timedelta(minutes=a.minutes))
            if j and j.state == "running":
                machines_kw += a.kw

        climate_kw, backup_kw, mode = self._thermostat(d.t_out)
        water_kw = self._water()
        charge = self._car(plan, fixed_kw, dt)

        net = d.solar_kw - fixed_kw - machines_kw - climate_kw - water_kw - charge
        imp, exp = max(0.0, -net), max(0.0, net)       # every spare kWh is sold
        if cfg.climate:
            st.indoor_c = hvac_step(cfg, st.indoor_c, d.t_out, climate_kw - backup_kw, mode, d.solar_kw, dt_h, backup_kw)
        if cfg.water:
            st.tank_c = max(15.0, st.tank_c + (water_kw - cfg.water.loss_kw) * dt_h / cfg.water.tank_kwh_per_k)
        if cfg.ev:
            st.ev_soc_kwh = min(cfg.ev.capacity_kwh, st.ev_soc_kwh + charge * cfg.ev.efficiency * dt_h)
        st.money += (exp * d.sell - imp * d.buy) * dt_h
        e = st.energy
        for k, v in (("solar", d.solar_kw), ("bought", imp), ("sold", exp), ("ev_in", charge),
                     ("house", fixed_kw + machines_kw + climate_kw + water_kw), ("climate", climate_kw),
                     ("water", water_kw), ("machines", machines_kw), ("backup", backup_kw)):
            e[k] += v * dt_h

    def _thermostat(self, t_out: float) -> tuple[float, float, str]:
        cfg, c = self.cfg, self.cfg.climate
        if not c:
            return 0.0, 0.0, "heat"
        T, s = self.state.indoor_c, season(cfg, t_out)
        heat_at = c.heat_to if s == "heat" else c.heat_to - c.tolerance
        cool_at = c.cool_to if s == "cool" else c.cool_to + c.tolerance
        if T < heat_at - THERMOSTAT_BAND_K:
            want = c.heat_loss_kw_per_k * (heat_at - t_out) + (heat_at - T) * c.heat_capacity_kwh_per_k / 2.0
            kw = max(0.5, min(c.max_kw, want / cop(cfg, "heat", t_out)))
            backup = backup_needed(cfg, T, t_out, heat_at)
            return kw + backup, backup, "heat"
        if T > cool_at + THERMOSTAT_BAND_K:
            want = c.heat_loss_kw_per_k * abs(cool_at - t_out) + (T - cool_at) * c.heat_capacity_kwh_per_k / 2.0
            return max(0.5, min(c.max_kw, want / cop(cfg, "cool", t_out))), 0.0, "cool"
        return 0.0, 0.0, "heat"

    def _water(self) -> float:
        w, st = self.cfg.water, self.state
        if not w:
            return 0.0
        if st.tank_c < w.normal_c - TANK_BAND_K:
            st.water_storing = True
        elif st.tank_c >= w.normal_c:
            st.water_storing = False
        return w.kw if st.water_storing else 0.0

    def _car(self, plan: Plan, fixed_kw: float, dt: float) -> float:
        """Full power as soon as it is plugged in, up to the level SmartE is aiming for."""
        ev, st = self.cfg.ev, self.state
        if not ev or not st.car_home:
            return 0.0
        target = max(ev.needed_soc_at_departure, plan.ev_target_soc) * ev.capacity_kwh
        room = target - st.ev_soc_kwh
        return max(0.0, min(ev.max_charge_kw, room / ev.efficiency / dt))


def replacement_price(plan: Plan) -> float:
    """What a stored kWh saves over the next day: spare sun is only worth its selling price, otherwise it replaces
    power from the grid."""
    slots = plan.slots[:96]
    if not slots:
        return 0.0
    return sum(s.sell if s.net_kw > SUN_MARGIN_KW else s.buy for s in slots) / len(slots)


def carried_kwh(cfg: Config, st: HouseState, now: datetime, t_out: float) -> float:
    """Grid kWh this house has in hand for tomorrow (stored energy minus jobs still to run)."""
    kwh = 0.0
    if cfg.ev:
        kwh += st.ev_soc_kwh / cfg.ev.efficiency
    if cfg.water:
        kwh += st.tank_c * cfg.water.tank_kwh_per_k
    if cfg.climate:
        s = season(cfg, t_out)
        if s != "mild":                                # a warmer house is an asset in winter, a burden in summer
            sign = 1 if s == "heat" else -1
            kwh += sign * st.indoor_c * cfg.climate.heat_capacity_kwh_per_k / cop(cfg, s, t_out)
    for a in cfg.appliances:
        j = st.jobs.get(a.name)
        if j and j.state == "waiting":
            kwh -= a.kw * a.minutes / 60
        elif j and j.state == "running":
            kwh -= a.kw * max(0.0, elapsed(now, j.end).total_seconds() / 3600)
    return kwh


@dataclass
class DaySavings:
    day: date
    smarte_cost: float          # money out minus money in today
    baseline_cost: float
    carried: float              # value carried into tomorrow by SmartE, compared to the baseline
    saved: float                # the fair number

    @property
    def raw_saved(self) -> float:
        return self.baseline_cost - self.smarte_cost


@dataclass
class Comparison:
    """Keeps the baseline house running next to the real one and counts what SmartE saves."""
    cfg: Config
    baseline: BaselineHouse
    days: list = field(default_factory=list)
    today: Optional[DaySavings] = None
    _money0: tuple = (0.0, 0.0)
    _lead0: float = 0.0         # what SmartE was carrying more than the baseline when the day began
    _last: tuple = (0.0, 0.0, 0.0)   # money of both houses and the lead after the previous tick

    @classmethod
    def start(cls, cfg: Config, t: datetime) -> "Comparison":
        return cls(cfg, BaselineHouse(cfg, t))

    def update(self, d: Decision, dt_h: float, st: HouseState, plan: Plan, override_home: Optional[bool] = None) -> DaySavings:
        self.baseline.tick(d, dt_h, plan, override_home)
        b = self.baseline.state
        lead = (carried_kwh(self.cfg, st, d.time, d.t_out)
                - carried_kwh(self.cfg, b, d.time, d.t_out)) * replacement_price(plan)
        if self.today is None or self.today.day != d.time.date():
            if self.today is not None:
                self.days.append(self.today)
            self._money0, self._lead0 = self._last[:2], self._last[2]
        self._last = (st.money, b.money, lead)
        smarte = self._money0[0] - st.money
        base = self._money0[1] - b.money
        self.today = DaySavings(d.time.date(), smarte, base, lead - self._lead0, base - smarte + lead - self._lead0)
        return self.today

    def all_days(self) -> list:
        return self.days + ([self.today] if self.today else [])
