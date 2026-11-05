"""The main loop: read sensor -> (re)plan -> decide -> send to Arduino -> log."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta

from .arduino import sensor_to_kw
from .config import Config
from .controller import Controller, Decision
from .house import HouseState, update_washer_job
from .planner import Plan, Planner
from .prices import PriceBook
from .weather import SolarForecast

GRID = {"B": "BUY ", "S": "SELL", "O": "----"}
EVM = {"C": "charging", "D": "powering house", "I": "idle"}


class Runner:
    def __init__(self, cfg: Config, clock, forecast: SolarForecast, prices: PriceBook, link,
                 logbook=None, tick_real_s: float = 1.0, printer=print, status_every_min: int | None = None):
        self.cfg, self.clock, self.forecast, self.prices, self.link = cfg, clock, forecast, prices, link
        self.logbook = logbook
        self.tick_real_s = tick_real_s
        self.print = printer
        self.planner = Planner(cfg, forecast, prices)
        self.controller = Controller(cfg, prices)
        self.state = HouseState.initial(cfg)
        self.plan: Plan | None = None
        self.last: datetime | None = None
        self.last_decision: Decision | None = None
        self._last_status: datetime | None = None
        self._status_every = timedelta(minutes=status_every_min or (15 if clock.speed > 1 else 5))
        self._last_fetch_real = {"forecast": -1e9, "prices": -1e9}
        self.run_id = uuid.uuid4().hex[:8]
        self.sun_override: float | None = None   # 0..1 from the dashboard slider (replaces the sensor)
        self.sun_source = "starting"
        self.history: list[dict] = []

    # ----- data refresh (by real time, so the fast demo doesn't spam the APIs) -----
    def refresh_data(self, now: datetime, force: bool = False) -> None:
        t = time.monotonic()
        if force or t - self._last_fetch_real["forecast"] > 30 * 60:
            self.forecast.refresh(now)
            self._last_fetch_real["forecast"] = t
        if force or t - self._last_fetch_real["prices"] > 60 * 60:
            self.prices.refresh(now)
            self._last_fetch_real["prices"] = t

    def step(self) -> Decision:
        now = self.clock.now()
        dt_h = 0.0 if self.last is None else max(0.0, (now - self.last).total_seconds() / 3600)
        self.last = now
        self.refresh_data(now)

        raw = self.link.read_sensor(now)
        if self.sun_override is not None:
            solar_kw = round(self.sun_override * self.cfg.solar.peak_kw, 3)
            self.sun_source = "dashboard slider"
        elif raw is None:  # no reading yet (Arduino still booting)
            solar_kw = self.forecast.solar_kw(now)
            self.sun_source = "forecast (no sensor reading yet)"
        else:
            s = self.cfg.sensor
            solar_kw = sensor_to_kw(raw, s.dark_raw, s.bright_raw, self.cfg.solar.peak_kw)
            self.sun_source = getattr(self.link, "sensor_name", "photo sensor")

        before = self.state.washer_state
        update_washer_job(self.cfg, self.state, now)
        if (self.plan is None or now - self.plan.made_at >= timedelta(minutes=15)
                or before != self.state.washer_state):
            self.plan = self.planner.plan(now, self.state)
            if self.logbook:
                self.logbook.plan(now, self.plan.notes)

        before = self.state.washer_state
        d = self.controller.tick(now, solar_kw, dt_h, self.state, self.plan)
        if before != self.state.washer_state:  # washer just started -> plan the rest of the day around it
            self.plan = self.planner.plan(now, self.state)
        self.link.apply(d.outputs)
        if self.logbook:
            self.logbook.decision(d, self.state.money)
        self.last_decision = d
        if self._last_status is None or now - self._last_status >= self._status_every:
            self._last_status = now
            self.history.append({"t": d.time.strftime("%H:%M"), "solar": round(d.solar_kw, 2),
                                 "load": round(d.house_kw + d.washer_kw, 2),
                                 "grid": round(d.grid_import_kw - d.grid_export_kw, 2),
                                 "ev": round(d.ev_soc, 3), "buy": d.buy, "sell": d.sell})
            self.history = self.history[-200:]
            self.print(self.status_line(d))
            if self.logbook:
                self.logbook.commit()
        return d

    def status_line(self, d: Decision) -> str:
        cur = self.cfg.home.currency
        w = self.state.washer_state
        if w == "waiting" and self.plan and self.plan.washer_start:
            w = f"waits ({self.plan.washer_start:%H:%M})"
        ev = f"car {d.ev_soc:4.0%} {EVM[d.outputs.ev_mode]:<14}" if self.cfg.ev else ""
        return (f"{d.time:%a %H:%M} | sun {d.solar_kw:4.1f} kW | house {d.house_kw + d.washer_kw:4.1f} | "
                f"washer {w:<13} | {ev}| grid {GRID[d.outputs.grid]} | buy {cur}{d.buy:.3f} sell {cur}{d.sell:.3f} | "
                f"total {cur}{self.state.money:+.2f} | {d.reason}")

    def run(self, sim_hours: float | None = None, fast: bool = False, fast_step_s: float = 60) -> None:
        start = self.clock.now()
        self.refresh_data(start, force=True)
        self.print(f"Weather: {self.forecast.source} · Prices: {self.prices.describe()}")
        try:
            while sim_hours is None or self.clock.now() - start < timedelta(hours=sim_hours):
                self.step()
                if fast:
                    self.clock.advance(fast_step_s)
                else:
                    time.sleep(self.tick_real_s)
        finally:
            self.link.close()
            if self.logbook:
                self.logbook.close()
        self.print(self.summary())

    def summary(self) -> str:
        e, cur = self.state.energy, self.cfg.home.currency
        return (f"\nSummary: solar {e['solar']:.1f} kWh, bought {e['bought']:.1f} kWh, sold {e['sold']:.1f} kWh, "
                f"car charged {e['ev_in']:.1f} kWh / gave back {e['ev_out']:.1f} kWh, curtailed {e['curtailed']:.1f} kWh. "
                f"Money: {cur}{self.state.money:+.2f}"
                + (f", car now {self.state.ev_soc(self.cfg):.0%}" if self.cfg.ev else ""))
