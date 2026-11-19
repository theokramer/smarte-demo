"""Backend API: auth, onboarding, starting a day from the app, live frames, stories, controls, pushes."""
import json
from datetime import datetime, timedelta

import pytest
import yaml
from fastapi.testclient import TestClient

from smarte_backend import views
from smarte_backend.app import DEMO_TOKEN, create_app
from smarte_backend.push import Pusher
from smarte_backend.session import DemoSession

H = {"Authorization": f"Bearer {DEMO_TOKEN}"}


@pytest.fixture()
def env(tmp_path):
    session = DemoSession(autostep=False)                    # the test moves time itself
    sent = []
    pusher = Pusher(lambda: session.runner.cfg if session.runner else None, enabled=True, sender=sent.append)
    app = create_app(session=session, db_url=f"sqlite:///{tmp_path}/t.sqlite", pusher=pusher, autostart="")
    with TestClient(app) as c:
        yield c, session, pusher


def test_demo_token_is_needed(env):
    c, _, _ = env
    assert c.get("/v1/homes/demo/today").status_code == 401
    r = c.post("/v1/auth/demo").json()
    assert r == {"token": DEMO_TOKEN, "home_id": "demo"}
    assert c.get("/v1/homes/demo", headers=H).json()["name"].startswith("Maple House")


def test_start_the_day_from_the_app_and_follow_it(env):
    c, s, _ = env
    assert c.get("/v1/demo/state").json()["frame"]["state"] == "idle"
    f = c.post("/v1/demo/control", json={"action": "start", "value": "sunny"}).json()
    assert f["state"] == "playing" and f["t"][11:16] == "05:30" and f["light"] == "R"
    assert {"to_house", "to_car", "to_grid", "from_grid", "from_car"} <= set(f["flows"])
    s.advance(7 * 60)                                          # 12:30
    f = c.get("/v1/demo/state").json()["frame"]
    washer = next(m for m in f["machines"] if m["name"] == "Washer")
    assert washer["running"] and f["motor"] > 0 and f["light"] == "G"
    kinds = [x["kind"] for x in c.get("/v1/demo/state").json()["stories"]]
    assert "machine_start" in kinds and "car_sun" in kinds
    t = c.get("/v1/homes/demo/today", headers=H).json()
    assert t["ready"] and t["headline"] and t["timeline"]["segments"]
    assert all("kW" not in i["title"] + i["subtitle"] for i in t["items"] + t["info"])
    assert t["lang"] == "de"
    en = c.get("/v1/homes/demo/today?lang=en", headers=H).json()
    assert any("Washer" in x for x in en["sublines"])         # "Washer done at 13:30"
    assert c.get("/v1/homes/demo/week", headers=H).json()["days"][0]["known"]
    sv = c.get("/v1/homes/demo/savings", headers=H).json()
    assert sv["ready"] and sv["sunshine_used_share"] is not None


def test_a_whole_day_ends_and_is_saved(env):
    c, s, _ = env
    c.post("/v1/demo/control", json={"action": "start", "value": "cloudy"})
    s.advance(20 * 60)
    f = c.get("/v1/demo/state").json()["frame"]
    assert f["state"] == "finished"
    sv = c.get("/v1/homes/demo/savings", headers=H).json()
    assert sv["finished_days"] and sv["finished_days"][0]["scenario"] == "cloudy" and sv["finished_days"][0]["saved"] > 0
    assert c.post("/v1/demo/control", json={"action": "play"}).status_code == 400


def test_controls(env):
    c, s, _ = env
    assert c.post("/v1/demo/control", json={"action": "pause"}).status_code == 400   # nothing running yet
    c.post("/v1/demo/control", json={"action": "start", "value": "sunny"})
    f = c.post("/v1/demo/control", json={"action": "next_chapter"}).json()
    assert f["t"][11:16] == "07:00" and f["chapter"]["title"] == "The family wakes up"
    c.post("/v1/demo/control", json={"action": "jump_to", "value": "10:00"})
    sun = s.runner.last_decision.solar_kw
    c.post("/v1/demo/control", json={"action": "inject", "value": "cloud"})
    s.advance(2)
    assert s.runner.last_decision.solar_kw < 0.4 * sun
    f = c.post("/v1/demo/control", json={"action": "prev_chapter"}).json()        # back in time = the day again
    assert f["t"][11:16] == "09:00"
    f = c.post("/v1/demo/control", json={"action": "speed", "value": 2}).json()
    assert f["speed"] == 2
    assert c.post("/v1/demo/control", json={"action": "speed", "value": 3}).status_code == 400
    c.post("/v1/demo/control", json={"action": "inject", "value": "someone_leaves"})
    s.advance(2)
    assert c.get("/v1/demo/state").json()["frame"]["people"]["home"] is False
    assert c.post("/v1/demo/control", json={"action": "inject", "value": "meteor"}).status_code == 400
    assert c.post("/v1/demo/control", json={"action": "start", "value": "rainbow"}).status_code == 400


