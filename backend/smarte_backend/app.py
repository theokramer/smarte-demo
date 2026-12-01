"""SmartE backend (docs/SPEC.md §6): REST `/v1`, live WebSockets, demo control, the Director at `/director` and the
video page at `/video`.

Run:  python -m smarte_backend                 (demo mode, simulated Arduino, http://localhost:8000)
      python -m smarte_backend --port auto     (the real Arduino on USB)
OpenAPI docs: http://localhost:8000/docs
"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from smarte.config import load_config

from . import place as places
from . import video, views
from .inputs import inputs as live_inputs
from .db import DEMO_HOME_ID, Appliance, DailySavings, Home, PushToken, home_dict, make_db
from .push import Pusher
from .session import INJECT, LIVE, DemoSession

STATIC = Path(__file__).parent / "static"
ROOT = Path(__file__).resolve().parents[2]
DEMO_TOKEN = "smarte-demo-token"
STREAM_EVERY_S = 0.5          # ≤ 2 frames per second (§6.3)
VIDEO_EVERY_S = 0.2           # the video page follows every decision (the engine makes 4 a second)


# ---------- request bodies ----------

class NewHome(BaseModel):
    address: str
    lat: float
    lon: float
    name: Optional[str] = None


class SolarIn(BaseModel):
    panels: Optional[int] = None
    kw: Optional[float] = None
    direction: Optional[str] = None


class InstallDate(BaseModel):
    install_date: str          # before_2023 | 2023_or_later | unknown


class PriceType(BaseModel):
    price_type: str            # tou | flat | unknown | dynamic


class ApplianceIn(BaseModel):
    kind: str
    name: Optional[str] = None
    start: str = "manual"
    details: dict = {}


class AppliancesIn(BaseModel):
    appliances: list[ApplianceIn]


class AppliancePatch(BaseModel):
    start: Optional[str] = None
    name: Optional[str] = None
    details: Optional[dict] = None


class RoutineIn(BaseModel):
    pattern: str               # mostly_home | mostly_away | changes
    leave: Optional[str] = None
    back: Optional[str] = None
    quiet_hours: Optional[str] = None


class NotificationsIn(BaseModel):
    morning_plan: Optional[str] = "07:30"
    enabled: list[str] = ["morning_plan", "start_now"]


class PushTokenIn(BaseModel):
    token: str
    platform: str = "ios"


class LivePlace(BaseModel):
    lat: float
    lon: float
    timezone: str


class Control(BaseModel):
    action: str                # start | play | pause | speed | jump_to | next_chapter | prev_chapter | inject | reset
    value: Optional[Any] = None


# ---------- the app ----------

def create_app(session: Optional[DemoSession] = None, db_url: Optional[str] = None,
               pusher: Optional[Pusher] = None, autostart: Optional[str] = None) -> FastAPI:
    demo_mode = os.environ.get("SMARTE_MODE", "demo") == "demo"
    maker = make_db(db_url or os.environ.get("SMARTE_DB", "sqlite:///smarte_backend.sqlite"))
    if session is None:
        port = os.environ.get("SMARTE_PORT") or None
        day_s = float(os.environ["SMARTE_DAY_SECONDS"]) if os.environ.get("SMARTE_DAY_SECONDS") else None
        session = DemoSession(port=None if port in (None, "", "none") else port, day_seconds=day_s)
    pusher = pusher or Pusher(lambda: session.runner.cfg if session.runner else None)

    def on_story(st):
        pusher(st)
        if st.kind == "end_of_day" and session.runner and session.runner.compare.today:
            t = session.runner.compare.today
            with maker() as db:
                db.add(DailySavings(home_id=DEMO_HOME_ID, day=t.day, scenario=session.status.scenario,
                                    saved=round(t.saved, 2), baseline_cost=round(t.baseline_cost, 2),
                                    smarte_cost=round(t.smarte_cost, 2)))
                db.commit()
    session.on_story = on_story
    @asynccontextmanager
    async def lifespan(_app):
        yield
        session.close()                      # stop the day, let go of the Arduino

    app = FastAPI(title="SmartE", version="0.3", description="SmartE backend: homes, plans, live state, demo control",
                  lifespan=lifespan)
    app.state.session, app.state.pusher, app.state.db = session, pusher, maker
    plan_marks: dict[str, str] = {}

    start_key = autostart if autostart is not None else os.environ.get("SMARTE_AUTOSTART", "")
    if start_key:
        session.start(start_key)

    def db() -> Session:
        with maker() as s:
            yield s

    def auth(authorization: Optional[str] = Header(None)) -> str:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if demo_mode and token == DEMO_TOKEN:
            return DEMO_HOME_ID
        raise HTTPException(401, "missing or wrong token (demo: POST /v1/auth/demo)")

    def get_home(home_id: str, s: Session) -> Home:
        h = s.get(Home, home_id)
        if not h:
            raise HTTPException(404, "no such home")
        return h

    def live_home(home_id: str) -> None:
        if home_id != DEMO_HOME_ID:
            raise HTTPException(409, "only the demo home has a live engine so far")

    # ----- pages -----
    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/director")

    @app.get("/director", response_class=HTMLResponse, include_in_schema=False)
    def director():
        return (STATIC / "director.html").read_text(encoding="utf-8")

    @app.get("/video", response_class=HTMLResponse, include_in_schema=False)
    def video_page():
        return (STATIC / "video.html").read_text(encoding="utf-8")

    @app.get("/inputs", response_class=HTMLResponse, include_in_schema=False)
    def inputs_page():
        return (STATIC / "inputs.html").read_text(encoding="utf-8")

    @app.get("/v1/live/inputs")
    def get_live_inputs():
        """What the live engine is being told right now and how fresh it is (read-only, for the page `/inputs`)."""
        return live_inputs(session)

    @app.post("/v1/live/place")
    def set_live_place(body: LivePlace):
        """This computer's location, from the button on `/inputs`. A running live house starts again there."""
        if not demo_mode or session.find_place is None:
            raise HTTPException(403, "the live home's place is fixed")
        try:
            places.save(places.check(body.lat, body.lon, body.timezone), session.place_file)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if session.live:
            session.start(LIVE)
        return live_inputs(session)

    # ----- auth -----
    @app.post("/v1/auth/demo")
    def auth_demo():
        if not demo_mode:
            raise HTTPException(403, "demo mode only")
        return {"token": DEMO_TOKEN, "home_id": DEMO_HOME_ID}

    @app.post("/v1/auth/apple")
    def auth_apple():
        raise HTTPException(501, "Sign in with Apple comes with the production setup; use /v1/auth/demo")

    # ----- onboarding -----
    @app.post("/v1/homes")
    def new_home(body: NewHome, _: str = Depends(auth), s: Session = Depends(db)):
        us = -130 < body.lon < -60
        h = Home(name=body.name or "My home", address=body.address, lat=body.lat, lon=body.lon,
                 country="US" if us else "DE", currency="$" if us else "€",
                 timezone="America/Los_Angeles" if us else "Europe/Berlin",
                 utility="PG&E" if us else "E.ON", onboarding_step=2)
        s.add(h)
        s.commit()
        return home_dict(h)

    @app.get("/v1/homes/{home_id}")
    def read_home(home_id: str, _: str = Depends(auth), s: Session = Depends(db)):
        return home_dict(get_home(home_id, s))

    @app.get("/v1/homes/{home_id}/solar-estimate")
    def solar_estimate(home_id: str, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        kw = h.solar.get("kw", 6.0)
        return {"panels": h.solar.get("panels", round(kw / 0.4)), "kw": kw, "direction": h.solar.get("direction", "south"),
                "image_url": None}

    @app.put("/v1/homes/{home_id}/solar")
    def put_solar(home_id: str, body: SolarIn, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        h.solar = {**h.solar, **body.model_dump(exclude_none=True)}
        if body.panels and not body.kw:
            h.solar["kw"] = round(body.panels * 0.4, 1)
        h.onboarding_step = max(h.onboarding_step, 3)
        s.commit()
        return home_dict(h)

    @app.put("/v1/homes/{home_id}/solar/install-date")
    def put_install(home_id: str, body: InstallDate, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        if body.install_date not in ("before_2023", "2023_or_later", "unknown"):
            raise HTTPException(422, "install_date: before_2023 | 2023_or_later | unknown")
        if h.country == "US":
            export = "NEM 2.0 (net metering)" if body.install_date == "before_2023" else "Net Billing (NEM 3.0)"
            text = ("You get close to the full price for what you send to the grid." if body.install_date == "before_2023"
                    else "What you send to the grid earns about 4¢, what you buy costs about 39¢. Using it yourself pays.")
        else:
            export = "EEG feed-in"
            text = "Du bekommst etwa 8 ct für jede Kilowattstunde, die du einspeist. Selbst nutzen spart 35 ct."
        h.solar = {**h.solar, "install_date": body.install_date, "export_type": export}
        h.onboarding_step = max(h.onboarding_step, 4)
        s.commit()
        return {"export_type": export, "what_this_means": text}

    @app.put("/v1/homes/{home_id}/tariff/price-type")
    def put_price_type(home_id: str, body: PriceType, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        if body.price_type not in ("tou", "flat", "unknown", "dynamic"):
            raise HTTPException(422, "price_type: tou | flat | unknown | dynamic")
        h.tariff = {**h.tariff, "price_type": body.price_type}
        h.onboarding_step = max(h.onboarding_step, 5)
        s.commit()
        return home_dict(h)

    @app.get("/v1/homes/{home_id}/value-of-sunshine")
    def value_of_sunshine(home_id: str, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        cfg = load_config(ROOT / "engine/config" / ("california.yaml" if h.country == "US" else "germany.yaml"))
        exp, imp = cfg.prices["export"], cfg.prices["import"]
        sell = exp.get("eeg_rate") or exp.get("flat") or 0.04
        use = imp.get("fixed") or 0.35
        if h.country == "US":
            sell, use = 0.04, 0.39                       # NEM 3.0 average export vs. peak import (SPEC §1)
        de = h.country == "DE"
        unit = (lambda x: f"{round(x * 100)} ct") if de else (lambda x: f"{round(x * 100)}¢")
        return {"sell_price": sell, "use_price": use, "ratio": round(use / sell, 1),
                "sell_text": unit(sell), "use_text": unit(use),
                "explanation": (f"{unit(sell)} wenn du verkaufst · {unit(use)} wenn du es selbst nutzt" if de else
                                f"{unit(sell)} if you sell it · {unit(use)} if you use it")}

    @app.put("/v1/homes/{home_id}/appliances")
    def put_appliances(home_id: str, body: AppliancesIn, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        h.appliances.clear()
        for a in body.appliances:
            h.appliances.append(Appliance(kind=a.kind, name=a.name or a.kind.replace("_", " ").title(), start=a.start,
                                          details=a.details))
        h.onboarding_step = max(h.onboarding_step, 8)
        s.commit()
        return home_dict(h)

    @app.patch("/v1/appliances/{appliance_id}")
    def patch_appliance(appliance_id: str, body: AppliancePatch, _: str = Depends(auth), s: Session = Depends(db)):
        a = s.get(Appliance, appliance_id)
        if not a:
            raise HTTPException(404, "no such appliance")
        if body.start and body.start not in ("smart", "timer", "manual"):
            raise HTTPException(422, "start: smart | timer | manual")
        for k, v in body.model_dump(exclude_none=True).items():
            setattr(a, k, v)
        s.commit()
        return {"id": a.id, "kind": a.kind, "name": a.name, "start": a.start, "details": a.details}

    @app.put("/v1/homes/{home_id}/routine")
    def put_routine(home_id: str, body: RoutineIn, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        h.routine = body.model_dump(exclude_none=True)
        h.onboarding_step = max(h.onboarding_step, 9)
        s.commit()
        return home_dict(h)

    @app.put("/v1/homes/{home_id}/notifications")
    def put_notifications(home_id: str, body: NotificationsIn, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        h.notifications = body.model_dump()
        h.onboarding_step = max(h.onboarding_step, 10)
        s.commit()
        return home_dict(h)

    @app.post("/v1/push-tokens")
    def push_token(body: PushTokenIn, home_id: str = Depends(auth), s: Session = Depends(db)):
        s.merge(PushToken(token=body.token, home_id=home_id, platform=body.platform))
        s.commit()
        return {"ok": True}

    @app.get("/v1/homes/{home_id}/first-plan")
    def first_plan(home_id: str, _: str = Depends(auth), s: Session = Depends(db)):
        h = get_home(home_id, s)
        h.onboarding_step = 11
        s.commit()
        t = views.today(session) if home_id == DEMO_HOME_ID else {"ready": False}
        best = next((x for x in t.get("timeline", {}).get("segments", []) if x["kind"] == "sunny"), None)
        return {"ready": True, "best_time": f"{best['start']}–{best['end']}" if best else None,
                "headline": "Du bist startklar!" if h.country == "DE" else "You're all set!",
                "expected_savings_text": t.get("savings", {}).get("expected_text")}

    # ----- daily use -----
    @app.get("/v1/homes/{home_id}/today")
    def get_today(home_id: str, lang: Optional[str] = None, _: str = Depends(auth)):
        live_home(home_id)
        return views.today(session, lang)

    @app.get("/v1/homes/{home_id}/week")
    def get_week(home_id: str, lang: Optional[str] = None, _: str = Depends(auth)):
        live_home(home_id)
        return views.week(session, lang)

    @app.get("/v1/homes/{home_id}/savings")
    def get_savings(home_id: str, period: str = "month", lang: Optional[str] = None, _: str = Depends(auth),
                    s: Session = Depends(db)):
        live_home(home_id)
        out = views.savings(session, lang)
        rows = s.query(DailySavings).filter_by(home_id=home_id).order_by(DailySavings.id).all()
        out["finished_days"] = [{"date": r.day.isoformat(), "scenario": r.scenario, "saved": r.saved} for r in rows]
        return out

    @app.post("/v1/plan-items/{item_id}/{what}")
    def mark_item(item_id: str, what: str, _: str = Depends(auth)):
        if what not in ("done", "remind"):
            raise HTTPException(404, "done | remind")
        plan_marks[item_id] = what
        return {"id": item_id, "marked": what}

    # ----- demo -----
    @app.post("/v1/demo/control")
    def demo_control(body: Control):
        if not demo_mode:
            raise HTTPException(403, "demo mode only")
        try:
            session.control(body.action, body.value)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return views.frame(session)

    @app.get("/v1/demo/state")
    def demo_state():
        return {"frame": views.frame(session), "stories": session.stories[-30:], "scenarios": views.scenarios(session),
                "inject": list(INJECT), "push": app.state.pusher.sent[-10:]}

    @app.get("/v1/demo/video")
    def demo_video():
        """Everything the video page shows right now (the page itself listens to /v1/demo/video/stream)."""
        return video.video(session)

    @app.websocket("/v1/demo/video/stream")
    async def video_stream(ws: WebSocket):
        await ws.accept()
        sent = None
        try:
            while True:
                mark = (session.version, session.status.state, session.status.scenario)
                if mark != sent:
                    sent = mark
                    with session.lock:
                        out = video.video(session)
                    await ws.send_json(out)
                await asyncio.sleep(VIDEO_EVERY_S)
        except (WebSocketDisconnect, RuntimeError):
            return

    async def stream(ws: WebSocket) -> None:
        await ws.accept()
        sent_version, sent_stories = -1, 0
        await ws.send_json({"type": "hello", "frame": views.frame(session), "stories": session.stories[-20:]})
        sent_version, sent_stories = session.version, len(session.stories)
        try:
            while True:
                await asyncio.sleep(STREAM_EVERY_S)
                if len(session.stories) < sent_stories:          # a new day started
                    sent_stories = 0
                for st in session.stories[sent_stories:]:
                    await ws.send_json({"type": "story", "story": st})
                sent_stories = len(session.stories)
                if session.version != sent_version:
                    sent_version = session.version
                    await ws.send_json({"type": "frame", "frame": views.frame(session)})
        except (WebSocketDisconnect, RuntimeError):
            return

    @app.websocket("/v1/homes/{home_id}/live")
    async def live(ws: WebSocket, home_id: str):
        if home_id != DEMO_HOME_ID:
            await ws.close(code=4404)
            return
        await stream(ws)

    @app.websocket("/v1/demo/stream")
    async def demo_stream(ws: WebSocket):
        await stream(ws)

    return app

