from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from smarte.arduino import SimulatedLink, encode, sensor_to_kw
from smarte.clock import DemoClock
from smarte.config import load_config
from smarte.controller import Controller, Outputs
from smarte.house import HouseState, base_load
from smarte.planner import Plan, Planner
from smarte.prices import PriceBook, parse_awattar, parse_entsoe
from smarte.runner import Runner
from smarte.weather import SolarForecast, parse_open_meteo

ROOT = Path(__file__).resolve().parents[1]
DE = load_config(ROOT / "config/germany.yaml")
CA = load_config(ROOT / "config/california.yaml")


# ---------- config ----------

def test_room_schedule_loaded():
    kw, leds = base_load(DE, datetime(2026, 11, 3, 18, 30, tzinfo=DE.home.tz))
    assert leds == {1: True, 2: True, 3: False}
    assert kw == pytest.approx(0.15 + 0.3 + 0.4)


# ---------- APIs (sample responses in the real formats) ----------

def test_open_meteo_parse():
    data = {"hourly": {"time": ["2026-06-21T12:00", "2026-06-21T13:00"],
                       "global_tilted_irradiance": [0.0, 800.0],
                       "temperature_2m": [20.0, 20.0], "cloud_cover": [10, 20]}}
    solar, clouds = parse_open_meteo(data, DE)
    t = datetime(2026, 6, 21, 12, 30, tzinfo=DE.home.tz)   # value stamped 13:00 covers 12:00–13:00
    expected = 800 / 1000 * 6.0 * 0.85 * (1 - 0.004 * 15)
    assert solar.at(t) == pytest.approx(expected, abs=0.01)
    assert clouds.at(t) == 20


def test_awattar_parse_and_household_price():
    start = datetime(2026, 6, 21, 10, 0, tzinfo=timezone.utc)
    ms = lambda d: int(d.timestamp() * 1000)
    data = {"object": "list", "data": [
        {"start_timestamp": ms(start), "end_timestamp": ms(start + timedelta(hours=1)), "marketprice": 95.0, "unit": "Eur/MWh"},
        {"start_timestamp": ms(start + timedelta(hours=1)), "end_timestamp": ms(start + timedelta(hours=2)), "marketprice": -12.0, "unit": "Eur/MWh"},
    ]}
    spot = parse_awattar(data)
    pb = PriceBook(DE, offline=True)
    pb.spot = spot
    assert pb.buy(start + timedelta(minutes=30)) == pytest.approx((0.095 + 0.17) * 1.19, abs=1e-4)
    assert pb.sell(start + timedelta(minutes=30)) == pytest.approx(0.0778)
    assert pb.sell(start + timedelta(minutes=90)) == 0.0          # Solarspitzengesetz: negative hour pays nothing


ENTSOE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Publication_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-3:publicationdocument:7:3">
  <TimeSeries><Period>
    <timeInterval><start>2026-06-21T10:00Z</start><end>2026-06-21T11:00Z</end></timeInterval>
    <resolution>PT15M</resolution>
    <Point><position>1</position><price.amount>50.00</price.amount></Point>
    <Point><position>3</position><price.amount>-5.00</price.amount></Point>
  </Period></TimeSeries>
