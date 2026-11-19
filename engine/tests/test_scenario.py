from pathlib import Path

import pytest
import yaml

from smarte.clock import DemoClock
from smarte.controller import Controller
from smarte.house import HouseState, car_home, is_home, next_departure
from smarte.config import load_config
from smarte.planner import Plan
from smarte.prices import PriceBook
from smarte.runner import Runner, sun_now
from smarte.scenario import ScenarioError, check_chapters, check_schema, load_scenario
from smarte.arduino import SimulatedLink
from datetime import datetime, timedelta

ROOT = Path(__file__).resolve().parents[1]
DAY = ROOT.parent / "demo/scenarios/demo-day-de.yaml"
DE = load_config(ROOT / "config/germany.yaml")


def scenario(tmp_path, **changes):
    raw = yaml.safe_load(DAY.read_text(encoding="utf-8"))
    raw.update(changes)
    p = tmp_path / "s.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_scenario(p)


def test_water_heater_does_not_flicker_at_the_top():
    t = datetime(2026, 6, 20, 13, 30, tzinfo=DE.home.tz)
    st = HouseState.initial(DE, t)
    st.tank_c = DE.water.max_c - 0.01                    # just cooled a little: stays off
    ctl = Controller(DE, PriceBook(DE, offline=True))
    plan = Plan(made_at=t, slots=[])
    assert ctl.tick(t, 4.0, 20.0, 1 / 60, st, plan).water_kw == 0
    st.tank_c = DE.water.max_c - 1.5                     # cooled enough: takes sun again, and up to the top
    assert ctl.tick(t, 4.0, 20.0, 1 / 60, st, plan).water_kw > 0
    st.tank_c = DE.water.max_c - 0.3
    assert ctl.tick(t, 4.0, 20.0, 1 / 60, st, plan).water_kw > 0


@pytest.mark.parametrize("change", [
    {"story": ["the car charges at 10:00"]},
    {"decisions": {"washer": "11:30"}},
    {"savings": 2.19},
])
def test_outcome_fields_are_rejected_at_the_top(tmp_path, change):
    with pytest.raises(ScenarioError, match="not an input"):
        scenario(tmp_path, **change)


def test_outcome_fields_are_rejected_anywhere():
    with pytest.raises(ScenarioError, match="sun.charge_car"):
        check_schema({"sun": {"charge_car": True}})
    with pytest.raises(ScenarioError, match=r"chapters\[0\].caption"):
        check_schema({"chapters": [{"at": "10:00", "title": "x", "caption": "THE CAR CHARGES"}]})
    with pytest.raises(ScenarioError, match="not an input"):
        check_schema({"start_state": {"ev_soc": 0.4, "washer_on": True}})


@pytest.mark.parametrize("title", ["The car charges", "A cloud — everything waits", "Today you saved €3", "Washer starts"])
def test_chapter_titles_must_describe_the_world(title):
    with pytest.raises(ScenarioError, match="describe the world"):
        check_chapters([{"at": "10:00", "title": title}])


def test_unknown_machine_is_rejected(tmp_path):
    with pytest.raises(ScenarioError, match="no such machine"):
        scenario(tmp_path, loads={"Toaster": "10:00"})


def test_the_cloud_is_a_surprise_for_the_forecast():
    sc = load_scenario(DAY)
    f, t = sc.forecast(), sc.start.replace(hour=11, minute=15)
    assert f.actual_solar_kw(t) == pytest.approx(f.solar_kw(t) * 0.25)
    assert f.actual_solar_kw(t.replace(hour=12)) == f.solar_kw(t.replace(hour=12))


def test_a_cloud_is_forecast_all_day_or_from_some_time_not_both(tmp_path):
    late = {"at": "12:00", "minutes": 60, "factor": 0.2, "forecast_from": "11:00"}
    sc = scenario(tmp_path, sun={"curve": "clear_sky", "clouds": [late]})
    assert sc.clouds[0].known_from.strftime("%H:%M") == "11:00"
    with pytest.raises(ScenarioError, match="not both"):
        scenario(tmp_path, sun={"curve": "clear_sky", "clouds": [dict(late, forecast=True)]})
    with pytest.raises(ScenarioError, match="not an input"):
        scenario(tmp_path, sun={"curve": "clear_sky", "clouds": [dict(late, replan_at="11:00")]})


