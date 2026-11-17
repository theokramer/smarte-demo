"""The planner looks 36 h ahead in 15-minute slots and sets the strategy the controller follows.

  * when each machine should run (cheapest time that respects deadlines, quiet hours and
    "someone has to be home to press start")
  * which hours are expensive / cheap (the heat pump coasts through expensive hours)
  * the car: how full it should get, what a stored kWh is worth later, when it powers the house,
    and when it must charge from the grid to be ready for the next trip
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from .config import Config
from .clock import elapsed
from .house import (TANK_PLAN_MARGIN_K, HouseState, Job, People, can_start, car_home, comfort_band, fixed_loads, hvac_need_kw,
                    is_awake, is_home, next_back, next_departure, next_draw, ready_temp, season)
from .prices import PriceBook
from .weather import SolarForecast

SLOT = timedelta(minutes=15)
SLOT_H = 0.25
SUN_MARGIN_KW = 0.3     # spare sun below this doesn't reach the tank


@dataclass
class Slot:
    start: datetime
    solar_kw: float
    fixed_kw: float
    climate_kw: float
    buy: float
    sell: float
    home: bool
    awake: bool
    car_home: bool
    t_out: float
    machines_kw: float = 0.0

    @property
    def base_kw(self) -> float:
        return self.fixed_kw + self.climate_kw + self.machines_kw

    @property
    def net_kw(self) -> float:          # + surplus, - deficit
        return self.solar_kw - self.base_kw


@dataclass
class JobPlan:
    start: datetime
    latest_start: datetime
    sunny: bool                         # planned for sunshine (True) or for a cheap/forced time (False)
    cost: float
    usual_start: Optional[datetime] = None   # when a home without SmartE would start it (as soon as it's loaded)
    usual_cost: Optional[float] = None

    @property
    def saves(self) -> float:
        """Money saved vs. running it at its usual time (0 if unknown)."""
        return 0.0 if self.usual_cost is None else max(0.0, self.usual_cost - self.cost)


@dataclass
class Plan:
    made_at: datetime
    slots: list[Slot]
    jobs: dict[str, JobPlan] = field(default_factory=dict)
    expensive_price: float = math.inf
    cheap_price: float = -math.inf
    ev_target_soc: float = 0.0
    keep_value: float = 0.0
    discharge_threshold: float = math.inf
    grid_charge_threshold: float = -math.inf
    water_slots: set = field(default_factory=set)    # slots where the tank heats from the grid
    notes: list[str] = field(default_factory=list)


def floor_slot(t: datetime) -> datetime:
    return t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)


def _hm(t: datetime, now: datetime) -> str:
    day = (t.date() - now.date()).days
    return f"{t:%H:%M}" + ("" if day == 0 else " tomorrow" if day == 1 else f" {t:%a}")


class Planner:
    def __init__(self, cfg: Config, forecast: SolarForecast, prices: PriceBook, horizon_h: int = 36):
        self.cfg, self.forecast, self.prices, self.horizon_h = cfg, forecast, prices, horizon_h

    # ----- forecast of the next 36 h -----
    def build_slots(self, now: datetime, override_home: Optional[bool] = None) -> list[Slot]:
        cfg, start, slots = self.cfg, floor_slot(now), []
        for i in range(self.horizon_h * 4):
            s = start + i * SLOT
            mid = s + SLOT / 2
            home = is_home(cfg, mid) if (override_home is None or i > 8) else override_home
            p = People(home, is_awake(cfg, mid), None if home else next_back(cfg, mid))
            fixed, _, _ = fixed_loads(cfg, mid, p)
            t_out = self.forecast.temperature(mid)
            climate = 0.0
            if cfg.climate:
                mode, band = season(cfg, t_out), comfort_band(cfg, mid, p)
                if mode == "heat":
                    climate = hvac_need_kw(cfg, band.lo + 0.5, t_out, "heat")
                elif mode == "cool":
                    climate = hvac_need_kw(cfg, band.hi - 0.5, t_out, "cool")
            if cfg.water:
                fixed += cfg.water.loss_kw
            slots.append(Slot(s, self.forecast.solar_kw(mid), fixed, climate, self.prices.buy(mid),
                              self.prices.sell(mid), home, p.awake, car_home(cfg, mid) if i > 8 or override_home is None
                              else home, t_out))
        return slots

    def plan(self, now: datetime, state: HouseState, override_home: Optional[bool] = None) -> Plan:
        slots = self.build_slots(now, override_home)
        plan = Plan(made_at=now, slots=slots)
        day = sorted(s.buy for s in slots[:96])
        if day:
            plan.expensive_price = day[int(len(day) * 0.7)]
            plan.cheap_price = day[int(len(day) * 0.3)]
        self._plan_jobs(now, state, plan)
        if self.cfg.ev:
            self._plan_ev(now, state, plan)
        self._plan_water(now, state, plan)
        self._climate_notes(now, plan)
        return plan

    # ----- machines -----
    def _plan_jobs(self, now: datetime, state: HouseState, plan: Plan) -> None:
        cfg, cur = self.cfg, self.cfg.home.currency
        planned_end: dict[str, datetime] = {}
        for a in cfg.appliances:                         # config order: a machine comes after its dependency
            j: Optional[Job] = state.jobs.get(a.name)
            if j and j.state == "running":
                self._add_load(plan, j.start, j.end, a.kw)
                planned_end[a.name] = j.end
                continue
            if not (j and j.state == "waiting"):
                # predict the next job so the whole day fits together
                if a.after:
                    if a.after not in planned_end:
                        continue
                    ready = planned_end[a.after]
                    dep_cycle = state.jobs[a.after].cycle if a.after in state.jobs else now.date()
                    if j and j.cycle == dep_cycle:
                        continue                         # already done for this cycle
                    done_by = max(a.done_by.on(dep_cycle, now.tzinfo), ready + timedelta(minutes=a.minutes))
                else:
                    ready = a.ready.on(now.date(), now.tzinfo)
                    if not a.runs_on(now) or ready < now or (j and j.cycle == now.date()):
                        continue                         # today's load is done; tomorrow is beyond our story
                    done_by = a.done_by.on(now.date(), now.tzinfo)
                j = Job(a.name, now.date(), ready, done_by)
            jp = self._best_start(now, a, j, plan)
            if jp is None:
                continue
            jp.usual_start, jp.usual_cost = self._usual(now, a, j, plan)
            plan.jobs[a.name] = jp
            end = jp.start + timedelta(minutes=a.minutes)
            planned_end[a.name] = end
            self._add_load(plan, jp.start, end, a.kw)
            why = "sunny" if jp.sunny else "cheapest power" if jp.start < jp.latest_start else "last possible start"
            extra = " — needs someone home to start it" if a.start == "manual" else ""
            saves = f", saves ≈{cur}{jp.saves:.2f} vs {_hm(jp.usual_start, now)}" if jp.saves >= 0.01 else ""
            plan.notes.append(f"{a.name}: {_hm(jp.start, now)} ({why}, ≈{cur}{jp.cost:.2f}{saves}){extra}")

    def _best_start(self, now: datetime, a, j: Job, plan: Plan) -> Optional[JobPlan]:
        slots, n_run = plan.slots, math.ceil(a.minutes / 15)
        latest = j.latest_start(a)
        earliest = max(now, j.ready_at)
        best = None
        for i, s in enumerate(slots):
            start = max(s.start, earliest)
            if s.start + SLOT <= earliest or start > latest or i + n_run > len(slots):
                continue
            p = People(s.home, s.awake, None)
            ok, _ = can_start(self.cfg, a, start, p)
            if not ok:
                continue
            cost, sun = self._run_cost(a, slots[i:i + n_run])
            if best is None or cost < best.cost - 1e-6:
                best = JobPlan(start, latest, sun / n_run >= 0.5 * a.kw, cost)
        if best is None:          # nothing allowed before the deadline -> first allowed time after it
            for s in slots:
                if s.start >= earliest and can_start(self.cfg, a, s.start, People(s.home, s.awake, None))[0]:
                    return JobPlan(max(s.start, earliest), max(s.start, earliest), False, 0.0)
        return best

    @staticmethod
    def _run_cost(a, run: list[Slot]) -> tuple[float, float]:
        """(money, sun kW summed over slots) for running `a` in these slots: sun used is worth its selling price."""
        cost, sun = 0.0, 0.0
        for r in run:
            from_sun = min(a.kw, max(0.0, r.net_kw))
            sun += from_sun
            cost += ((a.kw - from_sun) * r.buy + from_sun * r.sell) * SLOT_H
        return cost, sun

    def _usual(self, now: datetime, a, j: Job, plan: Plan) -> tuple[Optional[datetime], Optional[float]]:
        """Start and cost as soon as it's loaded and allowed — what the house without SmartE does."""
        slots, n_run, earliest = plan.slots, math.ceil(a.minutes / 15), max(now, j.ready_at)
        for i, s in enumerate(slots):
            if s.start + SLOT <= earliest or i + n_run > len(slots):
                continue
            start = max(s.start, earliest)
            if can_start(self.cfg, a, start, People(s.home, s.awake, None))[0]:
                return start, self._run_cost(a, slots[i:i + n_run])[0]
        return None, None

    @staticmethod
    def _add_load(plan: Plan, start: datetime, end: datetime, kw: float) -> None:
        for s in plan.slots:
            overlap = (min(end, s.start + SLOT) - max(start, s.start)).total_seconds()
            if overlap > 0:
                s.machines_kw += kw * overlap / SLOT.total_seconds()

    # ----- hot water -----
    def _plan_water(self, now: datetime, state: HouseState, plan: Plan) -> None:
        """Be ready for the next shower: count on the spare sun first, buy the rest in the cheapest hours."""
        w = self.cfg.water
        if not w or not w.draws:
            return
        shower, kwh = next_draw(self.cfg, now)
        hours = elapsed(now, shower).total_seconds() / 3600
        at_shower = state.tank_c - w.loss_kw * hours / w.tank_kwh_per_k
        need = (ready_temp(self.cfg, kwh) + TANK_PLAN_MARGIN_K - at_shower) * w.tank_kwh_per_k
        slots = [s for s in plan.slots if s.start < shower]
        need -= sum(min(w.kw, max(0.0, s.net_kw - SUN_MARGIN_KW)) * SLOT_H for s in slots)
        if need <= 0:
            return
        # never plan an expensive hour: if the tank really needs one, the controller's last call takes care of it
        options = (s for s in slots if s.net_kw <= SUN_MARGIN_KW and s.buy < plan.expensive_price)
        for s in sorted(options, key=lambda s: (s.buy, s.start)):
            if need <= 0:
                break
            plan.water_slots.add(s.start)
            need -= w.kw * SLOT_H
        if plan.water_slots:
            first = min(plan.water_slots)
            plan.notes.append(f"Hot water: ready for the {shower:%H:%M} shower, heating from {_hm(first, now)} in the cheapest hours.")

    # ----- heat pump notes -----
    def _climate_notes(self, now: datetime, plan: Plan) -> None:
        c = self.cfg.climate
        if not c:
            return
        t_out = plan.slots[0].t_out
        mode = season(self.cfg, t_out)
        sunny = [s for s in plan.slots[:48] if s.net_kw > 0.5]
        if mode == "heat":
            plan.notes.append(f"Heating ({t_out:.0f} °C outside): "
                              + (f"store spare sun as warmth up to {c.store_heat_up_to:.0f} °C, then coast through expensive hours."
                                 if sunny else "little sun today — heat in the cheaper hours, coast through the expensive ones."))
        elif mode == "cool":
            plan.notes.append(f"Cooling ({t_out:.0f} °C outside): pre-cool to {c.store_cold_down_to:.0f} °C while the sun "
                              f"pays for it, so the AC can rest in the expensive evening.")

    # ----- car -----
    def _plan_ev(self, now: datetime, state: HouseState, plan: Plan) -> None:
        ev, cur = self.cfg.ev, self.cfg.home.currency
        cap, soc, eff = ev.capacity_kwh, state.ev_soc_kwh, ev.efficiency
        slots = [s for s in plan.slots if s.car_home]
        departure = next_departure(self.cfg, now)
        if departure:
            # the car is away until it comes back: energy at departure must be enough
            pre = [s for s in slots if s.start < departure]
            need_kwh = max(0.0, ev.needed_soc_at_departure * cap - soc)
            sun_to_car = sum(min(max(s.net_kw, 0.0), ev.max_charge_kw) * SLOT_H * eff for s in pre)
            shortfall = need_kwh - sun_to_car
            if shortfall > 0.05 and pre:
                got, thr = 0.0, -math.inf
                for s in sorted(pre, key=lambda s: s.buy):
                    if got >= shortfall:
                        break
                    got += ev.max_charge_kw * SLOT_H * eff
                    thr = s.buy
                plan.grid_charge_threshold = thr
                plan.notes.append(f"Car: needs {ev.needed_soc_at_departure:.0%} when it leaves {_hm(departure, now)} — "
                                  f"charging from the grid in the cheapest hours (≤ {cur}{thr:.3f}).")
        keep_value = max(0.0, plan.grid_charge_threshold) if plan.grid_charge_threshold > -math.inf else 0.0
        target = ev.needed_soc_at_departure * cap

        if ev.bidirectional and slots:
            floor_kwh = max(ev.reserve_soc, ev.needed_soc_at_departure) * cap
            future_surplus = sum(max(s.net_kw, 0.0) for s in slots) * SLOT_H * eff
            available = max(0.0, soc - floor_kwh) + min(cap - soc, future_surplus)
            # stored energy can only help the house until the car leaves again
            usable = [s for s in slots if departure is None or s.start < departure]
            deficits = sorted(((s.buy, -s.net_kw * SLOT_H) for s in usable if s.net_kw < 0), key=lambda x: -x[0])
            avg_sell = sum(s.sell for s in plan.slots) / len(plan.slots)
            in_car_now = max(0.0, soc - floor_kwh)
            covered, marginal, from_stock, worth = 0.0, None, 0.0, 0.0
            for price, kwh in deficits:
                if price * eff - ev.wear_cost_per_kwh <= avg_sell:
                    break
                worth += kwh / eff
                if marginal is None and from_stock + kwh / eff > in_car_now:
                    marginal = price
                from_stock += kwh / eff
                if covered + kwh / eff <= available:
                    covered += kwh / eff
                    plan.discharge_threshold = price
            target = max(target, floor_kwh + worth)
            if marginal is not None:
                keep_value = max(keep_value, marginal * eff - ev.wear_cost_per_kwh)
            if plan.discharge_threshold < math.inf:
                plan.notes.append(f"Car powers the house when power costs ≥ {cur}{plan.discharge_threshold:.3f} "
                                  f"(≈{covered:.1f} kWh while it's home).")
        if not state.car_home:
            nb = next_back(self.cfg, now)
            plan.notes.append(f"Car is away" + (f", back {_hm(nb, now)}" if nb else "") + " — can't store sun until then.")
        plan.ev_target_soc = min(1.0, target / cap)
        plan.keep_value = keep_value
        plan.notes.append(f"Car target {plan.ev_target_soc:.0%}; a stored kWh is worth {cur}{keep_value:.3f} later.")
