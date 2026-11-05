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


def test_no_export_at_a_negative_exchange_price_even_if_the_tariff_pays_zero():
    t = de(6, 20, 14)
    st = HouseState.initial(DE, t)
    st.tank_c, st.ev_soc_kwh = DE.water.max_c, DE.ev.capacity_kwh
    d = Controller(DE, spot(t, -0.02)).tick(t, 4.0, 22, 1 / 12, st, plan(t))
    assert d.grid_export_kw == 0 and d.curtailed_kw > 3 and "throttled" in d.reason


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
    monkeypatch.setattr("smarte.controller.TANK_MARGIN_K", -8.0)       # sabotage: the shower breaks the minimum
    rep = validate.run(DE, date(2026, 3, 2), 2, validate.World(DE, date(2026, 3, 2), 2))
    assert rep.count("hot_water") > 0


def test_the_world_is_repeatable_and_has_extremes():
    a, b = (validate.World(DE, date(2026, 1, 1), 40) for _ in range(2))
    t = de(1, 16, 7)
    assert a.temp_real.at(t) == b.temp_real.at(t) < -8
    assert a.solar_fc.at(de(1, 20, 12)) != a.solar_real.at(de(1, 20, 12))   # forecasts are wrong
