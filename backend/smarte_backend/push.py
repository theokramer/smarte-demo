"""Notifications at story moments (docs/SPEC.md §6.5). Demo: `xcrun simctl push booted <bundle-id> payload.json`
puts them on the iOS Simulator. Rules: at most 3 a day besides the morning plan, none in quiet hours (simulated time).
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import threading
from datetime import date
from typing import Callable, Optional

from smarte.config import in_any
from smarte.story import StoryEvent
from smarte.today import NAMES

log = logging.getLogger(__name__)
BUNDLE_ID = "app.smarte.demo"
MAX_PER_DAY = 3


def text_for(st: StoryEvent, lang: str = "en") -> Optional[tuple[str, str, str]]:
    """(title, body, deep link) for a story that should reach the phone, else None."""
    de = lang == "de"
    if st.push == "morning_plan":
        return ("Dein Plan für heute" if de else "Your plan for today"), st.detail, "smarte://today"
    if st.push == "start_now":
        machine = st.effect["label"].replace("THE ", "").replace(" STARTS", "").replace(" CAN START", "")
        name = machine.split(",")[-1].strip().lower()
        sun = "sun" in st.cause["kind"] or "sunshine" in st.detail
        body = (f"Gute Zeit für: {name} — die Sonne deckt es." if de else
                f"Good time to start the {name} — the sun covers it.") if sun else \
               (f"Jetzt {name} starten." if de else f"Time to start the {name}.")
        return ("Jetzt starten" if de else "Start now"), body, f"smarte://today/{name}"
    if st.push == "plan_changed":
        name = st.effect["kind"]
        old, new = st.effect["value"].split(" → ")
        de_name = NAMES["de"].get(name.capitalize(), name.capitalize())
        body = (f"Neue Wettervorhersage: {de_name} startet um {new} statt um {old}." if de else
                f"New forecast: the {name} starts at {new} instead of {old}.")
        return ("Plan geändert" if de else "Plan changed"), body, f"smarte://today/{name}"
    return None


class Pusher:
    def __init__(self, cfg_getter: Callable, enabled: Optional[bool] = None, sender: Optional[Callable] = None):
        self.cfg_getter = cfg_getter
        self.enabled = shutil.which("xcrun") is not None if enabled is None else enabled
        self.sender = sender or self._simctl
        self.sent: list[dict] = []
        self._count: dict[date, int] = {}

    def __call__(self, st: StoryEvent) -> None:
        cfg = self.cfg_getter()
        msg = text_for(st)
        if not msg or not self.enabled:
            return
        if st.push != "morning_plan":
            if cfg and in_any(cfg.routine.quiet_hours, st.t):
                return
            n = self._count.get(st.t.date(), 0)
            if n >= MAX_PER_DAY:
                return
            self._count[st.t.date()] = n + 1
        title, body, link = msg
        payload = {"aps": {"alert": {"title": title, "body": body}, "sound": "default"},
                   "kind": st.push, "deep_link": link, "story_id": st.id}
        self.sent.append(payload)
        threading.Thread(target=self.sender, args=(payload,), daemon=True).start()

    @staticmethod
    def _simctl(payload: dict) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(payload, f)
        r = subprocess.run(["xcrun", "simctl", "push", "booted", BUNDLE_ID, f.name], capture_output=True, text=True)
        if r.returncode != 0:
            log.info("simctl push skipped: %s", (r.stderr or r.stdout).strip()[:200])