def test_scenario_inputs_reach_the_house():
    sc = load_scenario(DAY)
    st = HouseState.initial(sc.cfg, sc.start)
    assert st.ev_soc(sc.cfg) == pytest.approx(0.45) and st.tank_c == 48 and st.indoor_c == 20.5
    assert sc.cfg.routine.weekend.wake.hour == 7


def test_the_car_keeps_what_the_scenario_says(tmp_path):
    """`car.keep_percent`: the least the car keeps (reserve and next trip). The house never takes it lower."""
    sc = scenario(tmp_path, car={"battery_kwh": 40, "keep_percent": 20})
    ev = sc.cfg.ev
    assert (ev.capacity_kwh, ev.reserve_soc, ev.needed_soc_at_departure) == (40, 0.2, 0.2)
    assert load_scenario(DAY).cfg.ev.needed_soc_at_departure == 0.5         # the home's own setting otherwise
    with pytest.raises(ScenarioError, match="keep_percent"):
        scenario(tmp_path, car={"keep_percent": 120})
    evening = load_scenario(DAY.with_name("demo-day-de-evening.yaml"))      # the video's day uses it
    assert evening.cfg.ev.reserve_soc == 0.2 and evening.cfg.ev.capacity_kwh == 60 and evening.title == "Cloudy Saturday, grey evening"


def test_scripted_negative_hours_pay_nothing_and_only_on_that_day():
    sc = load_scenario(DAY)
    p, noon = sc.prices(), sc.start.replace(hour=13)
    assert p.sell(noon) == 0 and p.sell(noon + timedelta(days=1)) > 0
    assert p.buy(sc.start.replace(hour=19)) == pytest.approx(0.39, abs=0.005)


def test_scenario_loads_change_when_a_machine_is_loaded(tmp_path):
    sc = scenario(tmp_path, loads={"Washer": "10:45"})
    assert sc.cfg.appliance("Washer").ready.t.hour == 10


def test_outing_on_foot_leaves_the_car_home(tmp_path):
    routine = {"weekend": {"wake": "07:00", "sleep": "23:00", "leave": "13:00", "back": "16:00", "car": "home"}}
    cfg = scenario(tmp_path, routine=routine).cfg
    t = datetime(2026, 6, 20, 14, 0, tzinfo=cfg.home.tz)
    assert not is_home(cfg, t) and car_home(cfg, t)
    assert next_departure(cfg, t).weekday() == 0                  # the next real departure is Monday


def test_sun_modes():
    args = (800, 0, 1000, 6.0)                                    # raw 800 of 1000 = 80 % brightness
    assert sun_now("script", 4.0, *args)[0] == 4.0
    assert sun_now("sensor", 4.0, *args)[0] == pytest.approx(4.8)
    assert sun_now("blend", 4.0, *args)[0] == pytest.approx(3.2)
    assert sun_now("blend", 4.0, None, 0, 1000, 6.0)[0] == 4.0    # no sensor: the script alone
    assert sun_now("sensor", 4.0, None, 0, 1000, 6.0) == (4.0, "forecast (no sensor reading yet)")


def test_blend_works_with_an_inverted_sensor():
    assert sun_now("blend", 4.0, 8, 560, 8, 6.0)[0] == 4.0        # Wokwi: low = bright
    assert sun_now("blend", 4.0, 560, 560, 8, 6.0)[0] == 0.0


def test_blend_does_not_apply_the_simulated_sensor_twice():
    sc = load_scenario(DAY)
    f, p = sc.forecast(), sc.prices()
    t = sc.start.replace(hour=12)
    link = SimulatedLink(f, sc.cfg.sensor.dark_raw, sc.cfg.sensor.bright_raw, sc.cfg.solar.peak_kw, clouds=False)
    r = Runner(sc.cfg, DemoClock(sc.cfg.home.tz, t, manual=True), f, p, link, printer=lambda *a: None, sun_mode="blend")
    assert r.step().solar_kw == pytest.approx(f.actual_solar_kw(t), abs=0.01)
