"""The video page (`/video`): the clock, the sky, the machines' plan and one big caption, all read off the running engine."""
import pytest
import yaml
from fastapi.testclient import TestClient

from smarte_backend.app import create_app
from smarte_backend.push import Pusher
from smarte_backend.session import SCENARIO_DIR, DemoSession
from smarte_backend.video import TITLES, cloud_cover, dents_filled, video


@pytest.fixture()
def env(tmp_path):
    session = DemoSession(autostep=False)                    # the test moves time itself
    app = create_app(session=session, db_url=f"sqlite:///{tmp_path}/t.sqlite", autostart="",
                     pusher=Pusher(lambda: None, enabled=False))
    with TestClient(app) as c:
        yield c, session


def start(c, day):
    assert c.post("/v1/demo/control", json={"action": "start", "value": day}).status_code == 200


def at(c, s, hhmm):
    """The video's message when the house's clock shows hhmm."""
    assert c.post("/v1/demo/control", json={"action": "jump_to", "value": hhmm}).status_code == 200
    return c.get("/v1/demo/video").json()


def machine(v, name):
    return next(m for m in v["machines"] if m["name"] == name)


def test_the_page_is_served_and_waits_for_a_day(env):
    c, _ = env
    page = c.get("/video")
    assert page.status_code == 200 and "/v1/demo/video/stream" in page.text
    v = c.get("/v1/demo/video").json()
    assert v["state"] == "idle" and "t" not in v
    assert {"sunny", "cloudy"} <= {d["id"] for d in v["scenarios"]}


def test_the_list_shows_planned_moved_running_and_done(env):
    """The cloudy day: the washer is planned for 12:00, the 11:00 forecast moves it to 14:00, it runs, it is done."""
    c, s = env
    start(c, "cloudy")
    v = at(c, s, "10:50")
    w = machine(v, "Washer")
    assert (w["state"], w["planned"], w["moved_from"], w["sunny"]) == ("planned", "12:00", None, True)
    assert w["planned_min"] == 12 * 60 and w["minutes"] == 90
    assert v["sun"]["cloud"] > 0.8                             # a grey sky: the sun is mostly behind clouds

    v = at(c, s, "11:10")                                      # the weather service now says: sun only from 14:00
    w, dryer = machine(v, "Washer"), machine(v, "Dryer")
    assert (w["state"], w["planned"], w["moved_from"], w["why"]) == ("planned", "14:00", "12:00", "new forecast")
    assert (dryer["planned"], dryer["moved_from"]) == ("15:30", "13:30")
    assert machine(v, "Dishwasher")["tomorrow"]                # planned for tomorrow morning's sun
    assert any(st["cause"].startswith("NEW FORECAST") for st in v["stories"])
    strip = v["strip"]
    slot = lambda hhmm: (int(hhmm[:2]) * 60 + int(hhmm[3:]) - strip["start_min"]) // strip["step_min"]
    assert strip["ahead"][slot("13:00")] < 1.0 < strip["ahead"][slot("14:30")]     # the forecast for the rest of the day
    assert strip["seen"][slot("10:00")] is not None and strip["seen"][slot("13:00")] is None

    v = at(c, s, "14:30")
    w = machine(v, "Washer")
    assert (w["state"], w["start"], w["end"], w["on_sun"]) == ("running", "14:00", "15:30", True)
    assert w["moved_from"] == "12:00"                          # the list still shows where it came from
    assert v["sun"]["cloud"] == 0                              # the sky cleared at 14:00
    assert v["now"]["key"] in ("sun", "car_sun") and "washer is running" in v["now"]["sub"].lower()

    v = at(c, s, "16:00")
    assert machine(v, "Washer")["state"] == "done" and machine(v, "Dryer")["state"] == "running"


