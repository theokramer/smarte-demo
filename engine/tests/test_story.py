"""Stories for the Director, Today items for the app, the rehearsal and replaying a real past day."""
import dataclasses
import json
import re
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from smarte.arduino import SimulatedLink
from smarte.clock import DemoClock
from smarte.config import load_config
from smarte.dashboard import snapshot
from smarte.house import HouseState, update_jobs
from smarte.planner import Planner
from smarte.prices import PriceBook
from smarte.rehearse import EXPECTED, rehearse
from smarte.runner import Runner
from smarte.scenario import load_scenario
from smarte.story import StoryTeller
from smarte.today import today_items, morning_text
from smarte.weather import SolarForecast

ROOT = Path(__file__).resolve().parents[1]
DAY = ROOT.parent / "demo/scenarios/demo-day-de.yaml"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def demo_day():
    return rehearse(str(DAY))


def _at(stories, kind):
    return [s for s in stories if s.kind == kind]


def test_demo_day_tells_every_story_in_the_spec(demo_day):
    assert demo_day.missing == [], demo_day.missing
    assert set(EXPECTED) <= {s.kind for s in demo_day.stories}


def test_demo_day_stories_happen_when_the_world_says(demo_day):
    st = demo_day.stories
    hm = lambda s: s.t.strftime("%H:%M")
    cloud = _at(st, "cloud")
    assert cloud and "11:00" <= hm(cloud[0]) < "11:30"
    assert _at(st, "water_sun")[0].t < _at(st, "car_sun")[0].t          # water first, then the car
    home = _at(st, "home")
    assert [hm(s) for s in home] == ["16:00"]
    assert "DRYER" in home[0].caption and home[0].push == "start_now"
    assert "12:00" <= hm(_at(st, "negative")[0]) < "15:00"
    assert hm(_at(st, "car_powers")[0]) >= "18:00"
    end = _at(st, "end_of_day")
    assert len(end) == 1 and hm(end[0]) == "22:00" and end[0].cause["value"] > 0


def test_no_story_is_told_twice_in_a_row(demo_day):
    kinds = [s.kind for s in demo_day.stories if s.kind != "machine_start"]
    assert all(a != b for a, b in zip(kinds, kinds[1:]))
    assert len(_at(demo_day.stories, "car_powers")) == 1                # no repeat later the same evening


def test_story_numbers_come_from_the_decision(demo_day):
    for s in demo_day.stories:
        assert s.caption.isupper() or s.kind == "end_of_day" or "°C" in s.caption
        assert s.detail
        if s.kind == "car_sun":
            assert re.search(r"\d\.\d kW from the roof", s.detail)


def _runner():
    sc = load_scenario(DAY)
    fc, pb = sc.forecast(), sc.prices()
    clock = DemoClock(sc.cfg.home.tz, sc.start, manual=True)
    link = SimulatedLink(fc, 40, 900, sc.cfg.solar.peak_kw, clouds=False)
    r = Runner(sc.cfg, clock, fc, pb, link, tick_real_s=0, printer=lambda s: None, sun_mode="script")
    r.refresh_data(sc.start, force=True)
    return r, clock


def test_a_short_blip_is_not_a_story():
    """The car charges for 5 minutes only: under the 10-minute rule nothing is told."""
    r, clock = _runner()
    d = r.step()
    teller, out = StoryTeller(r.cfg), []
    for i in range(30):
        t = d.time + timedelta(minutes=i)
        charging = 10 <= i < 15
        codes = dict(d.codes, car="sun" if charging else "idle", water="off", climate="off")
        x = dataclasses.replace(d, time=t, codes=codes, sell=0.078, ev_charge_kw=2.0 if charging else 0.0,
                                grid_import_kw=0.0, started={})
        out += teller.feed(x, r.plan)
    assert not [s for s in out if s.kind == "car_sun"]
    for i in range(30, 50):                                             # now it lasts
        x = dataclasses.replace(d, time=d.time + timedelta(minutes=i), sell=0.078, ev_charge_kw=2.0,
                                grid_import_kw=0.0, codes=dict(d.codes, car="sun", water="off", climate="off"),
                                started={})
        out += teller.feed(x, r.plan)
    told = [s for s in out if s.kind == "car_sun"]
    assert len(told) == 1 and told[0].t == d.time + timedelta(minutes=40)


def test_dashboard_carries_stories_and_today_items():
    r, clock = _runner()
    for _ in range(150):                                                 # 05:30 -> 08:00
        r.step()
        clock.advance(60)
    s = snapshot(r)
    assert s["stories"] and s["stories"][0]["caption"]
    assert json.dumps(s)                                                 # all of it is plain JSON
    assert any(i["id"] == "job-washer" for i in s["today"])


# ----- Today items -----

