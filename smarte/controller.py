"""The controller runs every tick (1 s real time). It follows the plan but reacts to the real sunlight
measured by the photo sensor. This is the flowchart "Demo v1 – Decision every second" in FigJam."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .config import Config
from .house import HouseState, base_load, ev_plugged, update_washer_job
from .planner import Plan
from .prices import PriceBook

EPS = 0.05  # kW – below this we treat a flow as zero


@dataclass
class Outputs:
    """What the Arduino should show."""
    room_leds: dict[int, bool] = field(default_factory=dict)
    motor: int = 0              # 0..255
    ev_level: int = 0           # number of lit EV LEDs
    ev_mode: str = "I"          # C = charging, D = discharging (powering the house), I = idle
    grid: str = "O"             # B = buying, S = selling, O = nothing


@dataclass
class Decision:
    time: datetime
    solar_kw: float
    house_kw: float
    washer_kw: float
    ev_charge_kw: float
    ev_discharge_kw: float
    grid_import_kw: float
    grid_export_kw: float
    curtailed_kw: float
    buy: float
    sell: float
    ev_soc: float
    reason: str
    outputs: Outputs


class Controller:
    def __init__(self, cfg: Config, prices: PriceBook):
        self.cfg, self.prices = cfg, prices

    def tick(self, now: datetime, solar_kw: float, dt_h: float, state: HouseState, plan: Plan) -> Decision:
        cfg, ev, cur = self.cfg, self.cfg.ev, self.cfg.home.currency
        buy, sell = self.prices.buy(now), self.prices.sell(now)
        house_kw, leds = base_load(cfg, now)
        why: list[str] = []

        # --- washer: start when planned (and the sun is really there), or when it can't wait longer
        update_washer_job(cfg, state, now)
        if cfg.washer and state.washer_state == "waiting" and plan.washer_start and now >= plan.washer_start:
            surplus_now = solar_kw - house_kw
            must = plan.washer_latest_start is not None and now >= plan.washer_latest_start
            if surplus_now >= 0.5 * cfg.washer.kw or must:
                state.washer_state = "running"
                state.washer_start = now
                state.washer_end = now + timedelta(minutes=cfg.washer.duration_min)
                why.append("washer started" + (" (deadline)" if must and surplus_now < 0.5 * cfg.washer.kw
                                               else " on sunshine"))
            else:
                why.append("washer waits for the sun to come back")
        washer_kw = cfg.washer.kw if cfg.washer and state.washer_state == "running" else 0.0

        net = solar_kw - house_kw - washer_kw
        charge = discharge = imp = exp = curtail = 0.0
        plugged = ev_plugged(cfg, now)
        soc = state.ev_soc_kwh
        room_kwh = (ev.capacity_kwh - soc) if ev else 0.0

        if net >= 0:
            if ev and plugged and room_kwh > 0.01:
                wants = (soc < plan.ev_target_soc * ev.capacity_kwh and plan.keep_value > sell) or sell <= 0
                if wants:
                    charge = min(net, ev.max_charge_kw, room_kwh / ev.efficiency / max(dt_h, 1e-9))
                    why.append(f"surplus {net:.1f} kW → car (worth {cur}{plan.keep_value:.3f} later vs "
                               f"{cur}{sell:.3f} selling now)" if sell > 0 else
                               f"surplus {net:.1f} kW → car (selling pays nothing right now)")
            rest = net - charge
            if rest > EPS:
                if sell < 0:
                    curtail = rest
                    why.append(f"exchange price negative → panels throttled by {rest:.1f} kW")
                else:
                    exp = rest
                    why.append(f"selling {rest:.1f} kW at {cur}{sell:.3f}")
        else:
            deficit = -net
            if (ev and ev.bidirectional and plugged and buy >= plan.discharge_threshold
                    and soc > max(ev.reserve_soc, ev.needed_soc_at_departure) * ev.capacity_kwh):
                floor = max(ev.reserve_soc, ev.needed_soc_at_departure) * ev.capacity_kwh
                discharge = min(deficit, ev.max_discharge_kw, (soc - floor) * ev.efficiency / max(dt_h, 1e-9))
                why.append(f"car powers the house ({discharge:.1f} kW, grid costs {cur}{buy:.3f})")
            imp = deficit - discharge
            if imp > EPS:
                why.append(f"buying {imp:.1f} kW at {cur}{buy:.3f}")

        # cheap grid charging (only when solar won't fill the car in time, or prices are negative)
        if ev and plugged and discharge == 0 and room_kwh > 0.01:
            need = ev.needed_soc_at_departure * ev.capacity_kwh - soc
            if (need > 0 and buy <= plan.grid_charge_threshold) or buy <= 0:
                extra = min(ev.max_charge_kw - charge, room_kwh / ev.efficiency / max(dt_h, 1e-9))
                if extra > EPS:
                    charge += extra
                    imp += extra
                    why.append(f"negative price → car +{extra:.1f} kW from the grid" if buy <= 0 else
                               f"car needs {ev.needed_soc_at_departure:.0%} by {ev.departure:%H:%M}, sun won't make it → "
                               f"+{extra:.1f} kW from the grid at {cur}{buy:.3f} (cheapest hours)")

        # --- update the simulated battery and the money counter
        if ev:
            state.ev_soc_kwh = min(ev.capacity_kwh, max(0.0, soc + (charge * ev.efficiency - discharge / ev.efficiency) * dt_h))
        state.money += (exp * sell - imp * buy) * dt_h
        e = state.energy
        e["solar"] += (solar_kw - curtail) * dt_h
        e["bought"] += imp * dt_h
        e["sold"] += exp * dt_h
        e["ev_in"] += charge * dt_h
        e["ev_out"] += discharge * dt_h
        e["curtailed"] += curtail * dt_h
        e["house"] += (house_kw + washer_kw) * dt_h

        out = Outputs(
            room_leds=leds,
            motor=cfg.washer.motor_speed if washer_kw else 0,
            ev_level=self._ev_level(state),
            ev_mode="C" if charge > EPS else "D" if discharge > EPS else "I",
            grid="B" if imp > EPS else "S" if exp > EPS else "O",
        )
        if not why:
            why.append("balanced")
        return Decision(now, solar_kw, house_kw, washer_kw, charge, discharge, imp, exp, curtail,
                        buy, sell, state.ev_soc(cfg), "; ".join(why), out)

    def _ev_level(self, state: HouseState) -> int:
        if not self.cfg.ev:
            return 0
        n = self.cfg.ev_bar_leds
        return max(0, min(n, math.ceil(state.ev_soc(self.cfg) * n - 1e-9)))
