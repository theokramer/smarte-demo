"""What the video page needs to remember while a day runs. The engine only knows the present: a decision and a plan.

The Watch is fed every decision and keeps three things, all read off the engine and none of them a decision of its own:
  * each machine's line: when it was first planned, where a new plan moved it, when it really ran
  * the sun that really came, slot by slot (the day strip shows it next to the forecast for the rest of the day)
  * a calm "now": what the house mostly did over the last 20 minutes, so a caption doesn't flicker when the sun and the
    house's needs are close to each other
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

from smarte.clock import elapsed
from smarte.config import Config
from smarte.controller import EPS, Decision
from smarte.planner import Plan, floor_slot
from smarte.story import MOVED

WINDOW = timedelta(minutes=20)      # the calm "now" looks back this far
SWITCH = 0.6                        # … and changes when something else took this share of it
DROP = 0.4                          # … and a side note ("we sell what's left") ends below this share
CAR_KW = 0.5                        # the car takes at least this much sun before the caption is about the car
JUMP = timedelta(hours=1)           # a gap this long between two decisions is a jump: nothing before it counts


@dataclass
class Line:
    """One machine today."""
    name: str
    state: str = "none"                       # none | planned | waiting | running | done
    planned: Optional[datetime] = None        # the plan's start right now
    told: Optional[datetime] = None           # the start the list last showed as "the plan" (moves in steps ≥ MOVED)
    moved_from: Optional[datetime] = None     # where it was planned before the last move
    moved_at: Optional[datetime] = None
    first: Optional[datetime] = None          # the first plan of the day
    sunny: bool = False                       # planned for sunshine (else for cheap power or its deadline)
    waits_for: str = ""                       # sun | someone | quiet
    start: Optional[datetime] = None          # when it really ran
    end: Optional[datetime] = None
    on_sun: Optional[bool] = None             # it started on sunshine


def now_key(d: Decision) -> str:
    """The one thing the house does with its power right now."""
    car = d.codes.get("car")
    if d.ev_discharge_kw > EPS:
        return "car_powers"
    if car in ("grid", "grid_free"):
        return "car_grid"
    if d.grid_import_kw > EPS:
        return "buy"
    if d.ev_charge_kw >= CAR_KW:
        return "car_sun"
    if d.curtailed_kw > EPS:
        return "throttle"
    return "sun"


def now_tags(d: Decision, plan: Plan) -> frozenset:
    """Everything else that is true this minute (the caption's second line and the three status chips)."""
    tags = {f"{k}={d.codes[k]}" for k in ("car", "water", "climate") if k in d.codes}
    if d.grid_export_kw > EPS:
        tags.add("sell")
    if d.solar_kw < 0.3:
        tags.add("no_sun")
    if d.buy <= plan.cheap_price:
        tags.add("cheap")
    if d.buy >= plan.expensive_price:
        tags.add("pricey")
    if d.sell <= 0:
        tags.add("free")
    return frozenset(tags)


class Watch:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.day: Optional[date] = None
        self.first_seen: Optional[datetime] = None        # the first decision of this day
        self.lines: dict[str, Line] = {}
        self.sun: dict[datetime, list] = {}               # slot start -> [sum of kW, count]
        self.pricey: set[datetime] = set()                # slots that were expensive hours
        self.car_start: Optional[float] = None            # how full the car was when this day began (0..1)
        self.key: Optional[str] = None                    # the calm "now"
        self._win: deque = deque()                        # (time, key, tags)
        self._on: set[str] = set()                        # side notes that hold right now
        self._code: dict[str, str] = {}                   # device -> what it mostly does
        self._last: Optional[datetime] = None

    # ----- feeding -----
    def feed(self, d: Decision, plan: Plan, state) -> None:
        if self._last is not None and abs(elapsed(self._last, d.time)) > JUMP:
            self._win.clear()
            self._on.clear()
            self._code.clear()
            self.key = None
        self._last = d.time
        if d.time.date() != self.day:                     # a new day: its own lines and its own strip
            self.day, self.first_seen = d.time.date(), d.time
            self.lines = {a.name: Line(a.name) for a in self.cfg.appliances}
            self.sun, self.pricey = {}, set()
            self.car_start = d.ev_soc
        slot = floor_slot(d.time)
        acc = self.sun.setdefault(slot, [0.0, 0])
        acc[0] += d.solar_kw
        acc[1] += 1
        if d.buy >= plan.expensive_price:
            self.pricey.add(slot)
        for a in self.cfg.appliances:
            self._machine(a, d, plan, state.jobs.get(a.name))
        self._calm(d, plan)

    def _machine(self, a, d: Decision, plan: Plan, job) -> None:
        ln, jp = self.lines[a.name], plan.jobs.get(a.name)
        if job is not None and job.state == "running":
            ln.state, ln.start, ln.end, ln.waits_for = "running", job.start, job.end, ""
            if a.name in d.started:
                ln.on_sun = d.started[a.name]
        elif jp is not None:
            ln.planned, ln.sunny = jp.start, jp.sunny
            ln.first = ln.first or jp.start
            if ln.told is None:
                ln.told = jp.start
            elif abs(elapsed(ln.told, jp.start)) >= MOVED:    # the same step that makes a story of it
                ln.moved_from, ln.moved_at, ln.told = ln.told, d.time, jp.start
            text = d.devices.get(a.name, "")
            ln.state = "waiting" if text.startswith("waiting") else "planned"
            ln.waits_for = ("sun" if "for the sun" in text else "quiet" if "quiet hours" in text else
                            "someone" if "someone" in text else "") if ln.state == "waiting" else ""
        elif job is not None and job.state == "done" and job.cycle == d.time.date():
            ln.state, ln.start, ln.end = "done", job.start, job.end
        elif ln.state != "planned" or not ((job is not None and job.state == "waiting") or a.after in self.lines
                                           and self.lines[a.after].state == "planned"):
            # (just loaded on a fast day: the plan made this very tick doesn't have it yet, the next one does)
            ln.state = "none"

    def _calm(self, d: Decision, plan: Plan) -> None:
        self._win.append((d.time, now_key(d), now_tags(d, plan)))
        while len(self._win) > 1 and elapsed(self._win[0][0], d.time) > WINDOW:
            self._win.popleft()
        keys, tags, total = self._weights()
        top, weight = keys.most_common(1)[0]
        if self.key is None or (top != self.key and weight >= SWITCH * total):
            self.key = top
        # side notes and device codes switch the same calm way: on above SWITCH, off below DROP, else as they were
        first = len(self._win) == 1
        for tag, w in tags.items():
            device, _, code = tag.partition("=")
            if code:
                if first or (w >= SWITCH * total and self._code.get(device) != code):
                    self._code[device] = code
            elif first or w >= SWITCH * total:
                self._on.add(tag)
        self._on = {t for t in self._on if tags[t] > DROP * total}

    def _weights(self) -> tuple[Counter, Counter, float]:
        """How long each key and each tag held in the window (seconds)."""
        items = list(self._win)
        held = [max(1.0, elapsed(a[0], b[0]).total_seconds()) for a, b in zip(items, items[1:])]
        held.append(held[-1] if held else 60.0)           # the newest one counts like the step before it
        keys, tags = Counter(), Counter()
        for (_, key, tg), w in zip(items, held):
            keys[key] += w
            for t in tg:
                tags[t] += w
        return keys, tags, sum(held)

    # ----- reading -----
    def mostly(self, tag: str) -> bool:
        """True if this side note (sell | no_sun | cheap | pricey | free) held for most of the last 20 minutes."""
        return tag in self._on

    def code(self, device: str, default: str = "off") -> str:
        """The code a device (car | water | climate) mostly had over the last 20 minutes."""
        return self._code.get(device, default)

    def sun_seen(self, slot: datetime) -> Optional[float]:
        acc = self.sun.get(slot)
        return acc[0] / acc[1] if acc and acc[1] else None
