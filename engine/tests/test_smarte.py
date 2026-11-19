import json
import re
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from smarte import __main__ as cli
from smarte.arduino import SimulatedLink, calibration_range, encode, sensor_to_kw
from smarte.clock import DemoClock, RealClock
from smarte.config import load_config
from smarte.controller import Controller, Outputs
from smarte.dashboard import apply_control
from smarte.house import (HouseState, Job, People, can_start, car_events, comfort_band, fixed_loads, is_home,
                          update_jobs)
from smarte.planner import Plan, Planner
from smarte.prices import PriceBook, parse_awattar, parse_entsoe
from smarte.runner import Runner
from smarte.weather import SolarForecast, parse_open_meteo

ROOT = Path(__file__).resolve().parents[1]     # engine/
REPO = ROOT.parent
DE = load_config(ROOT / "config/germany.yaml")
CA = load_config(ROOT / "config/california.yaml")
TZ = DE.home.tz


def de(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=TZ)


def fixture(name):
    return json.loads((ROOT / "tests/fixtures" / name).read_text(encoding="utf-8"))


# ---------- real API responses ----------

def test_real_open_meteo_forecast_response():
    solar, clouds, temps = parse_open_meteo(fixture("open_meteo_forecast_potsdam.json"), DE)
    assert len(solar) == len(clouds) == 48 and len(temps) == 48
    assert solar.at(de(2026, 11, 5, 3)) == 0                                # night
    assert 1 < solar.at(de(2026, 11, 5, 11, 30)) < DE.solar.peak_kw         # a sunny November noon
    assert -20 < temps.at(de(2026, 11, 5, 12)) < 25


def test_open_meteo_stamps_use_the_offset_of_the_response():
    data = fixture("open_meteo_archive_2026-06-20_requested_in_november.json")
    assert data["utc_offset_seconds"] == 3600                               # Berlin is +2 in June
    solar, _, _ = parse_open_meteo(data, DE)
    first_light = next(s for s in solar.steps if s.value > 0)
    assert first_light.start.astimezone(TZ) == de(2026, 6, 20, 5)           # sunrise there is ~04:45 summer time
    assert solar.at(de(2026, 6, 20, 4, 30)) == 0


def test_real_awattar_response():
    spot = parse_awattar(fixture("awattar_marketdata.json"))
    assert len(spot) == 48
    assert spot.at(de(2026, 11, 5, 18)) == pytest.approx(0.32299, abs=0.2)  # Eur/MWh became €/kWh
    assert all(a.end == b.start for a, b in zip(spot.steps, spot.steps[1:]))


# ---------- routine / who is home ----------

def test_routine_weekday_vs_weekend():
    assert not is_home(DE, de(2026, 11, 3, 12))        # Tuesday noon: at work
    assert is_home(DE, de(2026, 11, 3, 19))
    assert is_home(DE, de(2026, 11, 7, 12))            # Saturday: home


def test_lights_only_when_home_awake_and_dark():
    home = People(True, True, None)
    kw, leds, _ = fixed_loads(DE, de(2026, 11, 3, 19, 45), home)          # dark evening
    assert all(leds.values())
    _, leds, _ = fixed_loads(DE, de(2026, 6, 20, 15), home)               # bright afternoon
    assert not any(leds.values())
    _, leds, _ = fixed_loads(DE, de(2026, 11, 3, 19, 45), People(False, True, None))  # nobody home
    assert not any(leds.values())


def test_cooking_is_a_load_that_cannot_move():
    kw, _, cooking = fixed_loads(DE, de(2026, 11, 3, 18, 45), People(True, True, None))
    assert cooking and kw >= DE.cooking_kw


def test_comfort_band_is_wider_when_away():
    away = comfort_band(DE, de(2026, 11, 3, 11), People(False, True, de(2026, 11, 3, 17, 30)))
    home = comfort_band(DE, de(2026, 11, 3, 19), People(True, True, None))
    assert away.lo < home.lo and away.label == "away"
    soon = comfort_band(DE, de(2026, 11, 3, 16), People(False, True, de(2026, 11, 3, 17, 30)))
    assert soon.label == "getting ready for you"


# ---------- machines ----------

def test_dryer_needs_someone_home_and_respects_quiet_hours():
    dryer = DE.appliance("Dryer")
    assert not can_start(DE, dryer, de(2026, 11, 3, 12), People(False, True, None))[0]
    assert can_start(DE, dryer, de(2026, 11, 3, 19), People(True, True, None))[0]
    assert not can_start(DE, dryer, de(2026, 11, 3, 23), People(True, False, None))[0]


