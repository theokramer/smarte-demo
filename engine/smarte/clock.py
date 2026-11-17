"""Clocks: real time for normal use, a fast clock for the demo (1 day in 3 minutes)."""
from __future__ import annotations

import time as _time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def elapsed(a: datetime, b: datetime) -> timedelta:
    """Real time from a to b. Python subtracts two times of one time zone by wall clock, which is
    an hour off across a clock change, so always go through UTC."""
    return b.astimezone(timezone.utc) - a.astimezone(timezone.utc)


def later(t: datetime, delta: timedelta) -> datetime:
    """t plus real time, in t's own time zone."""
    return (t.astimezone(timezone.utc) + delta).astimezone(t.tzinfo)


class RealClock:
    speed = 1.0

    def __init__(self, tz: ZoneInfo):
        self.tz = tz

    def now(self) -> datetime:
        return datetime.now(self.tz)


class DemoClock:
    """Simulated time that runs `speed` times faster than real time.

    speed = 86400 / seconds_per_day, so 180 s per day -> 480x.
    `manual=True` makes time advance only via `advance()` (used by tests and --fast runs).
    """

    def __init__(self, tz: ZoneInfo, start: datetime, seconds_per_day: float = 180, manual: bool = False):
        self.tz = tz
        self.start_sim = start
        self.speed = 86400.0 / seconds_per_day
        self.manual = manual
        self._real_start = _time.monotonic()
        self._manual_offset = timedelta(0)

    def now(self) -> datetime:
        offset = self._manual_offset
        if not self.manual:
            offset += timedelta(seconds=(_time.monotonic() - self._real_start) * self.speed)
        return later(self.start_sim, offset)

    def advance(self, sim_seconds: float) -> None:
        self._manual_offset += timedelta(seconds=sim_seconds)

    def set_speed(self, speed: float) -> None:
        """Change how fast time runs from now on (0 = paused)."""
        self.start_sim, self._manual_offset = self.now(), timedelta(0)
        self._real_start = _time.monotonic()
        self.speed = speed

    def jump_to(self, target: datetime) -> None:
        self._manual_offset += elapsed(self.now(), target)
