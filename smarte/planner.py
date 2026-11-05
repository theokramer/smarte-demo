"""The planner looks ahead (36 h, 15-minute slots) and decides the strategy for the controller.

Outputs, all explainable in one sentence each:
  * washer_start          – the cheapest time to run the washer today
  * ev_target_soc         – how full the car should get from solar
  * keep_value            – what one kWh stored in the car is worth later (compare with the sell price now)
  * discharge_threshold   – the car powers the house only when the buy price is at least this
  * grid_charge_threshold – charge from the grid only when the buy price is at most this
                            (only if solar won't fill the car before departure)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .config import Config, next_occurrence
from .house import HouseState, base_load, ev_plugged, washer_times
from .prices import PriceBook
from .weather import SolarForecast

SLOT = timedelta(minutes=15)
SLOT_H = 0.25


@dataclass
class Slot:
    start: datetime
    solar_kw: float
    base_kw: float
    buy: float
    sell: float
    washer_kw: float = 0.0

    @property
    def net_kw(self) -> float:          # + surplus, - deficit
        return self.solar_kw - self.base_kw - self.washer_kw


@dataclass
class Plan:
    made_at: datetime
    slots: list[Slot]
    washer_start: datetime | None = None
    washer_latest_start: datetime | None = None
    ev_target_soc: float = 0.0
    keep_value: float = 0.0
    discharge_threshold: float = math.inf
    grid_charge_threshold: float = -math.inf
    notes: list[str] = field(default_factory=list)


def floor_slot(t: datetime) -> datetime:
    return t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)


class Planner:
    def __init__(self, cfg: Config, forecast: SolarForecast, prices: PriceBook, horizon_h: int = 36):
        self.cfg, self.forecast, self.prices, self.horizon_h = cfg, forecast, prices, horizon_h

    def build_slots(self, now: datetime) -> list[Slot]:
        start = floor_slot(now)
        slots = []
        for i in range(self.horizon_h * 4):
            s = start + i * SLOT
            mid = s + SLOT / 2
            slots.append(Slot(s, self.forecast.solar_kw(mid), base_load(self.cfg, mid)[0],
                              self.prices.buy(mid), self.prices.sell(mid)))
        return slots

    def plan(self, now: datetime, state: HouseState) -> Plan:
        cur = self.cfg.home.currency
        slots = self.build_slots(now)
        plan = Plan(made_at=now, slots=slots)
        self._plan_washer(now, state, plan)
        if self.cfg.ev:
            self._plan_ev(now, state, plan)
        # weather note: compare tomorrow's sunshine with today's
        today = sum(s.solar_kw for s in slots if s.start.date() == now.date()) * SLOT_H
        tomorrow = sum(s.solar_kw for s in slots if s.start.date() == (now + timedelta(days=1)).date()) * SLOT_H
        if tomorrow and today and tomorrow < 0.6 * today:
            plan.notes.append(f"Tomorrow is cloudier ({tomorrow:.0f} vs {today:.0f} kWh): keeping more energy in the car.")
        _ = cur
        return plan

    # ---------- washer ----------

    def _plan_washer(self, now: datetime, state: HouseState, plan: Plan) -> None:
        w = self.cfg.washer
        if not w:
            return
        slots = plan.slots
        n_run = math.ceil(w.duration_min / 15)
        if state.washer_state == "running":
            for s in slots:
                if state.washer_start <= s.start < state.washer_end:
                    s.washer_kw = w.kw
            return
        if state.washer_state != "waiting":
            return
        ready, latest = washer_times(self.cfg, state.washer_day, now.tzinfo)
        plan.washer_latest_start = latest
        if now >= latest:
            plan.washer_start = now
            plan.notes.append("Washer: must start now to finish in time.")
        else:
            best = None
            for i, s in enumerate(slots):
                if s.start < floor_slot(max(now, ready)) or s.start > latest or i + n_run > len(slots):
                    continue
                cost = 0.0
                for r in slots[i:i + n_run]:
                    surplus = max(0.0, r.net_kw)
                    from_sun = min(w.kw, surplus)
                    cost += ((w.kw - from_sun) * r.buy + from_sun * r.sell) * SLOT_H
                if best is None or cost < best[0] - 1e-9:
                    best = (cost, s.start)
            if best:
                plan.washer_start = max(best[1], now)
                plan.notes.append(f"Washer: best start {plan.washer_start:%H:%M} "
                                  f"(costs about {self.cfg.home.currency}{best[0]:.2f}).")
        if plan.washer_start:
            end = plan.washer_start + timedelta(minutes=w.duration_min)
            for s in slots:
                if plan.washer_start - SLOT < s.start < end:
                    s.washer_kw = w.kw

    # ---------- EV ----------

    def _plan_ev(self, now: datetime, state: HouseState, plan: Plan) -> None:
        ev, cur = self.cfg.ev, self.cfg.home.currency
        cap, soc, eff = ev.capacity_kwh, state.ev_soc_kwh, ev.efficiency
        slots = [s for s in plan.slots if ev_plugged(self.cfg, s.start)]
        departure = next_occurrence(now, ev.departure)
        need_kwh = max(0.0, ev.needed_soc_at_departure * cap - soc)

        # 1) driving: will the sun fill the car before it leaves?
        pre = [s for s in slots if s.start < departure]
        sun_to_car = sum(min(max(s.net_kw, 0.0), ev.max_charge_kw) * SLOT_H * eff for s in pre)
        shortfall = need_kwh - sun_to_car
        driving_value = 0.0
        if shortfall > 0.05:
            got, thr = 0.0, -math.inf
            for s in sorted(pre, key=lambda s: s.buy):
                if got >= shortfall:
                    break
                got += ev.max_charge_kw * SLOT_H * eff
                thr = s.buy
            plan.grid_charge_threshold = thr
            driving_value = thr
            plan.notes.append(f"Car: sun won't fill it by {departure:%H:%M} — charge from the grid when price ≤ "
                              f"{cur}{thr:.3f}/kWh.")

        target = ev.needed_soc_at_departure * cap
        keep_value = driving_value

        # 2) home battery: which expensive hours can the car cover?
        if ev.bidirectional:
            floor_kwh = max(ev.reserve_soc, ev.needed_soc_at_departure) * cap
            future_surplus = sum(max(s.net_kw, 0.0) for s in slots) * SLOT_H * eff
            available = max(0.0, soc - floor_kwh) + min(cap - soc, future_surplus)
            deficits = sorted(((s.buy, -s.net_kw * SLOT_H) for s in slots if s.net_kw < 0),
                              key=lambda x: -x[0])
            avg_sell = sum(s.sell for s in slots) / len(slots) if slots else 0.0
            in_car_now = max(0.0, soc - floor_kwh)
            covered, marginal, from_stock = 0.0, None, 0.0
            for price, kwh in deficits:
                if price * eff - ev.wear_cost_per_kwh <= avg_sell:
                    break                                      # not worth cycling the battery
                # value of ONE more kWh stored now = first expensive slot the energy already in the car can't cover
                if marginal is None and from_stock + kwh / eff > in_car_now:
                    marginal = price
                from_stock += kwh / eff
                if covered + kwh / eff <= available:
                    covered += kwh / eff
                    plan.discharge_threshold = price
            worth = sum(kwh / eff for price, kwh in deficits if price * eff - ev.wear_cost_per_kwh > avg_sell)
            target = max(target, floor_kwh + worth)
            if marginal is not None:
                keep_value = max(keep_value, marginal * eff - ev.wear_cost_per_kwh)
            if plan.discharge_threshold < math.inf:
                plan.notes.append(f"Car powers the house when electricity costs ≥ {cur}{plan.discharge_threshold:.3f}/kWh "
                                  f"(about {covered:.1f} kWh in the next {self.horizon_h} h).")

        plan.ev_target_soc = min(1.0, target / cap)
        plan.keep_value = keep_value
        plan.notes.append(f"Car target {plan.ev_target_soc:.0%}; a stored kWh is worth {cur}{keep_value:.3f} later.")
