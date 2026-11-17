"""Promises found broken by the year validation, plus the short validation itself."""
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from smarte.config import load_config
from smarte.controller import Controller
from smarte.house import HouseState, backup_needed, water_draws, people
from smarte.planner import Plan
from smarte.prices import PriceBook
from smarte.series import Step, StepSeries
from smarte import validate

ROOT = Path(__file__).resolve().parents[1]
DE = load_config(ROOT / "config/germany.yaml")
CA = load_config(ROOT / "config/california.yaml")
TZ = DE.home.tz


def de(m, d, h, mi=0):
    return datetime(2026, m, d, h, mi, tzinfo=TZ)


def plan(t, **kw):
    p = Plan(made_at=t, slots=[])
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def spot(t, value):
    pb = PriceBook(DE, offline=True)
    pb.spot = StepSeries([Step(t - timedelta(hours=1), t + timedelta(hours=1), value)])
    return pb


def test_small_leftover_is_not_lost():
    t = de(6, 20, 14)
    st = HouseState.initial(DE, t)
    st.tank_c, st.ev_soc_kwh = DE.water.max_c, DE.ev.capacity_kwh
    d = Controller(DE, spot(t, 0.05)).tick(t, DE.always_on_kw + 0.02, 22, 1 / 12, st, plan(t))
    assert d.grid_export_kw == pytest.approx(0.02)
    assert d.outputs.grid == "O"                         # too little to light the LED


def full_house_tick(cfg, t, exchange):
    st = HouseState.initial(cfg, t)
    st.tank_c, st.ev_soc_kwh = cfg.water.max_c, cfg.ev.capacity_kwh
    pb = PriceBook(cfg, offline=True)
    pb.spot = StepSeries([Step(t - timedelta(hours=1), t + timedelta(hours=1), exchange)])
    return Controller(cfg, pb).tick(t, 4.0, 22, 1 / 12, st, plan(t))


def test_eeg_keeps_exporting_at_a_negative_exchange_price():
    d = full_house_tick(DE, de(6, 20, 14), -0.02)
    assert d.sell == 0 and d.grid_export_kw > 3 and d.curtailed_kw == 0


def test_grid_friendly_flag_throttles_at_a_negative_exchange_price():
    cfg = load_config(ROOT / "config/germany.yaml", {"prices": {"export": {"grid_friendly_curtailment": True}}})
    d = full_house_tick(cfg, de(6, 20, 14), -0.02)
    assert d.grid_export_kw == 0 and d.curtailed_kw > 3 and "throttled" in d.reason


def test_spot_mode_never_exports_when_it_costs_money():
    cfg = load_config(ROOT / "config/germany.yaml", {"prices": {"export": {"mode": "spot"}}})
    d = full_house_tick(cfg, de(6, 20, 14), -0.02)
    assert d.sell < 0 and d.grid_export_kw == 0 and d.curtailed_kw > 3


def test_tank_is_ready_for_the_shower_even_in_an_expensive_hour():
    t = de(3, 3, 6, 0)                                   # 45 min before the 2.5 kWh morning shower
    st = HouseState.initial(DE, t)
    st.tank_c = 52
    d = Controller(DE, PriceBook(DE, offline=True)).tick(t, 0.0, 5, 1 / 12, st, plan(t, expensive_price=0.0))
    assert d.water_kw == DE.water.kw


def test_a_shower_from_a_ready_tank_stays_above_the_minimum():
    t = de(3, 3, 5, 0)
    st = HouseState.initial(DE, t)
    st.tank_c = 50
    ctl = Controller(DE, PriceBook(DE, offline=True))
    p = plan(t, expensive_price=0.0)
    while t < de(3, 3, 6, 50):
        d = ctl.tick(t, 0.0, 5, 1 / 12, st, p)
        t += timedelta(minutes=5)
    assert d.tank_c >= DE.water.min_c


def test_car_gets_a_last_call_before_it_leaves():
    t = de(3, 3, 7, 25)                                  # leaves 07:45
    st = HouseState.initial(DE, t)
    st.ev_soc_kwh = 0.49 * DE.ev.capacity_kwh
    d = Controller(DE, PriceBook(DE, offline=True)).tick(t, 0.0, 5, 1 / 12, st, plan(t))
    assert d.ev_charge_kw > 0
    assert st.ev_soc(DE) == pytest.approx(0.50)          # only what the trip needs


def test_last_call_tops_up_even_a_tiny_shortfall():
    t = de(3, 3, 7, 40)                                  # leaves 07:45
    st = HouseState.initial(DE, t)
    st.ev_soc_kwh = 0.5 * DE.ev.capacity_kwh - 0.002     # would be below 0.05 kW, normally ignored
    Controller(DE, PriceBook(DE, offline=True)).tick(t, 0.0, 5, 1 / 12, st, plan(t))
    assert st.ev_soc(DE) == pytest.approx(0.50, abs=1e-9)


def test_backup_heater_only_when_the_heat_pump_is_not_enough():
    assert backup_needed(DE, 19.5, 2.0, 20.3) == 0
    assert backup_needed(DE, 19.5, -14.0, 20.3) > 0
    assert backup_needed(CA, 19.5, -14.0, 20.3) == 0                  # California has none


def test_backup_heater_adds_only_what_is_missing_when_there_is_time():
    assert backup_needed(DE, 17.0, -5.0, 20.3, hours_left=8) < backup_needed(DE, 17.0, -5.0, 20.3, hours_left=1)


