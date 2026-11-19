"""The main loop: read sensor -> (re)plan -> decide -> send to Arduino -> log."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta
from typing import Optional

from .arduino import SunLearner, sensor_light, sensor_to_kw
from .baseline import Comparison
from .clock import elapsed
from .config import Config, hhmm_to_time
from .controller import Controller, Decision
from .house import HouseState
from .planner import Plan, Planner
from .prices import PriceBook
from .story import StoryEvent, StoryTeller
from .weather import SolarForecast

PRICE_OVERRIDE_HOURS = timedelta(hours=3)   # how far ahead an admin price counts
FETCH_EVERY = {"forecast": timedelta(minutes=30), "prices": timedelta(minutes=60)}   # on the house's clock
GRID = {"B": "BUY ", "S": "SELL", "O": "----"}
SUN_MODES = ("sensor", "script", "blend")


def sun_now(mode: str, script_kw: float, raw: Optional[float], dark: int, bright: int, peak_kw: float) -> tuple[float, str]:
    """Where the sun comes from: the script, the photo sensor, or the script dimmed by the sensor."""
    if mode == "script":
        return script_kw, "script"
    if mode == "blend":
        brightness = 1.0 if raw is None else sensor_to_kw(raw, dark, bright, 1.0)
        return round(script_kw * brightness, 3), "blend"
    if raw is None:
        return script_kw, "forecast (no sensor reading yet)"
    return sensor_to_kw(raw, dark, bright, peak_kw), "photo sensor"


class Runner:
    def __init__(self, cfg: Config, clock, forecast: SolarForecast, prices: PriceBook, link,
                 logbook=None, tick_real_s: float = 1.0, printer=print, status_every_min: Optional[int] = None,
                 sun_mode: str = "sensor"):
        if sun_mode not in SUN_MODES:
            raise ValueError(f"unknown sun mode {sun_mode}")
        self.sun_mode = sun_mode
        self.cfg, self.clock, self.forecast, self.prices, self.link = cfg, clock, forecast, prices, link
        self.logbook = logbook
        self.tick_real_s = tick_real_s
        self.print = printer
        self.planner = Planner(cfg, forecast, prices)
        self.controller = Controller(cfg, prices)
        self.state = HouseState.initial(cfg, clock.now())
        self.compare = Comparison.start(cfg, clock.now())   # the same house without SmartE
        self.teller = StoryTeller(cfg)
        self.stories: list[StoryEvent] = []
        self.on_story = None                           # callback(StoryEvent), e.g. the Director
        self.plan: Optional[Plan] = None
        self.last: Optional[datetime] = None
        self.last_decision: Optional[Decision] = None
        self.events: list[tuple[str, str]] = []
        self._last_status: Optional[datetime] = None
        self._status_every = timedelta(minutes=status_every_min or (15 if clock.speed > 1 else 5))
        self._last_fetch: dict = {"forecast": (None, -1e9), "prices": (None, -1e9)}   # (house time, real seconds)
        self.run_id = uuid.uuid4().hex[:8]
        # dashboard overrides (None = automatic)
        self.sun_override: Optional[float] = None      # 0..1 of peak, replaces the photo sensor
        self.temp_override: Optional[float] = None     # °C outside
        self.home_override: Optional[bool] = None      # someone home?
        self.cloud_until: Optional[datetime] = None    # an injected cloud (Director key C) until this time
        self.cloud_factor = 0.25
        self.sun_source = "starting"
        self._sun_learner = SunLearner()               # live: what a direct light reads like on this sensor
        self.on_sun_learned = None                     # callback(sun_raw), e.g. to save it with the calibration
        self.history: list[dict] = []
        self._replan = True
        self._jumped = False
        self._skipped = timedelta(0)                   # simulated time skipped by jump_to

    def jump_to(self, hhmm: str) -> None:
        """Skip to the next time this clock time comes up. The house doesn't age during the skip."""
        t = hhmm_to_time(hhmm)
        now = self.clock.now()
        target = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        self.clock.jump_to(target)
        self._skipped += elapsed(now, target)
        self._jumped = True
        self._replan = True

    def inject_cloud(self, minutes: float = 30) -> None:
        """A cloud passes over the house: the sun drops to a quarter for a while (a surprise, not in the forecast)."""
        self.cloud_until = self.clock.now() + timedelta(minutes=minutes)

    def request_replan(self) -> None:
        self._replan = True

    def refresh_data(self, now: datetime, force: bool = False) -> None:
        """Ask the weather service and the price source again, by the house's clock, and plan again with the answer.
        A source that downloads is asked no more often in real time either (a fast demo day must not flood it)."""
        real = time.monotonic()
        for key, source in (("forecast", self.forecast), ("prices", self.prices)):
            every = FETCH_EVERY[key]
            at, at_real = self._last_fetch[key]
            due = at is None or abs(elapsed(at, now)) >= every
            if due and not source.local:
                due = real - at_real >= every.total_seconds()
            if force or due:
                source.refresh(now)
                self._last_fetch[key] = (now, real)
                self._replan = True

    def step(self) -> Decision:
        now = self.clock.now()
        if self._jumped:
            self.last, self._jumped = None, False
        dt_h = 0.0 if self.last is None else max(0.0, elapsed(self.last, now).total_seconds() / 3600)
        self.last = now
        self.prices.override_until = now + PRICE_OVERRIDE_HOURS
        self.refresh_data(now)

        raw = self.link.read_sensor(now)
        if self.sun_override is not None:
            solar_kw = round(self.sun_override * self.cfg.solar.peak_kw, 3)
            self.sun_source = "dashboard slider"
        else:
            s = self.cfg.sensor
            if self.sun_mode != "sensor" and getattr(self.link, "follows_forecast", False):
                raw = None                             # it only echoes the forecast: don't apply the sun twice
            if raw is not None and self.sun_mode == "sensor" and not getattr(self.link, "follows_forecast", False):
                # a real sensor is the sun: full sun is a direct light on it, and the room's light is a share of that
                if self._sun_learner.see(raw, s) and self.on_sun_learned:
                    self.on_sun_learned(s.sun_raw)
                solar_kw = round(sensor_light(raw, s, direct=True) * self.cfg.solar.peak_kw, 3)
                self.sun_source = getattr(self.link, "sensor_name", "photo sensor")
            else:                                      # a scripted day (room light is the sky as scripted), or simulated
                solar_kw, self.sun_source = sun_now(self.sun_mode, self.forecast.actual_solar_kw(now), raw,
                                                    s.dark_raw, s.bright_raw, self.cfg.solar.peak_kw)
                if raw is not None and self.sun_mode == "sensor":
                    self.sun_source = getattr(self.link, "sensor_name", "photo sensor")
        if self.cloud_until is not None and self.sun_override is None:
            if now < self.cloud_until:
                solar_kw = round(solar_kw * self.cloud_factor, 3)
                self.sun_source += " + passing cloud"
            else:
                self.cloud_until = None
        t_out = self.temp_override if self.temp_override is not None else self.forecast.actual_temperature(now)

        if self._replan or self.plan is None or elapsed(self.plan.made_at, now) >= timedelta(minutes=15):
            self.plan = self.planner.plan(now, self.state, self.home_override)
            self._replan = False
            if self.logbook:
                self.logbook.plan(now, self.plan.notes)

        jobs_before = {k: v.state for k, v in self.state.jobs.items()}
        car_before = self.state.car_home
        d = self.controller.tick(now, solar_kw, t_out, dt_h, self.state, self.plan, self.home_override)
        self.compare.update(d, dt_h, self.state, self.plan, self.home_override)
        if {k: v.state for k, v in self.state.jobs.items()} != jobs_before or self.state.car_home != car_before:
            self._replan = True                       # something changed -> re-plan next tick
        for e in d.events:
            self.events.append((d.time.strftime("%H:%M"), e))
            self.print(f"   {d.time:%H:%M}  ▸ {e}")
        self.events = self.events[-30:]
        for st in self.teller.feed(d, self.plan, self.compare.today):
            self.stories.append(st)
            self.print(f"   {st.t:%H:%M}  ★ {st.caption}  —  {st.detail}")
            if self.on_story:
                self.on_story(st)
        self.stories = self.stories[-50:]
        self.link.apply(d.outputs)
        if self.logbook:
            self.logbook.decision(d, self.state.money)
        self.last_decision = d
        if self._last_status is None or elapsed(self._last_status, now) >= self._status_every:
            self._last_status = now
            self.history.append({"t": d.time.strftime("%H:%M"), "solar": round(d.solar_kw, 2),
                                 "load": round(d.house_kw, 2), "grid": round(d.grid_import_kw - d.grid_export_kw, 2),
                                 "ev": round(d.ev_soc, 3), "indoor": round(d.indoor_c, 1), "tank": round(d.tank_c, 0),
                                 "buy": d.buy, "sell": d.sell})
            self.history = self.history[-200:]
            self.print(self.status_line(d))
            if self.logbook:
                self.logbook.commit()
        return d

    def status_line(self, d: Decision) -> str:
        cur = self.cfg.home.currency
        who = "home " if d.home else "away "
        car = f"car {d.ev_soc:4.0%}{'' if d.car_home else ' away'} " if self.cfg.ev else ""
        return (f"{d.time:%a %H:%M} {who}| sun {d.solar_kw:3.1f} | uses {d.house_kw:3.1f} kW "
                f"(heat {d.climate_kw:3.1f}, water {d.water_kw:3.1f}, machines {d.machines_kw:3.1f}) | "
                f"in {d.indoor_c:4.1f}°C out {d.t_out:4.1f}°C tank {d.tank_c:2.0f}°C | {car}| grid {GRID[d.outputs.grid]} "
                f"| buy {cur}{d.buy:.2f} | total {cur}{self.state.money:+.2f} | {d.reason}")

    def run(self, sim_hours: Optional[float] = None, fast: bool = False, fast_step_s: float = 60) -> None:
        start = self.clock.now()
        self.refresh_data(start, force=True)
        self.print(f"Weather: {self.forecast.source} · Prices: {self.prices.describe()}")
        try:
            while sim_hours is None or elapsed(start, self.clock.now()) - self._skipped < timedelta(hours=sim_hours):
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
        return (f"\nSummary: sun {e['solar']:.1f} kWh · house used {e['house']:.1f} kWh (heat pump {e['climate']:.1f}, "
                f"water {e['water']:.1f}, machines {e['machines']:.1f}) · bought {e['bought']:.1f} · sold {e['sold']:.1f} · "
                f"car +{e['ev_in']:.1f}/−{e['ev_out']:.1f} kWh (driving {e['driving']:.1f}) · curtailed {e['curtailed']:.1f} · "
                f"money {cur}{self.state.money:+.2f}" + self._saved_text())

    def _saved_text(self) -> str:
        t, cur = self.compare.today, self.cfg.home.currency
        if t is None:
            return ""
        return (f"\nToday without SmartE {cur}{t.baseline_cost:.2f}, with SmartE {cur}{t.smarte_cost:.2f}, "
                f"carried into tomorrow {cur}{t.carried:+.2f} · saved {cur}{t.saved:.2f}")