def test_dryer_job_appears_after_washer_finishes():
    st = HouseState.initial(DE, de(2026, 11, 4, 7))
    update_jobs(DE, st, de(2026, 11, 4, 8))
    w = st.jobs["Washer"]
    w.state, w.start, w.end = "running", de(2026, 11, 4, 9), de(2026, 11, 4, 10, 30)
    update_jobs(DE, st, de(2026, 11, 4, 10, 31))
    assert st.jobs["Washer"].state == "done" and st.jobs["Dryer"].state == "waiting"


def test_planner_puts_dryer_after_people_are_back_on_a_workday():
    fc, pb = SolarForecast(DE, offline=True), PriceBook(DE, offline=True)
    now = de(2026, 6, 24, 8)
    fc.refresh(now); pb.refresh(now)
    st = HouseState.initial(DE, now)
    update_jobs(DE, st, now)
    plan = Planner(DE, fc, pb).plan(now, st)
    assert 9 <= plan.jobs["Washer"].start.hour <= 15          # timer: runs in the sun while everyone is out
    assert plan.jobs["Dryer"].start >= de(2026, 6, 24, 17, 30)  # manual: only when someone is back


# ---------- car ----------

def test_car_leaves_and_comes_back_emptier():
    st = HouseState.initial(DE, de(2026, 11, 3, 7))
    soc = st.ev_soc_kwh
    car_events(DE, st, de(2026, 11, 3, 8))
    assert not st.car_home
    car_events(DE, st, de(2026, 11, 3, 18))
    assert st.car_home and st.ev_soc_kwh == pytest.approx(soc - DE.ev.trip_kwh)


# ---------- APIs (sample responses in the real formats) ----------

def test_open_meteo_parse():
    data = {"hourly": {"time": ["2026-06-21T12:00", "2026-06-21T13:00"],
                       "global_tilted_irradiance": [0.0, 800.0],
                       "temperature_2m": [20.0, 21.0], "cloud_cover": [10, 20]}}
    solar, clouds, temps = parse_open_meteo(data, DE)
    t = de(2026, 6, 21, 12, 30)
    assert solar.at(t) == pytest.approx(800 / 1000 * 6.0 * 0.85 * (1 - 0.004 * 16), abs=0.01)
    assert temps.at(de(2026, 6, 21, 13, 10)) == 21.0


def test_awattar_parse_and_household_price():
    start = datetime(2026, 6, 21, 10, 0, tzinfo=timezone.utc)
    ms = lambda d: int(d.timestamp() * 1000)
    data = {"data": [
        {"start_timestamp": ms(start), "end_timestamp": ms(start + timedelta(hours=1)), "marketprice": 95.0},
        {"start_timestamp": ms(start + timedelta(hours=1)), "end_timestamp": ms(start + timedelta(hours=2)), "marketprice": -12.0},
    ]}
    pb = PriceBook(DE, offline=True)
    pb.spot = parse_awattar(data)
    assert pb.buy(start + timedelta(minutes=30)) == pytest.approx((0.095 + 0.17) * 1.19, abs=1e-4)
    assert pb.sell(start + timedelta(minutes=30)) == pytest.approx(0.0778)
    assert pb.sell(start + timedelta(minutes=90)) == 0.0          # Solarspitzengesetz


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

def _plan(t, **kw):
    p = Plan(made_at=t, slots=[])
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def test_surplus_goes_to_car_when_keeping_beats_selling():
    t = datetime(2026, 6, 20, 13, 30, tzinfo=CA.home.tz)            # Saturday: car home
    st = HouseState.initial(CA, t)
    st.tank_c = CA.water.max_c                                       # boiler already full
    d = Controller(CA, PriceBook(CA)).tick(t, 4.0, 20.0, 0.01, st, _plan(t, ev_target_soc=0.9, keep_value=0.35))
    assert d.ev_charge_kw > 3 and d.grid_export_kw == 0 and d.outputs.ev_mode == "C"


def test_spare_sun_first_heats_the_water_tank():
    t = datetime(2026, 6, 20, 13, 30, tzinfo=CA.home.tz)
    st = HouseState.initial(CA, t)
    st.tank_c = 50
    d = Controller(CA, PriceBook(CA)).tick(t, 4.0, 20.0, 0.01, st, _plan(t, ev_target_soc=0.9, keep_value=0.35))
    assert d.water_kw == pytest.approx(CA.water.kw) and "hot water" in d.devices["Water heater"]