</Publication_MarketDocument>"""


def test_entsoe_parse_fills_omitted_points():
    s = parse_entsoe(ENTSOE_XML)
    t0 = datetime(2026, 6, 21, 10, 0, tzinfo=timezone.utc)
    assert [s.at(t0 + timedelta(minutes=15 * i), fallback_days=0) for i in range(4)] == [0.05, 0.05, -0.005, -0.005]


def test_california_schedule():
    pb = PriceBook(CA)
    t = lambda h: datetime(2026, 6, 21, h, 0, tzinfo=CA.home.tz)
    assert pb.buy(t(17)) == 0.52 and pb.buy(t(10)) == 0.40
    assert pb.sell(t(12)) == 0.03 and pb.sell(t(18)) == 0.08


# ---------- decisions ----------

def _plan(**kw):
    p = Plan(made_at=datetime(2026, 6, 21, 12, tzinfo=CA.home.tz), slots=[])
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def test_surplus_goes_to_car_when_keeping_beats_selling():
    st = HouseState.initial(CA)
    d = Controller(CA, PriceBook(CA)).tick(datetime(2026, 6, 21, 12, 30, tzinfo=CA.home.tz), 4.0, 0.01, st,
                                           _plan(ev_target_soc=0.9, keep_value=0.35))
    assert d.ev_charge_kw > 3 and d.grid_export_kw == 0 and d.outputs.ev_mode == "C"


def test_surplus_sold_when_car_has_enough():
    st = HouseState.initial(CA)
    d = Controller(CA, PriceBook(CA)).tick(datetime(2026, 6, 21, 12, 30, tzinfo=CA.home.tz), 4.0, 0.01, st,
                                           _plan(ev_target_soc=0.5, keep_value=0.0))
    assert d.ev_charge_kw == 0 and d.grid_export_kw > 3 and d.outputs.grid == "S"


def test_car_powers_house_in_peak_but_respects_floor():
    ctl, pb = Controller(CA, PriceBook(CA)), PriceBook(CA)
    t = datetime(2026, 6, 21, 19, 0, tzinfo=CA.home.tz)
    st = HouseState.initial(CA)
    st.ev_soc_kwh = 0.8 * CA.ev.capacity_kwh
    d = ctl.tick(t, 0.0, 0.01, st, _plan(discharge_threshold=0.44))
    assert d.ev_discharge_kw > 0 and d.grid_import_kw == pytest.approx(0, abs=1e-6)
    st.ev_soc_kwh = 0.5 * CA.ev.capacity_kwh          # = needed at departure -> must not discharge
    d = ctl.tick(t, 0.0, 0.01, st, _plan(discharge_threshold=0.44))
    assert d.ev_discharge_kw == 0 and d.outputs.grid == "B"


def test_negative_exchange_price_never_exports_in_spot_mode():
    cfg = load_config(ROOT / "config/germany.yaml")
    cfg.prices["export"]["mode"] = "spot"
    pb = PriceBook(cfg, offline=True)
    t = datetime(2026, 6, 21, 13, 0, tzinfo=cfg.home.tz)
    pb.refresh(t)
    pb.spot = parse_awattar({"data": [{"start_timestamp": int((t - timedelta(hours=1)).timestamp() * 1000),
                                       "end_timestamp": int((t + timedelta(hours=1)).timestamp() * 1000),
                                       "marketprice": -30.0}]})
    st = HouseState.initial(cfg)
    st.ev_soc_kwh = cfg.ev.capacity_kwh                 # car full
    d = Controller(cfg, pb).tick(t, 5.0, 0.01, st, _plan())
    assert d.grid_export_kw == 0 and d.curtailed_kw > 4


def test_planner_puts_washer_in_the_sun():
    fc = SolarForecast(DE, offline=True)
    pb = PriceBook(DE, offline=True)
    now = datetime(2026, 6, 21, 7, 45, tzinfo=DE.home.tz)
    fc.refresh(now); pb.refresh(now)
    st = HouseState.initial(DE)
    st.washer_state, st.washer_day = "waiting", now.date()
    plan = Planner(DE, fc, pb).plan(now, st)
    assert 9 <= plan.washer_start.hour <= 15


# ---------- Arduino protocol ----------

def test_protocol_only_sends_changes():
    a = Outputs({1: True, 2: False}, 0, 2, "C", "S")
    b = Outputs({1: True, 2: True}, 200, 2, "C", "S")
    assert encode(None, a) == ["L 1 1", "L 2 0", "M 0", "EV 2 C", "G S"]
    assert encode(a, b) == ["L 2 1", "M 200"]


def test_sensor_mapping():
    assert sensor_to_kw(40, 40, 900, 6) == 0
    assert sensor_to_kw(900, 40, 900, 6) == 6
    assert sensor_to_kw(470, 40, 900, 6) == pytest.approx(3.0)


# ---------- a whole simulated day: energy must balance ----------

@pytest.mark.parametrize("cfg_name,date", [("germany", "2026-06-21"), ("germany", "2026-11-03"),
                                          ("california", "2026-06-21")])
def test_full_day_energy_balance(cfg_name, date):
    cfg = load_config(ROOT / f"config/{cfg_name}.yaml")
    start = datetime.fromisoformat(date).replace(hour=5, tzinfo=cfg.home.tz)
    clock = DemoClock(cfg.home.tz, start, manual=True)
    fc, pb = SolarForecast(cfg, offline=True), PriceBook(cfg, offline=True)
    link = SimulatedLink(fc, cfg.sensor.dark_raw, cfg.sensor.bright_raw, cfg.solar.peak_kw)
    r = Runner(cfg, clock, fc, pb, link, printer=lambda *_: None)
    r.refresh_data(start, force=True)
    for _ in range(24 * 60):
        r.step()
        clock.advance(60)
    e = r.state.energy
    supply = e["solar"] + e["bought"] + e["ev_out"]
    demand = e["house"] + e["sold"] + e["ev_in"]
    assert supply == pytest.approx(demand, abs=0.01)   # every kWh is accounted for
    assert r.state.washer_state == "done"
    soc_floor = max(cfg.ev.reserve_soc, cfg.ev.needed_soc_at_departure) - 0.02
    assert soc_floor <= r.state.ev_soc(cfg) <= 1.0
