"""The live inputs page (`/inputs`): shows what the engine got, and says when it isn't the real thing."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from smarte.series import Step, StepSeries
from smarte_backend.app import create_app
from smarte_backend.inputs import inputs
from smarte_backend.push import Pusher
from smarte_backend.session import DemoSession


class Board:
    sensor_name, profile, hello = "Arduino photo sensor", "light", "HELLO smarte-light 2"

    def __init__(self, raw):
        self.raw = raw

    def read_sensor(self, now):
        return self.raw

    def apply(self, out):
        pass

    def close(self):
        pass


@pytest.fixture()
def env(tmp_path):
    cal = tmp_path / "cal.json"
    cal.write_text('{"dark_raw": 546, "bright_raw": 918, "sun_raw": 985}')
    s = DemoSession(port="/dev/fake", autostep=False, live_offline=True, calibration=cal)
    s._serial = Board(918)
    with TestClient(create_app(session=s, db_url=f"sqlite:///{tmp_path}/t.sqlite", autostart="",
                               pusher=Pusher(lambda: None, enabled=False))) as c:
        yield c, s


def real_data(s):
    """As if both services had answered just now."""
    r, now = s.runner, datetime.now(s.runner.cfg.home.tz)
    hour = lambda v: StepSeries([Step(now - timedelta(hours=1), now + timedelta(hours=3), v)])
    r.forecast.solar, r.forecast.clouds, r.forecast.temps, r.forecast.source = hour(0.4), hour(86.0), hour(1.6), "Open-Meteo"
    r.prices.spot, r.prices.spot_source = hour(0.27531), "aWATTar day-ahead"
    s.tick()


def test_a_demo_day_has_no_live_inputs(env):
    c, s = env
    assert "/v1/live/inputs" in c.get("/inputs").text
    assert c.get("/v1/live/inputs").json()["live"] is False
    s.start("sunny")
    assert c.get("/v1/live/inputs").json() == {"live": False, "state": "playing", "day": "sunny"}


def test_it_shows_what_the_engine_got(env):
    c, s = env
    s.start("live")
    real_data(s)
    v, d = c.get("/v1/live/inputs").json(), s.runner.last_decision
    assert v["live"] and not v["stopped"] and v["zone"] == "Europe/Berlin"
    assert [v[k]["state"] for k in ("weather", "price", "light")] == ["ok", "ok", "ok"]
    assert (v["weather"]["temp_c"], v["weather"]["cloud"], v["weather"]["sun_kw"]) == (1.6, 86, 0.4)
    assert "api.open-meteo.com" in v["weather"]["source"] and "api.awattar.de" in v["price"]["source"]
    assert v["price"]["buy"] == "53 ct" and v["price"]["exchange"] == "28 ct"
    assert v["light"]["raw"] == 918 and v["light"]["sun_kw"] == round(d.solar_kw, 2)
    s._serial.raw = 546                                        # a hand over the sensor
    s.tick()
    assert c.get("/v1/live/inputs").json()["light"]["percent"] == 0


def test_stand_ins_are_never_shown_as_the_real_thing(env):
    c, s = env
    s.start("live")                                            # offline: both services are stand-ins
    v = c.get("/v1/live/inputs").json()
    assert v["weather"]["state"] == v["price"]["state"] == "none" and "made-up" in v["price"]["note"]
    real_data(s)
    s.runner.forecast.source = "Open-Meteo (cached)"
    s.runner.prices.spot = StepSeries([])
    s._serial.raw = None
    s.tick()
    v = c.get("/v1/live/inputs").json()
    assert v["weather"]["state"] == "old" and v["price"]["state"] == "none"
    assert v["light"]["percent"] is None and "no reading" in v["light"]["note"]


def test_it_says_when_the_engine_stopped(env):
    _, s = env
    s.start("live")
    real_data(s)
    now = s.runner.last_decision.time
    assert not inputs(s, now + timedelta(seconds=20))["stopped"]
    assert inputs(s, now + timedelta(seconds=60))["stopped"]
    assert inputs(s, now + timedelta(hours=3))["weather"]["state"] == "old"
    s.autostep = True                                          # the thread died (an unplugged board)
    assert inputs(s, now)["stopped"]


def test_it_shows_the_engines_own_decision_and_plan(env):
    c, s = env
    s.start("live")
    real_data(s)
    s.runner.request_replan()
    s.tick()
    v, d, plan = c.get("/v1/live/inputs").json(), s.runner.last_decision, s.runner.plan
    assert v["decision"]["reason"] == d.reason and v["decision"]["light"] == d.outputs.light
    assert {x["name"]: x["text"] for x in v["devices"]} == {k: t for k, t in d.devices.items() if k != "Home"}
    assert v["plan"]["notes"] == plan.notes and len(v["plan"]["slots"]) == len(plan.slots) == 144
    assert [j["name"] for j in v["plan"]["jobs"]] == list(plan.jobs)
    assert v["where"]["lat"] == s.runner.cfg.home.latitude and "facing south," in v["where"]["panels"]
    known = [x["sun_known"] for x in v["plan"]["slots"]]       # three hours of forecast: the rest is marked as a stand-in
    assert known[0] and not known[-1]
    f = v["power"]                                             # the numbers add up
    assert f["sun"] + f["from_car"] + f["from_grid"] >= f["house"] - 0.1


def test_the_live_house_is_where_the_demo_runs(tmp_path):
    from functools import partial
    from smarte_backend import place
    f = tmp_path / "place.json"
    assert place.find(f, "America/Los_Angeles").config == place.CALIFORNIA
    assert place.find(f, "Europe/Berlin").config == place.GERMANY
    assert not place.find(f, "Asia/Tokyo").prices_fit
    s = DemoSession(autostep=False, live_offline=True, calibration=tmp_path / "none.json",
                    find_place=partial(place.find, f, "America/Los_Angeles"))
    s.place_file = f
    with TestClient(create_app(session=s, db_url=f"sqlite:///{tmp_path}/t.sqlite", autostart="",
                               pusher=Pusher(lambda: None, enabled=False))) as c:
        s.start("live")
        v = c.get("/v1/live/inputs").json()
        assert v["zone"] == "America/Los_Angeles" and v["where"]["country"] == "US" and "¢" in v["price"]["buy"]
        assert v["where"]["can_locate"] and not v["where"]["exact"]
        assert "not a live price" in v["price"]["source"] and v["price"]["exchange"] is None
        good = {"lat": 34.0522, "lon": -118.2437, "timezone": "America/Los_Angeles"}
        assert c.post("/v1/live/place", json={**good, "lat": 123}).status_code == 400
        assert c.post("/v1/live/place", json={**good, "timezone": "Mars/Base"}).status_code == 400
        w = c.post("/v1/live/place", json=good).json()["where"]
        assert (w["lat"], w["lon"], w["exact"]) == (34.05, -118.24, True)
        assert s.runner.forecast.cfg.home.latitude == 34.05 and "34.05" in str(s.runner.forecast.cache_file)
        s.start("sunny")                                       # scripted days stay where they are
        assert s.runner.cfg.home.timezone == "Europe/Berlin"
    assert not place.find(f, "Europe/Berlin").exact            # the computer has travelled: the old location is dropped
