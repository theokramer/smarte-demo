"""Clocks: real time for normal use, a fast clock for the demo (1 day in 3 minutes)."""
from __future__ import annotations

import time as _time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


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
        if self.manual:
            return self.start_sim + self._manual_offset
        elapsed = _time.monotonic() - self._real_start
        return self.start_sim + timedelta(seconds=elapsed * self.speed)

    def advance(self, sim_seconds: float) -> None:
        self._manual_offset += timedelta(seconds=sim_seconds)