def test_the_caption_says_what_the_house_does_with_its_power(env):
    c, s = env
    start(c, "sunny")
    v = at(c, s, "05:50")
    assert v["now"]["title"] == "BUYING FROM THE GRID" and v["now"]["kind"] == "grid"
    assert v["now"]["mark"] == "GRID"                          # the one word the page colours
    v = at(c, s, "10:00")
    assert v["now"]["title"] == "SUNSHINE CHARGES THE CAR" and v["flows"]["to_car"] > 0.5
    assert next(x for x in v["chips"] if x["id"] == "car")["tone"] == "sun"
    car = v["car"]                                             # the battery under the machines
    assert (car["state"], car["tone"], car["start"]) == ("charging", "sun", 0.45) and car["soc"] > 0.45
    assert car["keep"] == 0.5                                  # this home keeps half for the next trip
    full = at(c, s, "16:00")["car"]
    assert full["state"] == "idle" and full["soc"] > 0.65 and full["start"] == 0.45     # what the day added stays visible
    v = at(c, s, "19:00")                                      # dinner, the expensive hours
    assert v["now"]["title"] == "THE CAR POWERS THE HOUSE" and v["now"]["kind"] == "car"
    assert (v["car"]["state"], v["car"]["tone"]) == ("powering", "car") and v["car"]["soc"] < full["soc"]
    assert any(a <= 19 * 60 < b for a, b in v["strip"]["pricey"])
    v = at(c, s, "23:59")
    s.advance(5)                                               # midnight: the day is over, and it is still that day
    v = c.get("/v1/demo/video").json()
    assert v["state"] == "finished" and v["date"] == "Saturday 20 June" and v["min"] == 1440 and v["speed"] == 0
    assert machine(v, "Washer")["state"] == "done" and v["saved"]["amount"] > 0


def test_the_caption_is_calm_and_plain(env):
    """A caption that changes every minute can't be read. Over a whole day it changes a dozen times, never twice in
    ten minutes, and it uses money-and-times words only (no kW)."""
    c, s = env
    for day in ("sunny", "cloudy"):
        start(c, day)
        changes, last = [], None
        for _ in range(18 * 60 + 25):
            s.advance(1)
            v = video(s)
            assert v["now"]["title"] in TITLES.values() and v["now"]["mark"] in v["now"]["title"]
            assert "kW" not in v["now"]["title"] + v["now"]["sub"]
            if v["now"]["title"] != last:
                changes.append(v["min"])
                last = v["now"]["title"]
        assert 4 <= len(changes) <= 16, (day, len(changes))
        assert min(b - a for a, b in zip(changes, changes[1:])) >= 10, day


def test_the_sun_is_weak_in_the_morning_and_clouds_come_from_what_the_panels_get(env):
    c, s = env
    start(c, "sunny")
    v = at(c, s, "07:00")
    clear = v["strip"]["clear"]
    assert v["sun"]["rise_min"] < 7 * 60 < v["sun"]["set_min"] and v["sun"]["cloud"] == 0
    assert v["sun"]["clear_kw"] < 0.4 * max(clear)             # the page draws the morning sun fainter by this share
    v = at(c, s, "11:15")                                      # the scripted cloud, 11:00–11:30, lets a quarter through
    assert v["sun"]["cloud"] == pytest.approx(0.75, abs=0.05)
    v = at(c, s, "12:30")
    assert v["sun"]["cloud"] == 0
    c.post("/v1/demo/control", json={"action": "inject", "value": "cloud"})        # key C on the page
    s.advance(3)
    assert c.get("/v1/demo/video").json()["sun"]["cloud"] > 0.6
    v = at(c, s, "23:00")
    assert v["sun"]["cloud"] is None and v["phase"] == "night"


def test_the_videos_day_is_the_cloudy_day_with_a_grey_evening_and_a_car_that_keeps_a_fifth(env):
    """`make video` starts demo-day-de-evening: the cloudy Saturday, clouds again from 17:00 with one gap, and the car
    keeps 20 % instead of half. The washer still waits for the new forecast, and the house leans on the car more."""
    c, s = env
    start(c, "demo-day-de-evening")
    v = at(c, s, "06:30")
    assert v["title"] == "Cloudy Saturday, grey evening"
    assert v["car"]["keep"] == 0.2 and v["car"]["start"] == 0.45
    assert v["now"]["title"] == "THE CAR POWERS THE HOUSE" and v["car"]["state"] == "powering"   # a grey, pricey morning
    assert machine(v, "Washer")["planned"] == "12:00"
    morning = at(c, s, "11:30")
    w = machine(morning, "Washer")
    assert (w["planned"], w["moved_from"], w["why"]) == ("14:00", "12:00", "new forecast")
    assert morning["car"]["soc"] < 0.40                        # the grey morning came out of the car
    v = at(c, s, "14:30")
    assert machine(v, "Washer")["state"] == "running" and machine(v, "Washer")["on_sun"] and v["sun"]["cloud"] == 0
    v = at(c, s, "17:45")                                      # thick clouds: next to no sun
    assert v["sun"]["cloud"] > 0.9 and v["now"]["title"] == "THE CAR POWERS THE HOUSE"
    v = at(c, s, "18:25")                                      # the one gap in them
    assert v["sun"]["cloud"] == 0 and v["now"]["key"] in ("sun", "car_sun")
    evening = at(c, s, "19:30")
    assert evening["sun"]["cloud"] > 0.9 and evening["car"]["state"] == "powering"
    v = at(c, s, "23:55")
    assert 0.2 < v["car"]["soc"] < evening["car"]["soc"]       # it gave all evening, and never its last fifth
    assert machine(v, "Dishwasher")["tomorrow"]                # the dishwasher still waits for tomorrow's sun


