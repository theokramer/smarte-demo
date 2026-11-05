"""What is going on inside the house: room lights, the washer job, the (simulated) EV battery."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .config import Config, in_any


@dataclass
class HouseState:
    ev_soc_kwh: float = 0.0
    washer_state: str = "idle"          # idle -> waiting -> running -> done (resets every day)
    washer_day: date | None = None
    washer_start: datetime | None = None
    washer_end: datetime | None = None
    money: float = 0.0                  # + earned from selling, - paid for buying (since start)
    energy: dict = field(default_factory=lambda: {"solar": 0.0, "bought": 0.0, "sold": 0.0,
                                                  "ev_in": 0.0, "ev_out": 0.0, "curtailed": 0.0,
                                                  "house": 0.0})

    @classmethod
    def initial(cls, cfg: Config) -> "HouseState":
        return cls(ev_soc_kwh=cfg.ev.start_soc * cfg.ev.capacity_kwh if cfg.ev else 0.0)

    def ev_soc(self, cfg: Config) -> float:
        return self.ev_soc_kwh / cfg.ev.capacity_kwh if cfg.ev else 0.0


def base_load(cfg: Config, t: datetime) -> tuple[float, dict[int, bool]]:
    """Always-on load + rooms whose lights are on at time t. Returns (kW, {led: on})."""
    leds = {r.led: in_any(r.on, t) for r in cfg.rooms}
    kw = cfg.always_on_kw + sum(r.kw for r in cfg.rooms if leds[r.led])
    return kw, leds


def washer_times(cfg: Config, day: date, tz) -> tuple[datetime, datetime]:
    """(ready_at, latest_start) for the washer job of a given day."""
    w = cfg.washer
    ready = datetime.combine(day, w.ready_at, tzinfo=tz)
    done_by = datetime.combine(day, w.done_by, tzinfo=tz)
    return ready, done_by - timedelta(minutes=w.duration_min)


def update_washer_job(cfg: Config, state: HouseState, now: datetime) -> None:
    """Create today's job once it's loaded (ready_at) and finish running jobs."""
    if not cfg.washer:
        return
    if state.washer_state == "running" and now >= state.washer_end:
        state.washer_state = "done"
    ready, _ = washer_times(cfg, now.date(), now.tzinfo)
    if state.washer_day != now.date() and now >= ready and state.washer_state != "running":
        state.washer_day = now.date()
        state.washer_state = "waiting"
        state.washer_start = state.washer_end = None


def ev_plugged(cfg: Config, t: datetime) -> bool:
    return bool(cfg.ev) and in_any(cfg.ev.plugged_in, t)