def test_backup_heater_warms_the_house_and_counts_as_load():
    t = de(1, 15, 19)
    st = HouseState.initial(DE, t)
    st.indoor_c = 19.0
    d = Controller(DE, PriceBook(DE, offline=True)).tick(t, 0.0, -14.0, 1 / 12, st, plan(t))
    assert d.climate_kw > DE.climate.max_kw and "backup" in d.devices["Heat pump"]
    assert st.energy["backup"] > 0 and d.indoor_c > 19.0


@pytest.mark.parametrize("name", ["germany", "california"])
def test_four_representative_weeks_keep_every_promise(name):
    cfg = load_config(ROOT / f"config/{name}.yaml")
    for rep in validate.run_weeks(cfg):
        assert rep.ok, rep.text(5)


def test_the_validator_catches_a_broken_promise(monkeypatch):
    monkeypatch.setattr("smarte.house.TANK_MARGIN_K", -8.0)       # sabotage: the shower breaks the minimum
    rep = validate.run(DE, date(2026, 3, 2), 2, validate.World(DE, date(2026, 3, 2), 2))
    assert rep.count("hot_water") > 0


def test_the_world_is_repeatable_and_has_extremes():
    a, b = (validate.World(DE, date(2026, 1, 1), 40) for _ in range(2))
    t = de(1, 16, 7)
    assert a.temp_real.at(t) == b.temp_real.at(t) < -8
    assert a.solar_fc.at(de(1, 20, 12)) != a.solar_real.at(de(1, 20, 12))   # forecasts are wrong


def test_machine_days_are_parsed():
    from smarte.config import parse_days
    assert parse_days("daily") == frozenset(range(7)) and parse_days(None) == frozenset(range(7))
    assert parse_days(["Mon", "Wed", "Sat"]) == {0, 2, 5}
    with pytest.raises(ValueError, match="unknown day"):
        parse_days(["Funday"])


def test_washer_is_only_loaded_on_its_days_and_the_dryer_follows():
    from smarte.house import update_jobs
    tue, wed = de(11, 3, 12), de(11, 4, 12)
    st = HouseState.initial(DE, tue)
    update_jobs(DE, st, tue)
    assert "Washer" not in st.jobs and "Dishwasher" not in st.jobs      # dishwasher is loaded in the evening
    update_jobs(DE, st, wed)
    assert st.jobs["Washer"].cycle == wed.date() and "Dryer" not in st.jobs


def test_planner_plans_no_wash_on_an_off_day():
    from smarte.planner import Planner
    from smarte.weather import SolarForecast
    t = de(11, 3, 6)                                                    # a Tuesday
    f, p = SolarForecast(DE, offline=True), PriceBook(DE, offline=True)
    f.refresh(t), p.refresh(t)
    assert "Washer" not in Planner(DE, f, p).plan(t, HouseState.initial(DE, t)).jobs


def test_year_has_the_right_number_of_washes():
    washes = []
    rep = validate.run(DE, date(2026, 3, 2), 7, validate.World(DE, date(2026, 3, 2), 7),
                       on_tick=lambda d, r: [washes.append(e) for e in d.events if e == "Washer started" or e.startswith("Washer started")])
    assert len(washes) == 3


def water_plan(cfg, t, tank, solar=0.0, prices=None):
    from smarte.planner import Planner
    from smarte.weather import SolarForecast
    f, p = SolarForecast(cfg, offline=True), PriceBook(cfg, offline=True)
    f.refresh(t), p.refresh(t)
    if prices:
        p.spot = StepSeries([Step(t + timedelta(hours=h), t + timedelta(hours=h + 1), v) for h, v in enumerate(prices)])
    f.solar = StepSeries([Step(t - timedelta(hours=1), t + timedelta(days=3), solar)])
    st = HouseState.initial(cfg, t)
    st.tank_c = tank
    return Planner(cfg, f, p).plan(t, st)


def test_planner_heats_water_in_the_cheapest_night_hours():
    t = de(1, 13, 22)                                    # the next shower is 06:45
    prices = [0.20, 0.20, 0.20, 0.20, 0.05, 0.05, 0.20, 0.20, 0.30]   # cheap 02:00-04:00
    p = water_plan(DE, t, 48, prices=prices)
    assert p.water_slots and all(2 <= s.hour < 4 for s in p.water_slots)


def test_planner_counts_on_spare_sun_before_buying():
    t = de(6, 24, 8)                                     # the next shower is 21:00
    assert water_plan(DE, t, 48, solar=4.0).water_slots == set()
    assert water_plan(DE, t, 48, solar=0.0).water_slots


def test_full_tank_needs_no_plan():
    assert water_plan(DE, de(1, 13, 22), DE.water.max_c).water_slots == set()


def test_california_heats_before_the_peak_not_in_it():
    t = datetime(2026, 1, 14, 8, 0, tzinfo=CA.home.tz)   # 21:00 shower, peak 16:00-21:00
    p = water_plan(CA, t, 46)
    assert p.water_slots and all(s.hour < 15 for s in p.water_slots)


def test_controller_follows_the_water_plan():
    from smarte.planner import floor_slot
    t = de(1, 14, 3)
    st = HouseState.initial(DE, t)
    st.tank_c = 50
    ctl = Controller(DE, PriceBook(DE, offline=True))
    assert ctl.tick(t, 0.0, 5, 1 / 12, st, plan(t, water_slots={floor_slot(t)})).water_kw == DE.water.kw
    assert ctl.tick(t, 0.0, 5, 1 / 12, st, plan(t, cheap_price=-1)).water_kw == 0


def test_water_plan_never_picks_an_expensive_hour():
    t = de(1, 14, 8)
    p = water_plan(DE, t, 48)
    assert p.water_slots
    buy = {s.start: s.buy for s in p.slots}
    assert all(buy[s] < p.expensive_price for s in p.water_slots)