def test_heat_pump_never_lets_the_house_get_too_cold_even_when_expensive():
    t = de(2026, 11, 3, 19)
    st = HouseState.initial(DE, t)
    st.indoor_c = 19.0                                               # below the comfort band
    d = Controller(DE, PriceBook(DE, offline=True)).tick(t, 0.0, 2.0, 0.01, st, _plan(t, expensive_price=0.0))
    assert d.climate_kw > 0 and "at least" in d.devices["Heat pump"]


def test_heat_pump_rests_in_expensive_hour_when_warm_enough():
    t = de(2026, 11, 3, 19)
    st = HouseState.initial(DE, t)
    st.indoor_c = 20.6
    d = Controller(DE, PriceBook(DE, offline=True)).tick(t, 0.0, 2.0, 0.01, st, _plan(t, expensive_price=0.0))
    assert d.climate_kw == 0 and "expensive" in d.devices["Heat pump"]


def test_car_powers_house_in_peak_but_respects_departure_level():
    t = datetime(2026, 6, 20, 19, 0, tzinfo=CA.home.tz)
    ctl = Controller(CA, PriceBook(CA))
    st = HouseState.initial(CA, t)
    st.ev_soc_kwh = 0.8 * CA.ev.capacity_kwh
    d = ctl.tick(t, 0.0, 20.0, 0.01, st, _plan(t, discharge_threshold=0.44))
    assert d.ev_discharge_kw > 0
    st.ev_soc_kwh = 0.5 * CA.ev.capacity_kwh
    d = ctl.tick(t, 0.0, 20.0, 0.01, st, _plan(t, discharge_threshold=0.44))
    assert d.ev_discharge_kw == 0 and d.outputs.grid == "B"


def test_negative_exchange_price_never_exports_in_spot_mode():
    cfg = load_config(ROOT / "config/germany.yaml")
    cfg.prices["export"]["mode"] = "spot"
    t = datetime(2026, 6, 20, 13, 0, tzinfo=cfg.home.tz)
    pb = PriceBook(cfg, offline=True)
    pb.spot = parse_awattar({"data": [{"start_timestamp": int((t - timedelta(hours=1)).timestamp() * 1000),
                                       "end_timestamp": int((t + timedelta(hours=1)).timestamp() * 1000),
                                       "marketprice": -30.0}]})
    st = HouseState.initial(cfg, t)
    st.ev_soc_kwh, st.tank_c = cfg.ev.capacity_kwh, cfg.water.max_c        # car and boiler full
    d = Controller(cfg, pb).tick(t, 5.0, 20.0, 0.01, st, _plan(t))
    assert d.grid_export_kw == 0 and d.curtailed_kw > 2   # (13:00 = lunch: 2 kW cooking)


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
    assert sensor_to_kw(100, 1000, 100, 6) == 6          # inverted sensor (e.g. Wokwi module): low = bright


# ---------- whole simulated days ----------

@pytest.mark.parametrize("cfg_name,date", [("germany", "2026-11-04"), ("germany", "2026-06-20"),
                                          ("germany", "2026-01-14"), ("california", "2026-08-12")])
def test_full_day(cfg_name, date):
    cfg = load_config(ROOT / f"config/{cfg_name}.yaml")
    start = datetime.fromisoformat(date).replace(hour=5, tzinfo=cfg.home.tz)
    clock = DemoClock(cfg.home.tz, start, manual=True)
    fc, pb = SolarForecast(cfg, offline=True), PriceBook(cfg, offline=True)
    r = Runner(cfg, clock, fc, pb, SimulatedLink(fc, cfg.sensor.dark_raw, cfg.sensor.bright_raw, cfg.solar.peak_kw),
               printer=lambda *_: None)
    r.refresh_data(start, force=True)
    coldest_home = 99.0
    for _ in range(24 * 60):
        d = r.step()
        if d.home and d.awake and d.time.hour >= 7:
            coldest_home = min(coldest_home, d.indoor_c)
        clock.advance(60)
    e = r.state.energy
    assert e["solar"] + e["bought"] + e["ev_out"] == pytest.approx(e["house"] + e["sold"] + e["ev_in"], abs=0.01)
    assert all(r.state.jobs[a.name].state == "done" for a in cfg.appliances if a.name != "Dishwasher")
    assert coldest_home >= cfg.climate.heat_to - cfg.climate.tolerance - 0.3      # comfort kept
    assert r.state.tank_c >= cfg.water.min_c - 3