def _plan_at(hhmm):
    sc = load_scenario(DAY)
    fc, pb = sc.forecast(), sc.prices()
    h, m = map(int, hhmm.split(":"))
    now = sc.start.replace(hour=h, minute=m)
    state = HouseState.initial(sc.cfg, now)
    update_jobs(sc.cfg, state, now)
    return sc.cfg, Planner(sc.cfg, fc, pb).plan(now, state), now


def test_washer_is_planned_for_the_sun_and_says_what_it_saves():
    cfg, plan, now = _plan_at("07:30")
    jp = plan.jobs["Washer"]
    assert jp.usual_start == now                                         # without SmartE: as soon as it's loaded
    assert jp.start > jp.usual_start and jp.saves > 0


@pytest.mark.parametrize("lang", ["en", "de"])
def test_today_items_speak_money_and_times_never_kw(lang):
    cfg, plan, now = _plan_at("07:30")
    items = today_items(cfg, plan, now, lang)
    assert items
    for i in items:
        assert "kW" not in i.title + i.subtitle and "kWh" not in i.title + i.subtitle
        assert i.kind in ("manual_task", "auto", "info")
    washer = next(i for i in items if i.id == "job-washer")
    assert washer.kind == "manual_task"                                  # a timer has to be set before leaving
    assert ("timer" in washer.title) if lang == "en" else ("Startzeit" in washer.title)
    assert "½" in washer.title                                           # 07:30 -> 12:00 is 4½ hours
    assert any(i.id == "pricey" for i in items)
    text = morning_text(cfg, plan, now, lang)
    assert "kW" not in text and ("Sunny" in text or "Sonnig" in text)


# ----- replaying a real past day -----

def test_replay_uses_the_real_day_from_the_cache(tmp_path):
    cfg = load_config(ROOT / "config/germany.yaml")
    shutil.copy(FIXTURES / "open_meteo_archive_2026-06-20_requested_in_november.json",
                tmp_path / "open_meteo_DE_2026-06-20.json")
    fc = SolarForecast(cfg, offline=True, cache_dir=tmp_path, replay_day=date(2026, 6, 20))
    fc.refresh(datetime(2026, 11, 10, 9, tzinfo=cfg.home.tz))           # "now" doesn't matter for the past
    assert fc.source == "Open-Meteo history 2026-06-20"
    noon = datetime(2026, 6, 20, 13, tzinfo=cfg.home.tz)
    assert fc.solar_kw(noon) > 0.5


def test_replay_offline_falls_back_to_curves_for_that_day(tmp_path):
    cfg = load_config(ROOT / "config/germany.yaml")
    day = date(2026, 6, 20)
    fc = SolarForecast(cfg, offline=True, cache_dir=tmp_path, replay_day=day)
    pb = PriceBook(cfg, offline=True, replay_day=day)
    fc.refresh(datetime(2026, 11, 10, 9, tzinfo=cfg.home.tz))
    pb.refresh(datetime(2026, 11, 10, 9, tzinfo=cfg.home.tz))
    assert "2026-06-20" in fc.source
    for h in (0, 12, 23):
        t = datetime(2026, 6, 20, h, tzinfo=cfg.home.tz)
        assert pb.spot_at(t) is not None
    assert pb.spot_at(datetime(2026, 6, 21, 11, tzinfo=cfg.home.tz)) is not None   # the planner looks 36 h ahead
    assert fc.solar_kw(datetime(2026, 6, 20, 13, tzinfo=cfg.home.tz)) > 1.0


# ----- the traffic-light board (demo/arduino/smarte_light) -----

def test_light_is_red_only_when_buying_and_the_washer_turns_the_servo():
    r, clock = _runner()
    seen = {}
    for _ in range(18 * 60):                                             # 05:30 -> 23:30
        d = r.step()
        seen[d.time.strftime("%H:%M")] = d
        clock.advance(60)
    assert seen["05:30"].outputs.light == "R"                            # dawn: buying
    assert seen["10:00"].outputs.light == "G"                            # our own sun (car charging)
    assert seen["19:00"].outputs.light == "G"                            # the car powers the house: own energy
    for d in seen.values():
        assert (d.outputs.light == "R") == (d.grid_import_kw > 0.05)
        assert (d.outputs.motor > 0) == (d.devices["Washer"].startswith("running"))
    assert seen["12:30"].outputs.motor > 0                               # the washer runs 12:00-13:30


def test_light_board_gets_light_and_washer_commands():
    from smarte.arduino import encode
    from smarte.controller import Outputs
    a, b = Outputs(light="G"), Outputs(light="G", grid="S", ev_level=3)
    assert encode(None, a, profile="light") == ["T G", "M 0"]
    assert encode(a, b, profile="light") == []                           # nothing it can show changed
    assert encode(a, Outputs(light="R", motor=200), profile="light") == ["T R", "M 200"]
    assert any(l.startswith("EV ") for l in encode(None, b))             # the full house still gets everything


