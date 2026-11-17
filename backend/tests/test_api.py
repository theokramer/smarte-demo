"""Backend API: auth, onboarding, starting a day from the app, live frames, stories, controls, pushes."""
import pytest
from fastapi.testclient import TestClient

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
