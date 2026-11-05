"""The controller runs every tick. It follows the plan but reacts to what really happens
(photo sensor = sun, who is home, temperatures). Order of decisions:

  1. things that can't wait: fridge, lights (home + dark), cooking at mealtimes
  2. machines (washer, dryer, dishwasher) at their planned time — if allowed (quiet hours, someone home)
  3. comfort: heat pump / AC keeps the house in its band; spare sun is stored as warmth/coolness
  4. water heater: never below minimum, ready for showers, spare sun stored as hot water
  5. what's left: car (if home and keeping beats selling) -> sell (or throttle if the price is negative)
     shortfall: car powers the house in expensive hours -> otherwise buy
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from .config import Config
from .house import (HouseState, backup_needed, can_start, car_events, comfort_band, fixed_loads, hvac_step,
                    next_departure, people, season, update_jobs, water_draws, cop)
from .planner import Plan
from .prices import PriceBook

EPS = 0.05  # kW
TANK_RESTART_K = 1.0  # a full tank takes spare sun again only after cooling this much (no flicker at the top)
TANK_MARGIN_K = 0.5   # left above the minimum after a shower
LAST_CALL_H = 0.5     # the car starts its must-charge this long before it would be too late


@dataclass
class Outputs:
    """What the Arduino should show."""
    leds: dict[int, bool] = field(default_factory=dict)   # rooms, heat pump, water heater, machines, "home"
    motor: int = 0
    ev_level: int = 0
    ev_mode: str = "I"          # C charging, D powering the house, I idle
    grid: str = "O"             # B buying, S selling, O nothing


@dataclass
class Decision:
    time: datetime
    solar_kw: float
    fixed_kw: float
    machines_kw: float
    climate_kw: float
    water_kw: float
    ev_charge_kw: float
    ev_discharge_kw: float
    grid_import_kw: float
    grid_export_kw: float
    curtailed_kw: float
    buy: float
    sell: float
    ev_soc: float
    t_out: float
    indoor_c: float
    tank_c: float
    home: bool
    awake: bool
    car_home: bool
    devices: dict[str, str]
    events: list[str]
    reason: str
    outputs: Outputs

    @property
    def house_kw(self) -> float:        # everything the house uses (without the car)
        return self.fixed_kw + self.machines_kw + self.climate_kw + self.water_kw


class Controller:
    def __init__(self, cfg: Config, prices: PriceBook):
        self.cfg, self.prices = cfg, prices

    def tick(self, now: datetime, solar_kw: float, t_out: float, dt_h: float, state: HouseState, plan: Plan,
             override_home: Optional[bool] = None) -> Decision:
        cfg, ev, cur = self.cfg, self.cfg.ev, self.cfg.home.currency
        buy, sell = self.prices.buy(now), self.prices.sell(now)
        p = people(cfg, now, override_home)
        events = car_events(cfg, state, now) + update_jobs(cfg, state, now) + water_draws(cfg, state, now, p)
        devices: dict[str, str] = {}
        why: list[str] = []
        dt = max(dt_h, 1e-9)

        # 1) can't wait
        fixed_kw, leds, cooking = fixed_loads(cfg, now, p)
        devices["Home"] = ("someone is home" if p.home else "nobody home" + (f" (back {p.back_at:%H:%M})" if p.back_at else "")) \
            + ("" if p.awake or not p.home else ", sleeping") + (", cooking" if cooking else "")
        rest = solar_kw - fixed_kw

        # 2) machines
        machines_kw, motor = 0.0, 0
        for a in cfg.appliances:
            j = state.jobs.get(a.name)
            if j and j.state == "waiting":
                jp = plan.jobs.get(a.name)
                ok, blocked = can_start(cfg, a, now, p)
                latest = j.latest_start(a)
                must = now >= latest
                start = False
                if ok and jp and now >= jp.start:
                    if not jp.sunny or rest - machines_kw >= 0.5 * a.kw or must:
                        start = True
                    else:
                        devices[a.name] = f"waiting for the sun (latest start {latest:%H:%M})"
                elif ok and must:
                    start = True
                if start:
                    j.state, j.start, j.end = "running", now, now + timedelta(minutes=a.minutes)
                    events.append(f"{a.name} started" + (" on sunshine" if rest - machines_kw >= 0.5 * a.kw else ""))
                elif a.name not in devices:
                    devices[a.name] = (f"waiting — {blocked}" if not ok else
                                       (f"planned {jp.start:%H:%M}" if jp.start.date() == now.date()
                                        else f"planned {jp.start:%a %H:%M}") if jp else "waiting")
            if j and j.state == "running":
                machines_kw += a.kw
                motor = max(motor, a.motor_speed)
                if a.led:
                    leds[a.led] = True
                devices[a.name] = f"running, done {j.end:%H:%M}"
            elif j and j.state == "done":
                devices[a.name] = "done"
            elif not j:
                jp = plan.jobs.get(a.name)
                when = (f"{jp.start:%H:%M}" if jp and jp.start.date() == now.date() else f"{jp.start:%a %H:%M}") if jp else ""
                devices[a.name] = f"not loaded yet" + (f" (plan: {when})" if jp else "")
            if a.led and a.led not in leds:
                leds[a.led] = False
        rest -= machines_kw

        # 3) heat pump / AC
        climate_kw, hvac_mode, backup_kw = 0.0, "heat", 0.0
        if cfg.climate:
            c, T = cfg.climate, state.indoor_c
            band, s = comfort_band(cfg, now, p, T, t_out), season(cfg, t_out)
            arriving = p.back_at is not None and (p.back_at - now) <= timedelta(hours=8)
            hold = lambda target, mode: max(0.0, min(c.max_kw, (c.heat_loss_kw_per_k * abs(target - t_out)
                                                                + abs(target - T) * c.heat_capacity_kwh_per_k / 2.0)
                                                     / cop(cfg, mode, t_out)))
            # an expensive hour coming up soon? -> store a bit of warmth/coolness before it
            peak_soon = buy < plan.expensive_price and any(
                sl.buy >= plan.expensive_price for sl in plan.slots if now < sl.start <= now + timedelta(hours=2))
            if T < band.lo:
                hvac_mode = "heat"
                climate_kw = c.max_kw if band.label == "getting ready for you" else max(0.5, hold(band.lo + 0.3, "heat"))
                devices["Heat pump"] = (f"warming up the house for you ({T:.1f} °C)" if band.label == "getting ready for you"
                                         else f"heating — keeping at least {band.lo:.1f} °C ({band.label})")
                if band.label in ("comfort", "getting ready for you"):
                    backup_kw = backup_needed(cfg, T, t_out, band.lo + 0.3, band.hours_left)
                    if backup_kw > 0:
                        climate_kw = c.max_kw + backup_kw
                        devices["Heat pump"] += " — too cold for it alone, backup heater on"
            elif T > band.hi:
                hvac_mode = "cool"
                climate_kw = c.max_kw if band.label == "getting ready for you" else max(0.5, hold(band.hi - 0.3, "cool"))
                devices["Heat pump"] = (f"cooling the house down for you ({T:.1f} °C)" if band.label == "getting ready for you"
                                         else f"cooling — keeping at most {band.hi:.1f} °C ({band.label})")
            elif s == "heat":
                hvac_mode = "heat"
                if rest > 0.3 and T < c.store_heat_up_to and (p.home or arriving):
                    climate_kw = min(c.max_kw, rest)
                    devices["Heat pump"] = f"storing spare sun as warmth ({T:.1f} → {c.store_heat_up_to:.1f} °C)"
                elif buy >= plan.expensive_price:
                    devices["Heat pump"] = f"resting through an expensive hour ({T:.1f} °C is fine)"
                elif band.label in ("comfort", "getting ready for you") and peak_soon and T < c.heat_to + 1:
                    climate_kw = hold(c.heat_to + 1, "heat")
                    devices["Heat pump"] = f"warming up to {c.heat_to + 1:.0f} °C before the expensive hours"
                elif band.label in ("comfort", "getting ready for you") and T < c.heat_to:
                    climate_kw = hold(c.heat_to, "heat")
                    devices["Heat pump"] = f"keeping {c.heat_to:.0f} °C" + ("" if p.active else " for when you're up/back")
                else:
                    devices["Heat pump"] = f"off — {T:.1f} °C is fine ({band.label})"
            elif s == "cool":
                hvac_mode = "cool"
                if rest > 0.3 and T > c.store_cold_down_to and (p.home or arriving):
                    climate_kw = min(c.max_kw, rest)
                    devices["Heat pump"] = f"pre-cooling with spare sun ({T:.1f} → {c.store_cold_down_to:.1f} °C)"
                elif buy >= plan.expensive_price:
                    devices["Heat pump"] = f"resting through an expensive hour ({T:.1f} °C is fine)"
                elif band.label in ("comfort", "getting ready for you") and peak_soon and T > c.cool_to - 1:
                    climate_kw = hold(c.cool_to - 1, "cool")
                    devices["Heat pump"] = f"cooling down to {c.cool_to - 1:.0f} °C before the expensive hours"
                elif band.label in ("comfort", "getting ready for you") and T > c.cool_to:
                    climate_kw = hold(c.cool_to, "cool")
                    devices["Heat pump"] = f"keeping {c.cool_to:.0f} °C"
                else:
                    devices["Heat pump"] = f"off — {T:.1f} °C is fine ({band.label})"
            else:
                devices["Heat pump"] = f"off — mild weather, {T:.1f} °C inside"
            if c.led:
                leds[c.led] = climate_kw > EPS
        rest -= climate_kw

        # 4) water heater
        water_kw = 0.0
        if cfg.water:
            w, Tw = cfg.water, state.tank_c
            storing = False
            next_draw, draw_kwh = None, 0.0
            for at, kwh in w.draws:
                d = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
                d = d if d > now else d + timedelta(days=1)
                if next_draw is None or d < next_draw:
                    next_draw, draw_kwh = d, kwh
            # warm enough that the shower doesn't take the tank below its minimum
            ready_c = max(w.normal_c, w.min_c + TANK_MARGIN_K + draw_kwh / w.tank_kwh_per_k)
            heat_up_h = max(0.0, ready_c - Tw) * w.tank_kwh_per_k / w.kw
            last_call = next_draw is not None and (next_draw - now) <= timedelta(hours=heat_up_h + 0.25)
            if Tw < w.min_c:
                water_kw = w.kw
                devices["Water heater"] = f"heating — {Tw:.0f} °C is below the minimum {w.min_c:.0f} °C"
            elif rest > 0.3 and Tw < w.max_c and (state.water_storing or Tw <= w.max_c - TANK_RESTART_K):
                water_kw = min(w.kw, rest)
                storing = True
                devices["Water heater"] = f"storing spare sun as hot water ({Tw:.0f} → {w.max_c:.0f} °C)"
            elif next_draw and Tw < ready_c and (last_call or (next_draw - now <= timedelta(hours=3)
                                                               and buy < plan.expensive_price)):
                water_kw = w.kw
                devices["Water heater"] = f"heating for {next_draw:%H:%M} ({Tw:.0f} °C)"
            elif Tw < w.normal_c and buy <= plan.cheap_price:
                water_kw = w.kw
                devices["Water heater"] = f"heating in a cheap hour ({Tw:.0f} °C)"
            else:
                devices["Water heater"] = f"off — {Tw:.0f} °C in the tank"
            state.water_storing = storing
            if w.led:
                leds[w.led] = water_kw > EPS
        rest -= water_kw

        # 5) car and grid
        charge = discharge = imp = exp = curtail = 0.0
        plugged = bool(ev) and state.car_home
        soc = state.ev_soc_kwh
        room_kwh = (ev.capacity_kwh - soc) if ev else 0.0
        floor_kwh = max(ev.reserve_soc, ev.needed_soc_at_departure) * ev.capacity_kwh if ev else 0.0
        if rest >= 0:
            if plugged and room_kwh > 0.01 and rest > EPS:
                if (soc < plan.ev_target_soc * ev.capacity_kwh and plan.keep_value > sell) or sell <= 0:
                    charge = min(rest, ev.max_charge_kw, room_kwh / ev.efficiency / dt)
                    why.append(f"spare {rest:.1f} kW → car (worth {cur}{plan.keep_value:.3f} later vs {cur}{sell:.3f} now)"
                               if sell > 0 else f"spare {rest:.1f} kW → car (selling pays nothing now)")
            left = rest - charge
            if not self.prices.export_allowed(now):
                curtail = left
                if left > EPS:
                    why.append(f"price negative → panels throttled by {left:.1f} kW")
            else:
                exp = left
                if left > EPS:
                    why.append(f"selling {left:.1f} kW at {cur}{sell:.3f}")
        else:
            deficit = -rest
            if (ev and ev.bidirectional and plugged and buy >= plan.discharge_threshold and soc > floor_kwh):
                discharge = min(deficit, ev.max_discharge_kw, (soc - floor_kwh) * ev.efficiency / dt)
                why.append(f"car powers the house ({discharge:.1f} kW, grid costs {cur}{buy:.3f})")
            imp = deficit - discharge
            if imp > EPS:
                why.append(f"buying {imp:.1f} kW at {cur}{buy:.3f}")
        if plugged and discharge == 0 and room_kwh > 0.01:
            need = ev.needed_soc_at_departure * ev.capacity_kwh - soc - charge * ev.efficiency * dt_h
            leaves = next_departure(cfg, now)
            last_call = need > 0 and leaves is not None and (leaves - now) <= timedelta(
                hours=need / (ev.max_charge_kw * ev.efficiency) + LAST_CALL_H)
            if (need > 0 and buy <= plan.grid_charge_threshold) or buy <= 0 or last_call:
                extra = min(ev.max_charge_kw - charge, room_kwh / ev.efficiency / dt)
                if buy > 0:
                    extra = min(extra, need / ev.efficiency / dt)   # from the grid: only what the trip needs
                if extra > EPS or (last_call and extra > 0):
                    charge += extra
                    imp += extra
                    why.append(f"car needs {ev.needed_soc_at_departure:.0%} for the next trip → +{extra:.1f} kW from the grid "
                               f"at {cur}{buy:.3f}" if buy > 0 else f"negative price → car +{extra:.1f} kW from the grid")
        if ev:
            devices["Car"] = ("away" if not state.car_home else
                              f"charging {charge:.1f} kW" if charge > EPS else
                              f"powering the house {discharge:.1f} kW" if discharge > EPS else "plugged in, idle") \
                             + f" · {state.ev_soc(cfg):.0%}"

        # --- physics + bookkeeping
        if cfg.climate:
            state.indoor_c = hvac_step(cfg, state.indoor_c, t_out, climate_kw - backup_kw, hvac_mode, solar_kw, dt_h,
                                       backup_kw)
        if cfg.water:
            state.tank_c = max(15.0, state.tank_c + (water_kw - cfg.water.loss_kw) * dt_h / cfg.water.tank_kwh_per_k)
        if ev:
            state.ev_soc_kwh = min(ev.capacity_kwh, max(0.0, soc + (charge * ev.efficiency - discharge / ev.efficiency) * dt_h))
        state.money += (exp * sell - imp * buy) * dt_h
        e = state.energy
        house_kw = fixed_kw + machines_kw + climate_kw + water_kw
        for k, v in (("solar", solar_kw - curtail), ("bought", imp), ("sold", exp), ("ev_in", charge), ("ev_out", discharge),
                     ("curtailed", curtail), ("house", house_kw), ("climate", climate_kw), ("water", water_kw),
                     ("machines", machines_kw), ("backup", backup_kw)):
            e[k] += v * dt_h

        if cfg.home_led:
            leds[cfg.home_led] = p.home
        out = Outputs(leds=leds, motor=motor, ev_level=self._ev_level(state),
                      ev_mode="C" if charge > EPS else "D" if discharge > EPS else "I",
                      grid="B" if imp > EPS else "S" if exp > EPS else "O")
        if not why:
            why.append("everything covered by the sun")
        return Decision(now, solar_kw, fixed_kw, machines_kw, climate_kw, water_kw, charge, discharge, imp, exp, curtail,
                        buy, sell, state.ev_soc(cfg), t_out, state.indoor_c, state.tank_c, p.home, p.awake,
                        state.car_home, devices, events, "; ".join(why), out)

    def _ev_level(self, state: HouseState) -> int:
        if not self.cfg.ev:
            return 0
        n = self.cfg.ev_bar_leds
        return max(0, min(n, math.ceil(state.ev_soc(self.cfg) * n - 1e-9)))
