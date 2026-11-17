"""The two clock-change days of 2026, in real-time mode: the wall clock jumps, real time does not."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from smarte.clock import RealClock
from smarte.config import load_config
from smarte.prices import PriceBook
from smarte.runner import Runner
from smarte.validate import NoLink
from smarte.weather import SolarForecast

ROOT = Path(__file__).resolve().parents[1]
CFG = load_config(ROOT / "config/germany.yaml")
TZ = CFG.home.tz
UTC = timezone.utc


class FakeRealClock(RealClock):
    """RealClock whose 'now' we move by hand, always through UTC like the real one."""

    def __init__(self, utc_start):
        super().__init__(TZ)
        self.utc = utc_start

    def now(self):
        return self.utc.astimezone(TZ)


def runner(utc_start):
    clock = FakeRealClock(utc_start)
    f, p = SolarForecast(CFG, offline=True), PriceBook(CFG, offline=True)
    r = Runner(CFG, clock, f, p, NoLink(), printer=lambda *a: None, sun_mode="script")
    return r, clock


def run(r, clock, hours, step_s=60):
    out = []
    for _ in range(int(hours * 3600 / step_s)):
        out.append(r.step())
        clock.utc += timedelta(seconds=step_s)
    return out


# spring: 02:00 -> 03:00 at 01:00 UTC. autumn: 03:00 -> 02:00 at 01:00 UTC.
SPRING, AUTUMN = datetime(2026, 3, 29, 0, 0, tzinfo=UTC), datetime(2026, 10, 25, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize("start", [SPRING, AUTUMN])
def test_always_on_load_follows_real_time_across_the_change(start):
    r, clock = runner(start)
    run(r, clock, 2)                    # 2 real hours around the change
    # the fridge etc. ran 2 real hours (minus the first tick), whatever the wall clock did
    assert r.state.energy["house"] >= CFG.always_on_kw * 1.9
    assert r.state.energy["house"] <= (CFG.always_on_kw + CFG.climate.max_kw + CFG.water.kw) * 2.1


def test_spring_gap_is_not_an_hour_of_physics():
    r, clock = runner(SPRING + timedelta(minutes=59))
    r.step()
    clock.utc += timedelta(seconds=60)  # one real minute, but the wall clock goes 01:59 -> 03:00
    before = r.state.tank_c
    r.step()
    assert abs(r.state.tank_c - before) < 0.1


def test_autumn_repeated_hour_keeps_counting():
    r, clock = runner(AUTUMN + timedelta(minutes=30))
    t0 = r.state.energy["house"]
    run(r, clock, 1)                    # crosses 03:00 -> 02:00
    assert r.state.energy["house"] - t0 >= CFG.always_on_kw * 0.95


def test_plan_stays_fresh_through_the_repeated_hour():
    r, clock = runner(AUTUMN + timedelta(minutes=30))
    made = set()
    for _ in range(90):
        r.step()
        made.add(r.plan.made_at.astimezone(UTC))
        clock.utc += timedelta(seconds=60)
    assert len(made) >= 5               # every 15 min, also while the wall clock repeats


@pytest.mark.parametrize("start", [datetime(2026, 3, 29, 0, 15, tzinfo=UTC), datetime(2026, 10, 25, 0, 15, tzinfo=UTC)])
def test_a_machine_runs_its_real_length_across_the_change(start):
    from smarte.house import Job
    r, clock = runner(start)
    a = CFG.appliance("Dishwasher")                       # not noisy: it may run at night
    now = clock.now()
    r.state.jobs["Dishwasher"] = Job("Dishwasher", now.date(), now, now + timedelta(minutes=a.minutes))  # must start now
    started = None
    for _ in range(4 * 60):
        d = r.step()
        j = r.state.jobs["Dishwasher"]
        if j.state == "running" and started is None:
            started = clock.utc
        if j.state == "done":
            break
        clock.utc += timedelta(seconds=60)
    assert started is not None and j.state == "done"
    assert (clock.utc - started).total_seconds() / 60 == pytest.approx(a.minutes, abs=2)


def test_demo_clock_days_have_their_real_length():
    from smarte.clock import DemoClock
    for day, hours in ((datetime(2026, 3, 29, tzinfo=TZ), 23), (datetime(2026, 10, 25, tzinfo=TZ), 25)):
        c = DemoClock(TZ, day, manual=True)
        c.advance(hours * 3600)
        assert (c.now().hour, c.now().day) == (0, day.day + 1)