def test_find_arduino_prefers_the_arduino(monkeypatch):
    from types import SimpleNamespace as P
    import serial.tools.list_ports as lp
    from smarte.arduino import find_arduino
    ports = [P(device="/dev/cu.Bluetooth-Incoming-Port", vid=None, description="n/a", manufacturer=None),
             P(device="/dev/cu.usbmodem1101", vid=0x2341, description="UNO R4 WiFi", manufacturer="Arduino")]
    monkeypatch.setattr(lp, "comports", lambda: ports)
    assert find_arduino() == "/dev/cu.usbmodem1101"
    monkeypatch.setattr(lp, "comports", lambda: ports[:1])
    assert find_arduino() is None


# ----- the harder, cloudy day -----

CLOUDY = ROOT.parent / "demo/scenarios/demo-day-de-cloudy.yaml"


def test_cloudy_day_washer_ignores_a_short_gap_and_runs_on_the_afternoon_sun():
    r = rehearse(str(CLOUDY))
    hm = lambda s: s.t.strftime("%H:%M")
    starts = [s for s in r.stories if s.kind == "machine_start" and "WASHER" in s.caption]
    assert [hm(s) for s in starts] == ["14:00"] and starts[0].cause["kind"] == "sun"
    waits = [s for s in r.stories if s.kind == "machine_waits"]
    assert [hm(s) for s in waits] == [hm(waits[0])] and "09:30" <= hm(waits[0]) < "10:00" and "10:00" in waits[0].detail
    morning = next(s for s in r.stories if s.kind == "morning_plan")
    assert "sun from 12:00" in morning.detail and "4½ hours" in morning.detail     # what the forecast said at 07:30
    assert not [s for s in r.stories if s.kind == "car_sun" and float(s.effect["value"].split()[0]) < 0.5]


def test_cloudy_day_a_new_forecast_moves_the_washer():
    """In the morning the forecast promises sun from 12:00. At 11:00 it says 14:00, and the plan follows."""
    r = rehearse(str(CLOUDY))
    moved = [s for s in r.stories if s.kind == "replan"]
    assert [(f"{s.t:%H:%M}", s.caption) for s in moved] == [
        ("11:00", "NEW FORECAST: SUN ONLY FROM 14:00 ► THE WASHER WAITS UNTIL 14:00")]
    st = moved[0]
    assert st.effect["value"] == "12:00 → 14:00" and st.push == "plan_changed"
    assert "planned for 12:00" in st.detail and "the dryer follows at 15:30" in st.detail
    starts = {s.effect["kind"]: f"{s.t:%H:%M}" for s in r.stories if s.kind == "machine_start"}
    assert starts["washer"] == "14:00" and starts["dryer"] == "15:30"


def _cloudy(tmp_path, late):
    """The cloudy day with a different late cloud (None = the morning forecast was right)."""
    raw = yaml.safe_load(CLOUDY.read_text(encoding="utf-8"))
    raw["sun"]["clouds"] = [c for c in raw["sun"]["clouds"] if "forecast_from" not in c] + ([late] if late else [])
    raw["chapters"] = []
    p = tmp_path / "cloudy.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return rehearse(str(p))


@pytest.mark.parametrize("late, moved_at, washer", [
    (None, None, "12:00"),                                                                  # no change: as planned
    ({"at": "12:00", "minutes": 180, "factor": 0.12, "forecast_from": "10:30"}, "10:30", "15:00"),
    ({"at": "12:00", "minutes": 60, "factor": 0.12, "forecast_from": "11:30"}, "11:30", "13:00"),
])
def test_the_new_plan_comes_from_the_forecast_not_from_the_script(tmp_path, late, moved_at, washer):
    r = _cloudy(tmp_path, late)
    assert [f"{s.t:%H:%M}" for s in r.stories if s.kind == "replan"] == ([moved_at] if moved_at else [])
    start = next(s for s in r.stories if s.kind == "machine_start" and s.effect["kind"] == "washer")
    assert f"{start.t:%H:%M}" == washer and start.cause["kind"] == "sun"


def test_a_cloud_nobody_forecast_makes_the_washer_wait_without_a_new_plan(tmp_path):
    """The weather service never sees the cloud: the washer still waits for the sun, but no forecast story is told."""
    r = _cloudy(tmp_path, {"at": "12:00", "minutes": 120, "factor": 0.12})
    assert not [s for s in r.stories if s.kind == "replan"]
    start = next(s for s in r.stories if s.kind == "machine_start" and s.effect["kind"] == "washer")
    assert f"{start.t:%H:%M}" == "14:00" and start.cause["kind"] == "sun"


