"""The running house: a scripted demo day or the live house, the engine stepping in a background thread, and the controls.

Demo days: only the world is simulated (docs/SPEC.md §8.4). Controls change inputs (sun, people, temperature, prices, the
clock), never what the engine decides.
Live: nothing is simulated. The clock is the real one, the forecast comes from Open-Meteo, the prices from the exchange
(aWATTar), and the photo sensor on the Arduino (A0) is the sun. Without a board the forecast stands in for the sensor.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import yaml

from smarte.arduino import CALIBRATION, SerialLink, SimulatedLink, apply_calibration, find_arduino, save_sun_raw
from smarte.clock import DemoClock, RealClock, elapsed
from smarte.config import hhmm_to_time, load_config
from smarte.prices import PriceBook
from smarte.runner import Runner
from smarte.scenario import Scenario, load_scenario
from smarte.story import StoryEvent
from smarte.weather import SolarForecast

from .place import SAVED, Place
from .watch import Watch

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
SCENARIO_DIR = ROOT / "demo/scenarios"
LIVE = "live"
SCENARIOS = {       # the two scripted days and the live house; imported days are added by scenarios()
    "sunny": {"file": SCENARIO_DIR / "demo-day-de.yaml", "title": "Sunny Saturday",
              "subtitle": "a cloud at 11, negative prices at noon, out 13–16"},
    "cloudy": {"file": SCENARIO_DIR / "demo-day-de-cloudy.yaml", "title": "Cloudy Saturday",
               "subtitle": "sun forecast for 12, but the clouds stay until 14"},
    LIVE: {"file": None, "title": "Live", "subtitle": "real time, real weather forecast and prices, the photo sensor is the sun"},
}
_titles: dict = {}  # scenario file -> (changed at, title, subtitle)


def scenarios(folder: Optional[Path] = None) -> dict:
    """Every day that can be started: the scripted days, then the days imported from a day sheet
    (`python -m smarte import-day`: a scenario file with a title in demo/scenarios), then the live house."""
    out = {k: v for k, v in SCENARIOS.items() if k != LIVE}
    built_in = {v["file"] for v in out.values()}
    for path in sorted((folder or SCENARIO_DIR).glob("*.yaml")):
        if path in built_in:
            continue
        changed = path.stat().st_mtime
        if _titles.get(path, (None,))[0] != changed:
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                raw = {}
            _titles[path] = (changed, raw.get("title"), raw.get("subtitle") or "an imported day")
        _, title, subtitle = _titles[path]
        if title:
            out[path.stem] = {"file": path, "title": str(title), "subtitle": str(subtitle)}
    out[LIVE] = SCENARIOS[LIVE]
    return out
LIVE_CONFIG = ROOT / "engine/config/germany.yaml"
TICK_S = 0.25                 # real seconds between decisions
SPEEDS = (0.5, 1, 2, 4)       # × the scenario's own speed
INJECT = ("cloud", "sun", "someone_home", "someone_leaves", "heatwave", "cold_snap", "price_spike")
REAL_TIME = "the live house runs in real time on the real world: nothing to pause, skip or script. Start a demo day for that."


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


@dataclass
class Status:
    state: str = "idle"       # idle | playing | paused | finished
    scenario: Optional[str] = None
    speed: float = 1.0


class DemoSession:
    def __init__(self, port: Optional[str] = None, day_seconds: Optional[float] = None,
                 on_story: Optional[Callable[[StoryEvent], None]] = None, autostep: bool = True,
                 live_config: Optional[Path] = None, live_offline: bool = False, calibration: Optional[Path] = None,
                 scenario_dir: Optional[Path] = None, find_place: Optional[Callable[[], Place]] = None):
        """port: None = simulated Arduino, "auto" = find one, or a device path. autostep=False: tests call tick().
        live_config: the home for live mode (default Germany); find_place: asked at each live start instead, if no
        live_config is given (where the demo is running). live_offline: live mode without downloads (tests).
        calibration: the photo sensor's dark/bright readings from `smarte hwtest` (default .cache/sensor_calibration.json)."""
        self.port_arg, self.day_seconds, self.on_story, self.autostep = port, day_seconds, on_story, autostep
        self.live_config, self.live_offline = Path(live_config or LIVE_CONFIG), live_offline
        self.find_place = None if live_config else find_place
        self.place_file = SAVED
        self.place: Optional[Place] = None        # where the live house is, if find_place said
        self.scenario_dir = Path(scenario_dir) if scenario_dir else SCENARIO_DIR     # where imported days are looked for
        self.calibration = Path(calibration) if calibration else (CALIBRATION if CALIBRATION.exists() else ROOT / CALIBRATION)
        self.lock = threading.RLock()
        self.status = Status()
        self.runner: Optional[Runner] = None
        self.scenario: Optional[Scenario] = None
        self.watch: Optional[Watch] = None        # what the video page remembers of this day
        self.version = 0                          # goes up with every decision (the live stream sends on change)
        self.stories: list[dict] = []             # all stories of this run, in order
        self.link_error: Optional[str] = None
        self._serial: Optional[SerialLink] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._end: Optional[datetime] = None
        self._base_speed = 1.0

    # ----- the Arduino (kept open across days) -----
    def _link(self, cfg):
        if self.port_arg:
            if self._serial is None:
                port = find_arduino() if self.port_arg == "auto" else self.port_arg
                if port:
                    try:
                        self._serial = SerialLink(port)
                        self.link_error = None
                    except Exception as e:      # busy, unplugged …
                        self.link_error = f"{port}: {e}"
                else:
                    self.link_error = "no Arduino on USB"
            if self._serial is not None:
                self._serial._prev = None       # a new day: send everything again
                # the photo sensor's own dark and bright readings, measured by `smarte hwtest`
                apply_calibration(cfg, self.calibration)
                return self._serial
        return SimulatedLink(self._fc, cfg.sensor.dark_raw, cfg.sensor.bright_raw, cfg.solar.peak_kw, clouds=False)

    @property
    def live(self) -> bool:
        return self.status.scenario == LIVE

    @property
    def board(self) -> str:
        if self._serial is not None:
            return self._serial.hello or "connected, no answer yet"
        return f"simulated ({self.link_error})" if self.link_error else "simulated"

    # ----- running a day -----
    def start(self, key: str = "sunny") -> None:
        days = scenarios(self.scenario_dir)
        if key not in days:
            raise ValueError(f"unknown day {key!r}; known: {', '.join(days)}")
        self.stop_thread()
        with self.lock:
            if key == LIVE:                     # the real world: real clock, real forecast and prices, the sensor is the sun
                sc, cache = None, None
                self.place = self.find_place() if self.find_place else None
                if self.place:
                    cfg = load_config(self.place.config, self.place.overrides)
                    # a forecast kept for another place must never stand in for this one
                    cache = Path(".cache") / f"live_{cfg.home.latitude:.2f}_{cfg.home.longitude:.2f}"
                else:
                    cfg = load_config(self.live_config)
                self._fc, pb = SolarForecast(cfg, offline=self.live_offline, cache_dir=cache), PriceBook(cfg, offline=self.live_offline)
                clock, sun_mode = RealClock(cfg.home.tz), "sensor"
                self._base_speed, self._end = 1.0, None
            else:
                sc = load_scenario(days[key]["file"])
                cfg = sc.cfg
                self._fc, pb = sc.forecast(), sc.prices()
                spd = self.day_seconds or sc.seconds_per_day
                self._base_speed = 86400.0 / spd
                clock, sun_mode = DemoClock(cfg.home.tz, sc.start, seconds_per_day=spd, manual=not self.autostep), "blend"
                self._end = datetime.combine(sc.start.date() + timedelta(days=1), hhmm_to_time("00:00"), tzinfo=cfg.home.tz)
            self.scenario = sc
            link = self._link(cfg)
            self.runner = Runner(cfg, clock, self._fc, pb, link, tick_real_s=TICK_S, printer=lambda s: None,
                                 sun_mode=sun_mode)
            self.runner.on_story = self._story
            self.runner.on_sun_learned = lambda raw: save_sun_raw(raw, self.calibration)
            self.runner.refresh_data(clock.now(), force=True)
            self.stories = []
            self.watch = Watch(cfg)
            self.status = Status("playing", key, 1.0)
            self._step()
            self.version += 1
        if self.autostep:
            self._stop = threading.Event()          # each thread has its own: an old one can never come back
            self._thread = threading.Thread(target=self._loop, args=(self._stop,), daemon=True, name="smarte-day")
            self._thread.start()

    def _step(self) -> None:
        """One decision of the engine, and the video's Watch sees it."""
        r = self.runner
        d = r.step()
        if self._end is None or d.time < self._end:      # a scripted day ends at midnight: the Watch keeps that day
            self.watch.feed(d, r.plan, r.state)

    def _story(self, st: StoryEvent) -> None:
        d = st.to_dict()
        self.stories.append(d)
        if self.on_story:
            try:
                self.on_story(st)
            except Exception as e:              # a push that fails must not stop the day
                log.warning("story hook failed: %s", e)

    def _loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            t0 = time.monotonic()
            self.tick()
            time.sleep(max(0.0, TICK_S - (time.monotonic() - t0)))

    def tick(self) -> None:
        """One decision (the thread calls this; tests call it directly)."""
        with self.lock:
            r = self.runner
            if r is None or self.status.state != "playing":
                return
            if self._end is not None and r.clock.now() >= self._end:
                self._finish()
                return
            self._step()
            self.version += 1

    def advance(self, minutes: float) -> None:
        """Simulate ahead as fast as possible (chapter jumps, tests). The house lives through every minute."""
        with self.lock:
            r = self.runner
            if r is None:
                return
            if self.live:
                raise ValueError(REAL_TIME)
            target = r.clock.now() + timedelta(minutes=minutes)
            while r.clock.now() < min(target, self._end):
                r.clock.advance(60)
                self._step()
            if r.clock.now() >= self._end:
                self._finish()
            self.version += 1

    def _finish(self) -> None:
        self.status.state = "finished"
        self.runner.clock.set_speed(0)

    def stop_thread(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._thread = None

    def close(self) -> None:
        self.stop_thread()
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    # ----- controls -----
    def control(self, action: str, value=None) -> None:
        if action == "start" or action == "scenario":
            return self.start(value or (self.status.scenario or "sunny"))
        if action == "reset":
            return self.start(self.status.scenario or "sunny")
        with self.lock:
            r = self.runner
            if r is None:
                raise ValueError("no day is running — start one first")
            if self.live:
                raise ValueError(REAL_TIME)
            if action == "pause":
                r.clock.set_speed(0)
                if self.status.state == "playing":
                    self.status.state = "paused"
            elif action == "play":
                if self.status.state == "finished":
                    raise ValueError("the day is over — start it again")
                self.status.state = "playing"
                r.clock.set_speed(self._base_speed * self.status.speed)
            elif action == "speed":
                v = float(value)
                if v not in SPEEDS:
                    raise ValueError(f"speed must be one of {SPEEDS}")
                self.status.speed = v
                if self.status.state == "playing":
                    r.clock.set_speed(self._base_speed * v)
            elif action == "jump_to":
                self._jump(str(value))
            elif action in ("next_chapter", "prev_chapter"):
                self._chapter(+1 if action == "next_chapter" else -1)
            elif action == "inject":
                self._inject(str(value))
            else:
                raise ValueError(f"unknown action {action!r}")
            self.version += 1

    def _jump(self, hhmm: str) -> None:
        r, sc = self.runner, self.scenario
        t = datetime.combine(sc.start.date(), hhmm_to_time(hhmm), tzinfo=sc.cfg.home.tz)
        if t < sc.start:
            raise ValueError(f"the day starts at {sc.start:%H:%M}")
        if t < r.clock.now():                       # back in time: start the day again and live up to there
            state = self.status.state
            speed = self.status.speed
            with self.lock:
                self.start(self.status.scenario)
            self.status.speed = speed
            r = self.runner
            if state == "paused":
                r.clock.set_speed(0)
                self.status.state = "paused"
        minutes = elapsed(r.clock.now(), t).total_seconds() / 60
        if minutes > 0:
            self.advance(minutes)
        if self.status.state == "playing":
            self.runner.clock.set_speed(self._base_speed * self.status.speed)

    def chapters(self) -> list[dict]:
        sc = self.scenario
        return [{"at": at, "title": title} for at, title in sc.chapters] if sc else []

    def chapter_now(self) -> Optional[dict]:
        if not self.runner:
            return None
        now = f"{self.runner.clock.now():%H:%M}"
        past = [c for c in self.chapters() if c["at"] <= now]
        return past[-1] if past else None

    def _chapter(self, step: int) -> None:
        cs = self.chapters()
        if not cs:
            return
        now = f"{self.runner.clock.now():%H:%M}"
        if step > 0:
            nxt = [c for c in cs if c["at"] > now]
            if nxt:
                self._jump(nxt[0]["at"])
        else:                       # like a music player: back to this chapter's start, or the one before if just there
            cur = self.chapter_now()
            if cur and _minutes(now) - _minutes(cur["at"]) > 15:
                return self._jump(cur["at"])
            before = [c for c in cs if c["at"] < (cur["at"] if cur else now)]
            self._jump((before[-1] if before else cs[0])["at"])

    def _inject(self, what: str) -> None:
        r = self.runner
        if what not in INJECT:
            raise ValueError(f"inject one of {', '.join(INJECT)}")
        if what == "cloud":
            r.inject_cloud(30)
        elif what == "sun":
            r.cloud_until, r.sun_override = None, None
        elif what == "someone_home":
            r.home_override = True
            r.request_replan()
        elif what == "someone_leaves":
            r.home_override = False
            r.request_replan()
        elif what in ("heatwave", "cold_snap"):
            hot = what == "heatwave"
            r.temp_override = None if r.temp_override == (34.0 if hot else -8.0) else (34.0 if hot else -8.0)
            r.request_replan()
        elif what == "price_spike":
            r.prices.buy_override = None if r.prices.buy_override else 0.60
            r.request_replan()