def test_changing_a_day_changes_the_video(tmp_path):
    """The same Saturday with one more line in the script (clouds from 12:00 to 15:00, forecast in the morning):
    the sky, the plan and the caption all follow, because all of them come from the engine."""
    raw = yaml.safe_load((SCENARIO_DIR / "demo-day-de.yaml").read_text(encoding="utf-8"))
    raw["title"] = "Saturday, with clouds over lunch"
    raw["sun"]["clouds"].append({"at": "12:00", "minutes": 180, "factor": 0.1, "forecast": True})
    (tmp_path / "tweaked.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    seen = {}
    for day in ("sunny", "tweaked"):
        s = DemoSession(autostep=False, scenario_dir=tmp_path)
        with TestClient(create_app(session=s, db_url=f"sqlite:///{tmp_path}/{day}.sqlite", autostart="",
                                   pusher=Pusher(lambda: None, enabled=False))) as c:
            start(c, day)
            morning = at(c, s, "08:00")
            seen[day] = (machine(morning, "Washer")["planned"], at(c, s, "13:00"))
    (plan, noon), (plan2, noon2) = seen["sunny"], seen["tweaked"]
    assert noon2["title"] == "Saturday, with clouds over lunch"
    assert plan == "12:00" and plan2 != "12:00"                # the washer is planned around the clouds
    assert noon["sun"]["cloud"] == 0 and noon2["sun"]["cloud"] == pytest.approx(0.9, abs=0.05)
    assert noon2["strip"]["seen"] != noon["strip"]["seen"]
    assert noon2["flows"]["to_car"] < noon["flows"]["to_car"]


def test_the_live_house_feeds_the_video_too(tmp_path):
    """Live mode: the real clock, and the same message. The page is one more reader of the house that runs the Arduino."""
    s = DemoSession(autostep=False, live_offline=True, calibration=tmp_path / "none.json")
    with TestClient(create_app(session=s, db_url=f"sqlite:///{tmp_path}/t.sqlite", autostart="",
                               pusher=Pusher(lambda: None, enabled=False))) as c:
        start(c, "live")
        s.tick()
        v, f = c.get("/v1/demo/video").json(), c.get("/v1/demo/state").json()["frame"]
        assert v["mode"] == "live" and v["speed"] == 1 and v["clock"] == f["t"][11:16]
        assert v["sun"]["kw"] == f["sun_kw"]                   # the same sun the Director and the Arduino get
        assert [m["name"] for m in v["machines"]] == ["Washer", "Dryer", "Dishwasher"]
        assert v["now"]["title"] in TITLES.values()


def test_a_one_minute_day_keeps_its_rows_and_its_story(env):
    """`make video`: 05:30 to midnight in 60 s is a decision every 4.6 minutes. No row may vanish between two of them."""
    c, s = env
    start(c, "demo-day-de-evening")
    for _ in range(238):
        s.runner.clock.advance(277)
        s.tick()
        if s.status.state != "playing":
            break
        v = video(s)
        assert all(m["state"] != "none" for m in v["machines"]), v["clock"]
    assert machine(video(s), "Washer")["start"][:2] == "14"


def test_the_stream_sends_every_change(env):
    c, s = env
    with c.websocket_connect("/v1/demo/video/stream") as ws:
        assert ws.receive_json()["state"] == "idle"
        start(c, "sunny")
        v = ws.receive_json()
        assert v["state"] == "playing" and v["clock"] == "05:30" and v["speed"] > 0
        s.advance(90)
        assert ws.receive_json()["clock"] == "07:00"


def test_cloud_cover_and_a_day_with_its_dips_filled_in():
    assert cloud_cover(4.0, 4.1, 6.0) == 0                     # the curves' own steps are not a cloud
    assert cloud_cover(1.0, 4.0, 6.0) == 0.75
    assert cloud_cover(0.0, 0.3, 6.0) is None                  # dusk: too little sun to tell
    assert dents_filled([0, 1, 3, 2, 5, 4, 1, 2, 0]) == [0, 1, 3, 3, 5, 4, 2, 2, 0]