def test_live_stream_sends_frames_and_stories(env):
    c, s, _ = env
    c.post("/v1/demo/control", json={"action": "start", "value": "sunny"})
    with c.websocket_connect("/v1/homes/demo/live") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["frame"]["scenario"] == "sunny"
        s.advance(120)
        kinds = set()
        for _ in range(10):
            m = ws.receive_json()
            kinds.add(m["type"])
            if "frame" in kinds and "story" in kinds:
                break
        assert {"frame", "story"} <= kinds


def test_pushes_at_story_moments(env):
    c, s, p = env
    c.post("/v1/demo/control", json={"action": "start", "value": "sunny"})
    s.advance(11 * 60)                                         # through 16:00, when the family comes home
    kinds = [x["kind"] for x in p.sent]
    assert kinds[0] == "morning_plan" and "start_now" in kinds
    assert all(x["aps"]["alert"]["body"] for x in p.sent)
    assert sum(k != "morning_plan" for k in kinds) <= 3


def test_a_new_forecast_changes_the_plan_in_the_app(env):
    """The cloudy day: sun is forecast from 12:00, at 11:00 the weather service says 14:00. The app follows."""
    c, s, p = env
    c.post("/v1/demo/control", json={"action": "start", "value": "cloudy"})
    washer = lambda: next(i for i in c.get("/v1/homes/demo/today?lang=en", headers=H).json()["items"]
                          if i["id"] == "job-washer")
    s.advance(5 * 60)                                          # 10:30
    assert washer()["time"][11:16] == "12:00" and not [x for x in p.sent if x["kind"] == "plan_changed"]
    s.advance(45)                                              # 11:15
    assert washer()["time"][11:16] == "14:00"
    story = next(x for x in c.get("/v1/demo/state").json()["stories"] if x["kind"] == "replan")
    assert story["caption"] == "NEW FORECAST: SUN ONLY FROM 14:00 ► THE WASHER WAITS UNTIL 14:00"
    push = next(x for x in p.sent if x["kind"] == "plan_changed")
    assert push["aps"]["alert"] == {"title": "Plan changed",
                                    "body": "New forecast: the washer starts at 14:00 instead of 12:00."}
    assert "kW" not in push["aps"]["alert"]["body"]
    s.advance(3 * 60)                                          # 14:15
    f = c.get("/v1/demo/state").json()["frame"]
    assert next(m for m in f["machines"] if m["name"] == "Washer")["running"] and f["light"] == "G"


def test_a_demo_day_is_calm(env):
    """A day has a handful of headline moments, and the app's Today screen changes only when something real happens."""
    c, s, p = env
    for day in ("sunny", "cloudy"):
        c.post("/v1/demo/control", json={"action": "start", "value": day})
        heads, lists, last = [], 0, None
        while s.status.state == "playing":
            s.advance(4)                                       # one backend tick of a 90-second day
            t = c.get("/v1/homes/demo/today?lang=en", headers=H).json()
            if not heads or heads[-1] != t["headline"]:
                heads.append(t["headline"])
            cur = [(i["title"], i["subtitle"]) for i in t["items"] + t["info"]]
            lists += last is not None and cur != last
            last = cur
        stories = c.get("/v1/demo/state").json()["stories"]
        big = [x for x in s.stories if x["severity"] != "info"]
        assert len(big) <= 8, [x["caption"] for x in big]
        assert {"morning_plan", "machine_start", "car_powers", "end_of_day"} <= {x["kind"] for x in big}
        assert len(heads) <= 8, heads
        assert "Power comes from the grid right now" not in heads and lists <= 20
        assert stories                                         # the quiet ones are still told, just not as headlines
    assert [x["kind"] for x in big if x["kind"] in ("replan", "cloud")] == ["replan"]   # the forecast cloud is no headline


class FakeBoard:
    """Stands in for the Arduino on USB: a photo sensor reading and the commands it was sent."""
    hello, profile, sensor_name = "HELLO smarte-light 1", "light", "Arduino photo sensor"

    def __init__(self, raw):
        self.raw, self.sent, self._prev = raw, [], None

    def read_sensor(self, now):
        return self.raw

    def apply(self, out):
        self.sent.append(out.light)

    def close(self):
        pass