def test_calibration_works_for_both_sensor_directions():
    assert calibration_range([300, 40, 200, 900, 500]) == (40, 900)      # normal: dark reads low
    assert calibration_range([250, 1016, 500, 8, 100]) == (1016, 8)      # Wokwi module: dark reads high


def test_wokwi_config_only_changes_the_sensor():
    cfg = load_config(ROOT / "config/wokwi.yaml")
    assert cfg.sensor.dark_raw > cfg.sensor.bright_raw                   # low = bright in Wokwi
    assert cfg.home == DE.home and cfg.solar == DE.solar and cfg.ev == DE.ev
    assert sensor_to_kw(cfg.sensor.bright_raw, cfg.sensor.dark_raw, cfg.sensor.bright_raw, 6) == 6


def test_wokwi_diagram_matches_the_sketch_pins():
    sketch = (REPO / "demo/arduino/smarte_house/smarte_house.ino").read_text(encoding="utf-8")

    def pins(name):
        body = re.search(name + r"\[\]\s*=\s*\{(.*?)\}", sketch).group(1)
        return [p.strip() for p in body.split(",")]

    def pin(name):
        return re.search(name + r"\s*=\s*(\w+);", sketch).group(1)

    leds = dict(zip(["living", "kitchen", "office", "heatpump", "water", "dryer", "dishwasher", "home"],
                    pins("ROOM_LED_PINS")))
    wanted = {"heatpump": leds["heatpump"], "water": leds["water"], "sell": pin("GRID_SELL_PIN"),
              "washer": pin("MOTOR_PIN")}             # the simulator shows a reduced house

    d = json.loads((REPO / "demo/wokwi/diagram.json").read_text(encoding="utf-8"))
    ids = [p["id"] for p in d["parts"]]
    assert len(ids) == len(set(ids))
    wires = {frozenset(c[:2]) for c in d["connections"]}
    assert all(end.split(":")[0] in ids for w in wires for end in w)
    for name, arduino_pin in wanted.items():
        assert frozenset({f"uno:{arduino_pin}", f"r_{name}:2"}) in wires, name
        assert frozenset({f"r_{name}:1", f"led_{name}:A"}) in wires, name
    assert frozenset({"sun:AO", f"uno:{pin('SENSOR_PIN')}"}) in wires

    # every LED's cathode reaches ground through the chain of cathodes
    grounded, changed = {e for w in wires for e in w if e.startswith("uno:GND")}, True
    while changed:
        changed = False
        for w in wires:
            if len(w & grounded) == 1:
                grounded |= w
                changed = True
    assert all(f"led_{name}:C" in grounded for name in wanted)



def test_a_direct_light_becomes_full_sun_on_either_kind_of_sensor():
    from smarte.arduino import SunLearner, sensor_light
    from smarte.config import Sensor
    # (covered, room light), a lamp on it: the real board (higher = brighter) and the same sensor wired the other way
    for sensor, lamp, room in ((Sensor(550, 918), 985, 918), (Sensor(473, 105), 38, 105)):
        learner = SunLearner()
        assert not any(learner.see(room + d, sensor) for d in (0, 2, -2, 1, 0, -1))          # room light flickers a little
        assert not learner.see(lamp, sensor) and not learner.see(room, sensor)               # a spike
        seen = [learner.see(r, sensor) for r in (lamp, lamp + 3, lamp - 3, lamp)]
        assert seen == [False, False, False, True]
        assert abs(sensor.sun_raw - lamp) <= 3
        assert sensor_light(lamp, sensor, direct=True) > 0.9 and 0.2 < sensor_light(room, sensor, direct=True) < 0.4
        assert sensor_light(sensor.dark_raw, sensor, direct=True) == 0
        assert sensor_light(room, sensor) == 1.0                                              # scripted days: unchanged