def test_a_plan_that_moves_for_another_reason_is_not_a_forecast_story():
    r, clock = _runner()
    d = r.step()
    teller = StoryTeller(r.cfg)
    teller.feed(d, r.plan)
    jp = r.plan.jobs["Washer"]
    later = dataclasses.replace(r.plan, jobs=dict(r.plan.jobs, Washer=dataclasses.replace(
        jp, start=jp.start + timedelta(hours=2))))                                         # same forecast, new time
    d2 = dataclasses.replace(d, time=d.time + timedelta(minutes=1), started={})
    assert not [s for s in teller.feed(d2, later) if s.kind == "replan"]
    grey = dataclasses.replace(later, slots=[dataclasses.replace(s, solar_kw=0.1 * s.solar_kw) for s in later.slots],
                               jobs=dict(later.jobs, Washer=dataclasses.replace(jp, start=jp.start + timedelta(hours=4),
                                                                                sunny=False)))
    d3 = dataclasses.replace(d, time=d.time + timedelta(minutes=2), started={})
    told = [s for s in teller.feed(d3, grey) if s.kind == "replan"]
    assert len(told) == 1 and "THE CLOUDS STAY" in told[0].caption and "THE WASHER MOVES TO" in told[0].caption


def test_forecast_clouds_are_in_the_forecast_and_surprises_are_not(tmp_path):
    sc = load_scenario(CLOUDY)
    fc = sc.forecast()
    t = sc.start.replace(hour=11)
    assert fc.solar_kw(t) == fc.actual_solar_kw(t) < 1.0                # the plan sees the grey morning coming
    sc2 = load_scenario(DAY)                                             # the demo day's cloud is a surprise
    fc2 = sc2.forecast()
    t2 = sc2.start.replace(hour=11, minute=10)
    assert fc2.actual_solar_kw(t2) < 0.5 * fc2.solar_kw(t2)


def test_the_weather_service_sees_a_cloud_only_from_forecast_from():
    sc = load_scenario(CLOUDY)
    fc = sc.forecast()
    noon = sc.start.replace(hour=12, minute=30)
    assert fc.solar_kw(noon) > 4.0 and fc.actual_solar_kw(noon) < 1.0   # asked at 05:30: it promises sun at 12:30
    fc.refresh(sc.start.replace(hour=10, minute=59))
    assert fc.solar_kw(noon) > 4.0
    fc.refresh(sc.start.replace(hour=11))                                # asked at 11:00: now it knows
    assert fc.solar_kw(noon) == fc.actual_solar_kw(noon) < 1.0
    assert fc.solar_kw(sc.start.replace(hour=14, minute=30)) > 4.0


class _Counting(SolarForecast):
    def __init__(self, cfg, local):
        super().__init__(cfg, offline=True)
        self.local, self.asked = local, 0

    def refresh(self, now):
        self.asked += 1
        super().refresh(now)


@pytest.mark.parametrize("local, asked", [(True, 5), (False, 1)])
def test_forecast_is_fetched_again_by_the_house_clock(local, asked):
    """Two hours of a fast demo day: a scripted source is asked every 30 minutes, a download only once."""
    sc = load_scenario(DAY)
    fc = _Counting(sc.cfg, local)
    clock = DemoClock(sc.cfg.home.tz, sc.start, manual=True)
    r = Runner(sc.cfg, clock, fc, sc.prices(), SimulatedLink(fc, 40, 900, sc.cfg.solar.peak_kw, clouds=False),
               tick_real_s=0, printer=lambda s: None, sun_mode="script")
    for _ in range(121):
        r.step()
        clock.advance(60)
    assert fc.asked == asked


def test_times_read_naturally_tomorrow():
    cfg, plan, now = _plan_at("21:00")                                   # the dishwasher is planned for tomorrow
    for lang, want in (("de", "morgen um "), ("en", "tomorrow at ")):
        dish = next(i for i in today_items(cfg, plan, now, lang) if i.id == "job-dishwasher")
        assert want in dish.title and " um morgen" not in dish.title and "at tomorrow" not in dish.title


def test_washer_timer_counts_from_loading_and_later_just_runs():
    cfg, plan, now = _plan_at("07:40")
    w = next(i for i in today_items(cfg, plan, now, "en") if i.id == "job-washer")
    assert w.kind == "manual_task" and "4½ hours" in w.title           # 07:30 -> 12:00, not 07:40 -> 12:00
    cfg, plan, now = _plan_at("09:15")
    w = next(i for i in today_items(cfg, plan, now, "en") if i.id == "job-washer")
    assert w.kind == "auto" and w.title == "The washer starts at 12:00 (timer)"