def test_live_mode_runs_on_real_time_and_the_photo_sensor_is_the_sun(tmp_path):
    cal = tmp_path / "cal.json"
    cal.write_text('{"dark_raw": 998, "bright_raw": 921}')    # this sensor reads lower when brighter
    s = DemoSession(port="/dev/fake", autostep=False, live_offline=True, calibration=cal)
    s._serial = FakeBoard(raw=921)                             # a lamp on the sensor
    with TestClient(create_app(session=s, db_url=f"sqlite:///{tmp_path}/t.sqlite", autostart="",
                               pusher=Pusher(lambda: None, enabled=False))) as c:
        assert "live" in [x["id"] for x in c.get("/v1/demo/state").json()["scenarios"]]
        f = c.post("/v1/demo/control", json={"action": "start", "value": "live"}).json()
        now = datetime.now(s.runner.cfg.home.tz)
        assert f["mode"] == "live" and f["chapters"] == [] and abs(datetime.fromisoformat(f["t"]) - now) < timedelta(minutes=2)
        assert f["sources"]["sun"] == "Arduino photo sensor" and f["sources"]["sensor_raw"] == 921
        assert f["sun_kw"] == s.runner.cfg.solar.peak_kw and f["light"] == "G" and f["now"]["cause"] == "THE SUN IS SHINING"
        s._serial.raw = 998                                    # a hand over the sensor
        s.tick()
        f = c.get("/v1/demo/state").json()["frame"]
        assert f["sun_kw"] == 0 and f["flows"]["to_house"] == 0 and f["now"]["cause"] in ("NO SUN", "POWER IS PRICEY NOW")
        assert s._serial.sent[0] == "G"
        for action in ("pause", "next_chapter", "inject"):     # the real world can't be paused or scripted
            assert c.post("/v1/demo/control", json={"action": action, "value": "cloud"}).status_code == 400
        assert c.get("/v1/homes/demo/today?lang=en", headers=H).json()["ready"]
        f = c.post("/v1/demo/control", json={"action": "start", "value": "sunny"}).json()   # back to a scripted day
        assert f["mode"] == "demo" and f["t"][11:16] == "05:30"


def test_live_mode_a_phone_light_is_full_sun_and_the_room_a_dim_day(tmp_path):
    """The real board: covered 550, room light 918, phone light 985 (it reads higher when brighter, and flattens near
    the top). Light on the sensor makes more power, never less."""
    cal = tmp_path / "cal.json"
    cal.write_text('{"dark_raw": 550, "bright_raw": 918, "port": "/dev/fake"}')    # a calibration without the phone light
    s = DemoSession(port="/dev/fake", autostep=False, live_offline=True, calibration=cal)
    s._serial = FakeBoard(raw=918)                             # the room's light
    s.start("live")
    sun = lambda: s.runner.last_decision.solar_kw
    light = lambda: views.frame(s)["sources"]["sensor_light"]

    def read(raw, ticks=1):
        s._serial.raw = raw
        for _ in range(ticks):
            s.tick()
        return sun()

    assert sun() == 6.0 and light() == 100                     # nothing brighter seen yet: room light is the top
    read(985), read(918, 5)                                    # one bright flash is not a light held on it
    assert s.runner.cfg.sensor.sun_raw is None and sun() == 6.0
    assert read(985, 5) == 6.0 and s.runner.cfg.sensor.sun_raw == 985 and light() == 100    # held for a second
    assert json.loads(cal.read_text()) == {"dark_raw": 550, "bright_raw": 918, "port": "/dev/fake", "sun_raw": 985}
    room = read(918)                                           # light away: the room is a dim day now
    assert 1.5 < room < 2.2 and light() == round(100 * room / 6)
    assert read(550) == 0 and light() == 0                     # covered: night
    steps = [read(raw) for raw in (550, 700, 850, 918, 950, 975, 985, 1000)]
    assert steps == sorted(steps) and steps[-1] == 6.0         # more light is never less power
    s.start("live")                                            # a new run knows it from the calibration file
    assert s.runner.cfg.sensor.sun_raw == 985 and 1.5 < read(918) < 2.2
    s._serial.raw = 918                                        # a scripted day: room light is still the scripted sky
    s.start("sunny")
    s.advance(7 * 60)
    assert s.runner.last_decision.solar_kw > 4 and views.frame(s)["sources"]["sensor_light"] == 100
    s._serial.raw = 985                                        # … and a phone light can't add to the script
    s.advance(2)
    assert s.runner.last_decision.solar_kw > 4
    s._serial.raw = 550                                        # covering it is a cloud
    s.advance(2)
    assert s.runner.last_decision.solar_kw == 0
    s.close()


def test_the_backend_uses_the_sensor_calibration_on_demo_days_too(tmp_path):
    cal = tmp_path / "cal.json"
    cal.write_text('{"dark_raw": 998, "bright_raw": 921}')
    s = DemoSession(port="/dev/fake", autostep=False, calibration=cal)
    s._serial = FakeBoard(raw=998)                             # covered: the scripted sun is dimmed to nothing
    s.start("sunny")
    s.advance(7 * 60)                                          # 12:30, a sunny noon in the script
    assert s.runner.last_decision.solar_kw == 0
    s._serial.raw = 921
    s.advance(5)
    assert s.runner.last_decision.solar_kw > 4


