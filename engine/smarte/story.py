"""Stories for the Director (docs/SPEC.md §8.3): compare consecutive decisions and say, in plain words, what caused what.

Every story comes from a real engine decision. A lasting effect (car charging, heat pump resting, …) becomes a story
only after it has held for 10 simulated minutes; discrete things (a machine starts, someone comes home) fire at once.
The words describe what really happened, so a caption can differ from the table in the spec when the world differs.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Callable, Optional

from .clock import elapsed
from .config import Config
from .controller import EPS, Decision
from .house import next_back, next_departure
from .planner import Plan
from .today import cents, money, morning_text

DEBOUNCE = timedelta(minutes=10)
GAP = timedelta(minutes=5)  # a condition that hasn't been told yet starts over after a gap this long
CLOUD_WINDOW = timedelta(minutes=30)
CLOUD_DROP = 0.4            # the sun falls by more than this share within half an hour
MOVED = timedelta(minutes=30)   # a machine's planned start moves at least this far before it's a story
END_OF_DAY = time(22, 0)
MORNING_AFTER_WAKE = timedelta(minutes=30)
ONCE_A_DAY = {"water_sun", "car_sun", "morning_plan", "end_of_day"}
# A day has a handful of headline moments (severity "story" or "big"): the morning plan, a machine starting, a surprise
# cloud, a new forecast, selling paying nothing, the car powering the house, the day's savings. Everything else is true
# and logged, but quiet (severity "info"): the Director's big caption and the phone only show the headline moments.
REARM = {"car_powers": timedelta(hours=2), "hp_rest": timedelta(hours=2), "buy": timedelta(hours=1),
         "car_sun": timedelta(hours=1)}   # how long a story must be over before it can be told again (default DEBOUNCE)


@dataclass
class StoryEvent:
    id: str
    t: datetime
    kind: str
    cause: dict                  # {kind, label, value}
    effect: dict                 # {kind, label, value}
    caption: str                 # CAUSE ► EFFECT
    detail: str                  # one line with the numbers
    highlight: list[str]         # house parts, LEDs ("L5"), "phone"
    severity: str = "story"      # story | info | big
    phone_screen: Optional[str] = None
    push: Optional[str] = None   # notification kind (§6.5)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["t"] = self.t.isoformat(timespec="minutes")
        return d


def _ev(kind: str, cause: tuple, effect: tuple, detail: str, highlight: list[str], **kw) -> dict:
    """Story parts; cause/effect = (kind, label, value)."""
    c = dict(zip(("kind", "label", "value"), cause))
    e = dict(zip(("kind", "label", "value"), effect))
    caption = c["label"] if not e["label"] else f"{c['label']} ► {e['label']}"
    return dict(kind=kind, cause=c, effect=e, caption=caption, detail=detail, highlight=highlight, **kw)


class StoryTeller:
    """Feed it every decision; it returns the stories that became true at that moment."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.events: list[StoryEvent] = []
        self.prev: Optional[Decision] = None
        self._since: dict[str, datetime] = {}       # lasting condition -> true since
        self._off: dict[str, datetime] = {}         # … false since (it re-arms after DEBOUNCE)
        self._fired: set[str] = set()
        self._before: dict[str, Decision] = {}      # the decision just before a condition started
        self._daily: dict[str, date] = {}
        self._sun: deque = deque()                  # (time, kW) over the last half hour
        self._plan: Optional[Plan] = None           # the plan before this one
        self._moved: dict[str, datetime] = {}       # machine -> when its move was last told
        self._n = 0

    # ----- helpers -----
    def _kw(self, x: float) -> str:
        return f"{x:.1f} kW"

    def _ct(self, price: float) -> str:
        return cents(self.cfg, price)

    def _emit(self, d: Decision, parts: dict) -> StoryEvent:
        self._n += 1
        ev = StoryEvent(id=f"{d.time:%H%M}-{parts['kind']}-{self._n}", t=d.time, **parts)
        self.events.append(ev)
        if parts["kind"] in ONCE_A_DAY:
            self._daily[parts["kind"]] = d.time.date()
        return ev

    def _crossed(self, d: Decision, at: time) -> bool:
        if self.prev is None or self.prev.time.date() != d.time.date():
            return False
        t = d.time.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        return self.prev.time < t <= d.time

    # ----- main -----
    def feed(self, d: Decision, plan: Plan, today=None) -> list[StoryEvent]:
        """`today`: the fair count so far (baseline.DaySavings), for the end-of-day story."""
        out: list[StoryEvent] = []
        p = self.prev
        if p is not None and elapsed(p.time, d.time) > timedelta(hours=1):
            p = self.prev = None                    # a jump: nothing before it counts as a cause
            self._since.clear(); self._off.clear(); self._fired.clear(); self._sun.clear()
            self._plan = None
        old, self._plan = self._plan, plan
        moved = self._plan_moved(d, old, plan) if old is not None and old is not plan else None
        for parts in ([moved] if moved else []) + self._discrete(d, p, plan, today):
            if parts["kind"] in ONCE_A_DAY and self._daily.get(parts["kind"]) == d.time.date():
                continue
            out.append(self._emit(d, parts))

        now = self._lasting(d, plan)
        for kind, build in now.items():
            self._off.pop(kind, None)
            if kind not in self._since:
                self._since[kind] = d.time
                if p is not None:
                    self._before[kind] = p
            if kind in self._fired or elapsed(self._since[kind], d.time) < DEBOUNCE:
                continue
            if kind in ONCE_A_DAY and self._daily.get(kind) == d.time.date():
                continue
            parts = build()
            if parts:
                self._fired.add(kind)
                out.append(self._emit(d, parts))
        for kind in list(self._since):
            if kind in now:
                continue
            self._off.setdefault(kind, d.time)
            wait = REARM.get(kind, DEBOUNCE) if kind in self._fired else GAP
            if elapsed(self._off[kind], d.time) >= wait:
                for m in (self._since, self._off, self._before):
                    m.pop(kind, None)
                self._fired.discard(kind)

        self._sun.append((d.time, d.solar_kw))
        while self._sun and elapsed(self._sun[0][0], d.time) > CLOUD_WINDOW:
            self._sun.popleft()
        self.prev = d
        return out

    # ----- the forecast changed and the plan with it -----
    def _plan_moved(self, d: Decision, old: Plan, new: Plan) -> Optional[dict]:
        """A machine's planned start moved because the weather service now promises different sun for it."""
        cfg = self.cfg
        was_sun, now_sun = ({s.start: s.solar_kw for s in pl.slots} for pl in (old, new))

        def promised(sun: dict, start: datetime, minutes: int) -> Optional[float]:
            """Average sun a forecast promises for a run from `start` (only the slots both plans cover)."""
            v = [sun[t] for t in sun if start <= t < start + timedelta(minutes=minutes) and t in was_sun and t in now_sun]
            return sum(v) / len(v) if v else None

        moves = [(a, old.jobs[a.name], new.jobs[a.name]) for a in cfg.appliances
                 if a.name in old.jobs and a.name in new.jobs and a.name not in d.started
                 and abs(new.jobs[a.name].start - old.jobs[a.name].start) >= MOVED]
        for a, was, jp in moves:
            if a.name in self._moved and elapsed(self._moved[a.name], d.time) < timedelta(hours=1):
                continue
            # the sun promised for the old run and for the new one, before and after the new forecast
            change = [(b, c) for b, c in ((promised(was_sun, t, a.minutes), promised(now_sun, t, a.minutes))
                                          for t in (was.start, jp.start)) if b is not None and c is not None]
            if not any(abs(c - b) >= 0.5 * a.kw for b, c in change):
                continue                              # it moved for another reason (someone left, a price, …)
            before, after = change[0]
            n, N = a.name.lower(), a.name.upper()
            at = lambda t: f"{t:%H:%M}" + ("" if t.date() == d.time.date() else " TOMORROW")
            later = jp.start > was.start
            if later:
                enough = next((s.start for s in new.slots if s.start >= was.start
                               and s.solar_kw - s.fixed_kw - s.climate_kw >= 0.5 * a.kw), None)
                cause = f"NEW FORECAST: SUN ONLY FROM {at(enough)}" if enough else "NEW FORECAST: THE CLOUDS STAY"
                effect = f"THE {N} WAITS UNTIL {at(jp.start)}" if jp.sunny else f"THE {N} MOVES TO {at(jp.start)}"
            else:
                cause = f"NEW FORECAST: SUN ALREADY AT {at(jp.start)}"
                effect = f"THE {N} MOVES UP TO {at(jp.start)}"
            then = "the sun covers it then" if jp.sunny else "power is cheapest then"
            also = "".join(f" · the {b.name.lower()} follows at {at(j.start).lower()}" for b, _, j in moves if b is not a)
            for b, _, _ in moves:
                self._moved[b.name] = d.time
            return _ev("replan", ("sun", cause, self._kw(after)), (n, effect, f"{was.start:%H:%M} → {jp.start:%H:%M}"),
                       f"the {n} was planned for {was.start:%H:%M} · the forecast promised {self._kw(before)} from the roof "
                       f"for it, now {self._kw(after)} · new start {at(jp.start).lower()}, {then}{also}",
                       ["sun", n, "phone"], phone_screen="Today·Now", push="plan_changed")
        return None

    # ----- things that happen at one moment -----
    def _discrete(self, d: Decision, p: Optional[Decision], plan: Plan, today) -> list[dict]:
        cfg, out, told = self.cfg, [], set()
        if p is not None and d.home and not p.home:
            effects: list[str] = []
            hl = ["home"] + ([f"L{cfg.home_led}"] if cfg.home_led else [])
            if any(on for led, on in d.outputs.leds.items() if any(r.led == led for r in cfg.rooms)):
                effects.append("LIGHTS ON")
                hl.append("rooms")
            push = None
            for a in cfg.appliances:
                if a.start == "manual" and p.devices.get(a.name, "").startswith("waiting — needs someone"):
                    effects.append(f"THE {a.name.upper()} STARTS" if a.name in d.started else f"{a.name.upper()} CAN START")
                    if a.name in d.started:
                        told.add(a.name)
                    hl += [a.name.lower()] + ([f"L{a.led}"] if a.led else [])
                    push = "start_now"
            if not effects:
                effects.append(f"THE HOUSE IS AT {d.indoor_c:.0f} °C")
                hl.append("heat_pump")
            sun = (f"{self._kw(d.solar_kw)} from the roof, the {', '.join(n.lower() for n in told)} "
                   f"{'runs on sunshine' if all(d.started[n] for n in told) else 'starts'} · " if told else "")
            out.append(_ev("home", ("home", "YOU'RE HOME", "yes"), ("house", ", ".join(effects), ""),
                           f"{sun}inside {d.indoor_c:.1f} °C · outside {d.t_out:.0f} °C", hl, phone_screen="Today·Now",
                           push=push))
        for name, on_sun in d.started.items():
            if name in told:
                continue
            a = cfg.appliance(name)
            n = name.upper()
            end = d.time + timedelta(minutes=a.minutes)
            if on_sun:
                cause = ("sun", "ENOUGH SUN", self._kw(d.solar_kw))
                detail = f"{self._kw(d.solar_kw)} from the roof, the {name.lower()} needs {self._kw(a.kw)} · done {end:%H:%M}"
            elif d.buy <= plan.cheap_price:
                cause = ("price", "POWER IS CHEAP NOW", self._ct(d.buy))
                detail = f"power costs {self._ct(d.buy)}, one of the cheapest hours · done {end:%H:%M}"
            else:
                cause = ("time", f"IT HAS TO BE DONE BY {a.done_by.t:%H:%M}", "")
                detail = f"last good start · done {end:%H:%M}"
            hl = ["sun" if on_sun else "price", name.lower()] + ([f"L{a.led}"] if a.led else ["motor"])
            out.append(_ev("machine_start", cause, (name.lower(), f"THE {n} STARTS", f"done {end:%H:%M}"), detail, hl,
                           severity="story" if on_sun else "info", phone_screen="Today·Now",
                           push="start_now" if a.start == "manual" else None))
        wake = cfg.routine.day(d.time).wake
        at = (datetime.combine(d.time.date(), wake) + MORNING_AFTER_WAKE).time()
        if self._crossed(d, at):
            out.append(_ev("morning_plan", ("time", f"{at:%H:%M}", ""), ("phone", "YOUR PLAN FOR TODAY", ""),
                           morning_text(cfg, plan, d.time, "en"), ["phone"], phone_screen="Today·Morning",
                           push="morning_plan"))
        if today is not None and self._crossed(d, END_OF_DAY):
            saved = money(cfg, today.saved, "en")
            out.append(_ev("end_of_day", ("money", f"TODAY YOU SAVED {saved}", today.saved), ("money", "", ""),
                           f"without SmartE {money(cfg, today.baseline_cost, 'en')} · with SmartE "
                           f"{money(cfg, today.smarte_cost, 'en')} · carried into tomorrow "
                           f"{money(cfg, today.carried, 'en')}", ["money"], severity="big", phone_screen="Savings"))
        return out

    # ----- things that last -----
    def _lasting(self, d: Decision, plan: Plan) -> dict[str, Callable[[], Optional[dict]]]:
        cfg, codes, now = self.cfg, d.codes, {}
        spare = d.solar_kw - (d.house_kw - d.water_kw)
        exp = plan.expensive_price

        if codes.get("water") == "store_sun" and spare >= 0.5:
            def water():
                up = "THE SUN IS UP" if d.time.hour < 12 else "THE SUN IS SHINING"
                return _ev("water_sun", ("sun", up, self._kw(d.solar_kw)), ("water", "WATER IS HEATED FOR FREE",
                           f"{d.tank_c:.0f} °C"), f"{self._kw(d.solar_kw)} from the roof · tank {d.tank_c:.0f} → "
                           f"{cfg.water.max_c:.0f} °C · no power bought for it", ["sun", "tank", f"L{cfg.water.led}"],
                           severity="info", phone_screen="Today·Now")
            now["water_sun"] = water

        car = codes.get("car")
        if car in ("sun", "grid_free") and d.sell <= 0:
            def free():
                all_in = d.grid_export_kw <= EPS
                return _ev("negative", ("price", "SELLING PAYS NOTHING", self._ct(d.sell)),
                           ("car", "EVERYTHING GOES INTO THE CAR" if all_in else "THE CAR TAKES WHAT IT CAN",
                            self._kw(d.ev_charge_kw)),
                           f"the exchange price is below zero · car +{self._kw(d.ev_charge_kw)}, now {d.ev_soc:.0%} · "
                           f"tonight that power would cost {self._ct(max(plan.keep_value, d.buy))}",
                           ["price", "car", "grid", "ev_bar"])
            now["negative"] = free
        elif car == "sun" and d.ev_charge_kw >= 0.5:
            def charging():
                return _ev("car_sun", ("sun", "THE SUN IS SHINING", self._kw(d.solar_kw)),
                           ("car", "SO THE CAR IS CHARGING", self._kw(d.ev_charge_kw)),
                           f"{self._kw(d.solar_kw)} from the roof · house needs {self._kw(d.house_kw)} · keeping 1 kWh "
                           f"in the car saves {self._ct(plan.keep_value)} tonight, selling it now pays {self._ct(d.sell)}",
                           ["sun", "car", "ev_bar"], phone_screen="Today·Now")
            now["car_sun"] = charging
        if d.curtailed_kw > EPS:
            now["throttle"] = lambda: _ev("throttle", ("price", "SELLING WOULD COST MONEY", self._ct(d.sell)),
                                          ("solar", "THE PANELS ARE TURNED DOWN", self._kw(d.curtailed_kw)),
                                          f"{self._kw(d.curtailed_kw)} less from the roof · nothing in the house can "
                                          f"take more", ["price", "sun", "grid"])
        if car == "discharge":
            def powers():
                ev = cfg.ev
                cause = "EXPENSIVE HOURS" if d.buy >= exp else "POWER IS PRICEY"
                keep = max(ev.reserve_soc, ev.needed_soc_at_departure)
                return _ev("car_powers", ("price", cause, self._ct(d.buy)),
                           ("car", "THE CAR POWERS THE HOUSE", self._kw(d.ev_discharge_kw)),
                           f"the grid would cost {self._ct(d.buy)} · the car gives {self._kw(d.ev_discharge_kw)}, "
                           f"now {d.ev_soc:.0%}, keeps {keep:.0%} for the next trip", ["price", "car", "grid", "ev_bar"],
                           phone_screen="Today·Evening")
            now["car_powers"] = powers

        cl, mode = codes.get("climate"), codes.get("climate_mode", "heat")
        verb = "WARM" if mode == "heat" else "COOL"
        hp = ["heat_pump"] + ([f"L{cfg.climate.led}"] if cfg.climate and cfg.climate.led else [])
        if cl == "before_peak":
            now["preheat"] = lambda: _ev("preheat", ("price", "PRICEY HOURS COMING", self._ct(exp)),
                                         ("heat", f"WE {verb} THE HOUSE NOW", f"{d.indoor_c:.1f} °C"),
                                         f"power costs {self._ct(d.buy)} now and at least {self._ct(exp)} soon · "
                                         f"inside {d.indoor_c:.1f} °C", ["price", "time"] + hp, severity="info")
        elif cl == "ready_for_you":
            def ready():
                back = next_back(cfg, d.time) if not d.home else None
                if back:
                    cause = ("home", f"YOU'RE BACK AT {back:%H:%M}", f"{back:%H:%M}")
                else:
                    w = cfg.routine.day(d.time).wake
                    cause = ("time", f"YOU GET UP AT {w:%H:%M}", f"{w:%H:%M}")
                return _ev("ready", cause, ("heat", f"WE {verb} THE HOUSE NOW", f"{d.indoor_c:.1f} °C"),
                           f"inside {d.indoor_c:.1f} °C, outside {d.t_out:.0f} °C · comfortable when you need it",
                           ["home", "time"] + hp, severity="info")
            now["ready"] = ready
        elif cl == "rest_expensive":
            now["hp_rest"] = lambda: _ev("hp_rest", ("price", "EXPENSIVE HOUR", self._ct(d.buy)),
                                         ("heat", f"HEAT PUMP RESTS ({d.indoor_c:.0f} °C IS FINE)", "off"),
                                         f"power costs {self._ct(d.buy)} · inside {d.indoor_c:.1f} °C", ["price"] + hp,
                                         severity="info")

        if self._cloud(d):
            now["cloud"] = lambda: self._cloud_story(d, plan)
        for a in cfg.appliances:
            jp = plan.jobs.get(a.name)
            # a gap in the clouds: the machine waits for sun later today (not the evening sun before a plan for tomorrow)
            if (jp and jp.sunny and jp.start.date() == d.time.date() and d.devices.get(a.name, "").startswith("planned")
                    and elapsed(d.time, jp.start) > timedelta(minutes=30) and spare >= 0.5 * a.kw
                    and self._sun_gone(d, plan, a) is not None):
                now[f"waits_{a.name}"] = (lambda a=a, jp=jp: self._waits_story(d, plan, a, jp))

        water = codes.get("water", "")
        if water.startswith("shower") and d.grid_import_kw > EPS:
            def shower():
                from .house import next_draw
                at, _ = next_draw(cfg, d.time)
                when = f"{at:%H:%M}" if at else "SOON"
                return _ev("shower", ("time", f"SHOWER AT {when}", when), ("water", "WATER IS HEATED IN TIME",
                           f"{d.tank_c:.0f} °C"), f"tank {d.tank_c:.0f} °C · power costs {self._ct(d.buy)}"
                           + (" (a cheap hour)" if water == "shower_cheap" else " (it has to be ready)"),
                           ["time", "tank", f"L{cfg.water.led}"], severity="info")
            now["shower"] = shower
        if car == "grid":
            def trip():
                dep = next_departure(cfg, d.time)
                return _ev("car_grid", ("time", f"THE CAR LEAVES {dep:%H:%M}" if dep else "THE CAR LEAVES SOON", ""),
                           ("car", "IT CHARGES WHAT THE TRIP NEEDS", self._kw(d.ev_charge_kw)),
                           f"not enough sun before then · power costs {self._ct(d.buy)} · car {d.ev_soc:.0%}",
                           ["time", "car", "grid"], severity="info")
            now["car_grid"] = trip
        no_sun = d.solar_kw < d.house_kw
        if (d.grid_import_kw > EPS and no_sun and car not in ("discharge", "grid") and not water.startswith("shower")):
            now["buy"] = lambda: self._buy_story(d, plan)
        return now

    @staticmethod
    def _sun_gone(d: Decision, plan: Plan, a) -> Optional[datetime]:
        """When the forecast says the sun falls to under half of now, if that is before the machine would be done."""
        done = d.time + timedelta(minutes=a.minutes)
        return next((s.start for s in plan.slots if d.time < s.start < done and s.solar_kw < 0.5 * d.solar_kw), None)

    def _waits_story(self, d: Decision, plan: Plan, a, jp) -> dict:
        """The sun is out, but the forecast says it won't last long enough for the whole run."""
        gone = self._sun_gone(d, plan, a)
        n = a.name.lower()
        when = f"gone again at {gone:%H:%M}" if gone else "not lasting"
        return _ev("machine_waits", ("sun", "SUN FOR A MOMENT", self._kw(d.solar_kw)),
                   (n, f"THE {a.name.upper()} STILL WAITS", f"planned {jp.start:%H:%M}"),
                   f"the forecast says the sun is {when} · the {n} runs {a.minutes} min, most of it would be bought · "
                   f"planned {jp.start:%H:%M} on sunshine", ["sun", n])

    def _cloud(self, d: Decision) -> bool:
        if not self._sun:
            return False
        top = max(kw for _, kw in self._sun)
        if "cloud" in self._since:                  # once it started, it lasts until the sun is back
            ref = self._before.get("cloud")
            top = max(top, ref.solar_kw if ref else 0.0)
        return top >= 1.0 and d.solar_kw < (1 - CLOUD_DROP) * top and top - d.solar_kw >= 0.5

    def _cloud_story(self, d: Decision, plan: Plan) -> Optional[dict]:
        b = self._before.get("cloud")
        if b is None:
            return None
        # a cloud the forecast saw coming changes nothing in the plan: true, but not a headline
        promised = next((s.solar_kw for s in plan.slots if s.start <= d.time < s.start + timedelta(minutes=15)), None)
        surprise = promised is None or d.solar_kw < (1 - CLOUD_DROP) * promised
        effects, hl = [], ["sun"]
        if b.ev_charge_kw > EPS and d.ev_charge_kw <= EPS:
            effects.append("CHARGING PAUSES"); hl += ["car", "ev_bar"]
        elif b.ev_charge_kw > EPS and d.ev_charge_kw < 0.6 * b.ev_charge_kw:
            effects.append("CHARGING SLOWS"); hl += ["car", "ev_bar"]
        for name, text in d.devices.items():
            if text.startswith("waiting for the sun"):
                effects.append(f"THE {name.upper()} WAITS"); hl.append(name.lower())
        if b.codes.get("water") == "store_sun" and d.codes.get("water") != "store_sun":
            effects.append("THE WATER HEATER WAITS"); hl.append("tank")
        if not effects and b.grid_export_kw > EPS and d.grid_export_kw < b.grid_export_kw - EPS:
            effects.append("LESS GOES TO THE GRID"); hl.append("grid")
        if not effects and d.grid_import_kw > EPS and b.grid_import_kw <= EPS:
            effects.append("WE BUY A LITTLE"); hl.append("grid")
        if not effects:
            return None
        drop = 1 - d.solar_kw / max(b.solar_kw, 1e-6)
        return _ev("cloud", ("sun", "A CLOUD", self._kw(d.solar_kw)), ("house", " / ".join(effects[:2]), ""),
                   f"sun {self._kw(b.solar_kw)} → {self._kw(d.solar_kw)} ({drop:.0%} less) · car "
                   f"{self._kw(b.ev_charge_kw)} → {self._kw(d.ev_charge_kw)} · nothing here is urgent", hl,
                   severity="story" if surprise else "info")

    def _buy_story(self, d: Decision, plan: Plan) -> dict:
        cfg, ev = self.cfg, self.cfg.ev
        sun = "NO SUN" if d.solar_kw < 0.3 else "NOT ENOUGH SUN"
        if ev and not d.car_home:
            cause = f"{sun}, THE CAR IS AWAY"
        elif ev and ev.bidirectional and d.ev_soc <= max(ev.reserve_soc, ev.needed_soc_at_departure) + 0.01:
            cause = f"{sun}, CAR AT TRIP LEVEL"
        elif ev and ev.bidirectional and d.buy < plan.discharge_threshold < math.inf:
            cause = f"{sun}, POWER IS CHEAPER NOW"
        else:
            cause = sun
        effect = "WE BUY THE CHEAPEST WE CAN" if d.buy <= plan.cheap_price else "WE BUY ONLY WHAT WE NEED"
        car_note = (f" · the car keeps its power for pricier hours (≥ {self._ct(plan.discharge_threshold)})"
                    if cause.endswith("CHEAPER NOW") else "")
        return _ev("buy", ("price", cause, self._ct(d.buy)), ("grid", effect, self._kw(d.grid_import_kw)),
                   f"buying {self._kw(d.grid_import_kw)} at {self._ct(d.buy)} · house needs {self._kw(d.house_kw)}"
                   + car_note, ["time", "price", "grid"], severity="info")