def test_calibration_takes_its_direction_from_the_covered_step():
    """What `smarte hwtest` measures: left alone, covered, a phone light on it. The old way (the extreme reached first
    is "dark") stored the real board upside down: dark 998, bright 921."""
    from smarte.arduino import three_point_calibration
    room, covered, lit = [918, 919, 917, 918], [858, 638, 599, 557, 550, 546, 558], [929, 965, 982, 985, 989, 983]
    assert three_point_calibration(room, covered, lit) == {"dark_raw": 546, "bright_raw": 918, "sun_raw": 985}
    assert three_point_calibration(room, covered, []) == {"dark_raw": 546, "bright_raw": 918}
    assert three_point_calibration(room, covered, [600, 700]) == {"dark_raw": 546, "bright_raw": 918}    # no light came
    flipped = three_point_calibration([105, 104, 106], [300, 473, 470], [60, 40, 38, 39])    # wired the other way round
    assert flipped == {"dark_raw": 473, "bright_raw": 105, "sun_raw": 39}
    with pytest.raises(ValueError, match="barely changed"):
        three_point_calibration(room, [915, 920, 912], lit)



@pytest.mark.parametrize("values, expected", [([250, 250, 250], "barely changed"), ([1000, 500, 10], "dark_raw: 1000")])
def test_calibrate_only_suggests_values_if_the_sensor_moved(monkeypatch, capsys, values, expected):
    readings = iter(values * 1000)
    link = SimpleNamespace(read_sensor=lambda now: next(readings), close=lambda: None)
    monkeypatch.setattr(cli, "SerialLink", lambda port: link)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    ticks = iter(range(10 ** 6))
    monkeypatch.setattr(cli.time, "time", lambda: next(ticks) * 0.1)
    cli.cmd_calibrate(SimpleNamespace(port="x", seconds=1))
    assert expected in capsys.readouterr().out


def admin_runner():
    cfg = load_config(ROOT / "config/germany.yaml")
    start = datetime(2026, 11, 3, 10, 0, tzinfo=cfg.home.tz)
    clock = DemoClock(cfg.home.tz, start, manual=True)
    fc, pb = SolarForecast(cfg, offline=True), PriceBook(cfg, offline=True)
    link = SimulatedLink(fc, cfg.sensor.dark_raw, cfg.sensor.bright_raw, cfg.solar.peak_kw)
    r = Runner(cfg, clock, fc, pb, link, tick_real_s=0)
    r.print = lambda *a: None
    r.refresh_data(start, force=True)
    return r, clock, start


def test_admin_price_counts_for_the_next_hours_only():
    r, clock, start = admin_runner()
    normal_later = r.prices.buy(start + timedelta(hours=6))
    apply_control(r, "buy", "0.9")
    apply_control(r, "sell", "-0.05")
    d = r.step()
    assert (d.buy, d.sell) == (0.9, -0.05)
    assert r.prices.buy(start + timedelta(hours=2)) == 0.9
    assert r.prices.buy(start + timedelta(hours=6)) == normal_later
    assert d.buy >= r.plan.expensive_price                     # the planner sees an expensive hour ...
    assert r.plan.cheap_price < r.plan.expensive_price         # ... and can still tell hours apart
    clock.advance(4 * 3600)
    assert r.step().buy == 0.9                                 # holds until it is set back to auto
    apply_control(r, "reset", "auto")
    assert r.prices.buy_override is None and r.sun_override is None


def test_admin_rejects_unknown_controls_and_bad_values():
    r, _, _ = admin_runner()
    with pytest.raises(KeyError):
        apply_control(r, "moon", "1")
    with pytest.raises(ValueError):
        apply_control(r, "buy", "lots")


def test_time_controls_need_the_demo_clock():
    r, _, _ = admin_runner()
    r.clock = RealClock(r.cfg.home.tz)
    with pytest.raises(ValueError):
        apply_control(r, "jump", "12:00")


def test_pausing_stops_the_clock():
    cfg = DE
    start = datetime(2026, 11, 3, 10, 0, tzinfo=cfg.home.tz)
    clock = DemoClock(cfg.home.tz, start)
    clock.set_speed(0)
    first = clock.now()
    assert clock.now() == first and first >= start
    clock.set_speed(480)
    assert clock.speed == 480


def test_jumping_in_time_does_not_age_the_house():
    r, clock, start = admin_runner()
    r.step()
    clock.advance(60)
    before = r.step()
    inside, money = before.indoor_c, r.state.money
    apply_control(r, "jump", "07:00")                          # 10:01 -> tomorrow 07:00
    assert clock.now() == start.replace(hour=7) + timedelta(days=1)
    d = r.step()
    assert d.indoor_c == pytest.approx(inside, abs=0.01)
    assert r.state.money == pytest.approx(money, abs=0.01)
    assert r.last == clock.now()