def test_an_imported_day_is_in_the_list_and_runs(tmp_path):
    """A scenario file with a title in the scenarios folder (what `smarte import-day` writes) can be started like any day."""
    sun = [0.0] * 24 + [round(5 * max(0.0, 1 - abs(q - 52) / 28), 2) for q in range(24, 80)] + [0.0] * 16     # 96 quarter hours
    (tmp_path / "2026-06-30-werder.yaml").write_text(yaml.safe_dump({
        "title": "Werder · Tue 30 Jun 2026", "subtitle": "a measured day", "date": "2026-06-30", "market": "DE",
        "seconds_per_day": 90, "sun": {"peak_kw": 6.0, "actual": {"step_minutes": 15, "kw": sun}},
        "routine": {"weekdays": {"wake": "07:00", "sleep": "23:00", "leave": None, "back": None}},
        "loads": {"Washer": "07:30"}}), encoding="utf-8")
    (tmp_path / "notes.yaml").write_text("just: notes\n", encoding="utf-8")       # no title: not a day
    s = DemoSession(autostep=False, scenario_dir=tmp_path)
    with TestClient(create_app(session=s, db_url=f"sqlite:///{tmp_path}/t.sqlite", autostart="",
                               pusher=Pusher(lambda: None, enabled=False))) as c:
        days = c.get("/v1/demo/state").json()["scenarios"]
        assert [d["id"] for d in days] == ["sunny", "cloudy", "2026-06-30-werder", "live"]
        assert days[2]["title"] == "Werder · Tue 30 Jun 2026"
        f = c.post("/v1/demo/control", json={"action": "start", "value": "2026-06-30-werder"}).json()
        assert f["mode"] == "demo" and f["t"].startswith("2026-06-30T05:30") and f["sources"]["weather"] == "scenario (measured day)"
        s.advance(7 * 60)                                      # 12:30: the measured sun, and the washer runs on it
        f = c.get("/v1/demo/state").json()["frame"]
        assert f["sun_kw"] == pytest.approx(sun[50], abs=0.01)
        assert next(m for m in f["machines"] if m["name"] == "Washer")["state"] in ("running", "done")
        assert c.post("/v1/demo/control", json={"action": "start", "value": "nope"}).status_code == 400


def test_onboarding_flow(env):
    c, _, _ = env
    h = c.post("/v1/homes", headers=H, json={"address": "Berkeley, CA", "lat": 37.87, "lon": -122.27}).json()
    assert h["country"] == "US" and h["utility"] == "PG&E"
    hid = h["id"]
    assert c.get(f"/v1/homes/{hid}/solar-estimate", headers=H).json()["kw"] > 0
    assert c.put(f"/v1/homes/{hid}/solar", headers=H, json={"panels": 15}).json()["solar"]["kw"] == 6.0
    r = c.put(f"/v1/homes/{hid}/solar/install-date", headers=H, json={"install_date": "2023_or_later"}).json()
    assert "Net Billing" in r["export_type"]
    assert c.put(f"/v1/homes/{hid}/tariff/price-type", headers=H, json={"price_type": "tou"}).status_code == 200
    v = c.get(f"/v1/homes/{hid}/value-of-sunshine", headers=H).json()
    assert v["sell_text"] == "4¢" and v["use_text"] == "39¢"
    de = c.get("/v1/homes/demo/value-of-sunshine", headers=H).json()
    assert de["sell_text"] == "8 ct" and de["use_text"] == "35 ct"
    h = c.put(f"/v1/homes/{hid}/appliances", headers=H, json={"appliances": [
        {"kind": "washer", "start": "timer"}, {"kind": "car", "details": {"bidirectional": True}}]}).json()
    washer = next(a for a in h["appliances"] if a["kind"] == "washer")
    assert c.patch(f"/v1/appliances/{washer['id']}", headers=H, json={"start": "smart"}).json()["start"] == "smart"
    assert c.patch(f"/v1/appliances/{washer['id']}", headers=H, json={"start": "magic"}).status_code == 422
    assert c.put(f"/v1/homes/{hid}/routine", headers=H, json={"pattern": "mostly_away", "leave": "08:00",
                                                                  "back": "18:00"}).status_code == 200
    assert c.put(f"/v1/homes/{hid}/notifications", headers=H, json={"morning_plan": "07:00"}).status_code == 200
    assert c.post("/v1/push-tokens", headers=H, json={"token": "abc"}).json() == {"ok": True}
    assert c.get(f"/v1/homes/{hid}/first-plan", headers=H).json()["ready"]
    assert c.get(f"/v1/homes/{hid}/today", headers=H).status_code == 409      # no live engine for new homes yet
    assert c.get("/docs").status_code == 200 and c.get("/director").status_code == 200
