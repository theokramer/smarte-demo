"""A small step time series: value is constant within each [start, end) interval."""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass
class Step:
    start: datetime
    end: datetime
    value: float


class StepSeries:
    def __init__(self, steps: list[Step]):
        self.steps = sorted(steps, key=lambda s: s.start)
        self._starts = [s.start for s in self.steps]

    def __len__(self) -> int:
        return len(self.steps)

    @property
    def end(self) -> datetime | None:
        return self.steps[-1].end if self.steps else None

    def at(self, t: datetime, fallback_days: int = 3) -> float | None:
        """Value at t. If t is outside the data, repeat the same clock time from earlier/later days."""
        for shift in range(fallback_days + 1):
            for sign in (-1, 1) if shift else (0,):
                v = self._exact(t + sign * timedelta(days=shift))
                if v is not None:
                    return v
        return None

    def _exact(self, t: datetime) -> float | None:
        i = bisect.bisect_right(self._starts, t) - 1
        if i >= 0 and self.steps[i].start <= t < self.steps[i].end:
            return self.steps[i].value
        return None
