from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from smarte import validate
from smarte.baseline import BaselineHouse, Comparison, DaySavings, carried_kwh, replacement_price
from smarte.clock import DemoClock
from smarte.config import load_config
from smarte.house import HouseState, Job
from smarte.planner import Plan, Slot
from smarte.runner import Runner
from smarte.scenario import load_scenario
from smarte.validate import NoLink

ROOT = Path(__file__).resolve().parents[1]
DE = load_config(ROOT / "config/germany.yaml")
DAY = ROOT.parent / "demo/scenarios/demo-day-de.yaml"
TZ = DE.home.tz


def day_run(sc=None):
    sc = sc or load_scenario(DAY)
    f, p = sc.forecast(), sc.prices()
    clock = DemoClock(sc.cfg.home.tz, sc.start, manual=True)
    r = Runner(sc.cfg, clock, f, p, NoLink(), printer=lambda *a: None, sun_mode="script")
    for _ in range(16 * 60):
        r.step()
        clock.advance(60)
    return r


def slot(t, sell=0.08, buy=0.3, solar=0.0):
    return Slot(t, solar, 0.2, 0.0, buy, sell, True, True, True, 15.0)


def test_baseline_starts_machines_when_they_are_loaded():
    r = day_run()
    b = r.compare.baseline.state
    assert b.jobs["Washer"].start.strftime("%H:%M") == "07:30"
    assert b.jobs["Dryer"].start == b.jobs["Washer"].end                  # right after the washer
    assert b.jobs["Dishwasher"].start.strftime("%H:%M") == "19:30"


def test_baseline_water_is_a_plain_thermostat():
    r = day_run()
    assert r.compare.baseline.state.tank_c <= DE.water.normal_c + 0.5


def test_baseline_car_charges_at_full_power_when_plugged_in():
    r = day_run()
    b = r.compare.baseline.state
    assert b.ev_soc(r.cfg) >= 0.5 and b.energy["ev_in"] > 5


def test_baseline_balances_its_energy():
    r = day_run()
    e = r.compare.baseline.state.energy
    assert e["solar"] + e["bought"] == pytest.approx(e["house"] + e["ev_in"] + e["sold"], abs=1e-6)


def test_baseline_never_uses_the_car_for_the_house():
    assert day_run().compare.baseline.state.energy["ev_out"] == 0


def test_same_world_for_both():
    r = day_run()
    assert r.compare.baseline.state.energy["solar"] == pytest.approx(
        r.state.energy["solar"] + r.state.energy["curtailed"], abs=1e-6)


def test_two_identical_houses_have_nothing_to_compare():
    t = datetime(2026, 6, 20, 12, tzinfo=TZ)
    a, b = HouseState.initial(DE, t), HouseState.initial(DE, t)
    assert carried_kwh(DE, a, t, 15) == carried_kwh(DE, b, t, 15)


def test_a_fuller_car_and_a_hotter_tank_count_as_carried_value():
    t = datetime(2026, 6, 20, 12, tzinfo=TZ)
    a, b = HouseState.initial(DE, t), HouseState.initial(DE, t)
    a.ev_soc_kwh += 10
    assert carried_kwh(DE, a, t, 18) - carried_kwh(DE, b, t, 18) == pytest.approx(10 / DE.ev.efficiency)
    b = HouseState.initial(DE, t)
    a = HouseState.initial(DE, t)
    a.tank_c += 10
    assert carried_kwh(DE, a, t, 18) - carried_kwh(DE, b, t, 18) == pytest.approx(10 * DE.water.tank_kwh_per_k)


def test_a_postponed_job_is_a_cost_still_to_come():
    t = datetime(2026, 6, 20, 20, tzinfo=TZ)
    a, b = HouseState.initial(DE, t), HouseState.initial(DE, t)
    a.jobs["Dishwasher"] = Job("Dishwasher", t.date(), t, t + timedelta(hours=20))
    dish = DE.appliance("Dishwasher")
    assert carried_kwh(DE, b, t, 18) - carried_kwh(DE, a, t, 18) == pytest.approx(dish.kw * dish.minutes / 60)


def test_a_running_job_owes_only_what_is_left():
    t = datetime(2026, 6, 20, 20, tzinfo=TZ)
    a, b = HouseState.initial(DE, t), HouseState.initial(DE, t)
    a.jobs["Dishwasher"] = Job("Dishwasher", t.date(), t, t, "running", t, t + timedelta(minutes=30))
    assert carried_kwh(DE, b, t, 18) - carried_kwh(DE, a, t, 18) == pytest.approx(DE.appliance("Dishwasher").kw * 0.5)


def test_stored_energy_is_worth_less_when_tomorrow_is_sunny():
    t = datetime(2026, 6, 20, 20, tzinfo=TZ)
    cloudy = Plan(made_at=t, slots=[slot(t)])
    sunny = Plan(made_at=t, slots=[slot(t, solar=4.0)])
    assert replacement_price(cloudy) == pytest.approx(0.3) and replacement_price(sunny) == pytest.approx(0.08)


def test_fair_count_is_lower_than_raw_money_when_smarte_only_stored_more():
    d = DaySavings(date(2026, 6, 20), 1.0, 2.0, -0.4, 0.6)
    assert d.raw_saved == 1.0 and d.saved < d.raw_saved


def test_demo_day_saved_equals_money_difference_plus_carried():
    t = day_run().compare.today
    assert t.saved == pytest.approx(t.baseline_cost - t.smarte_cost + t.carried)


def test_days_chain_up_to_the_total():
    cfg = DE
    rep = validate.run(cfg, date(2026, 6, 1), 4, validate.World(cfg, date(2026, 6, 1), 4))
    assert len(rep.savings) in (4, 5)
    total_money = (rep.money - rep.baseline_money)
    assert sum(x.raw_saved for x in rep.savings) == pytest.approx(total_money, abs=1e-6)
