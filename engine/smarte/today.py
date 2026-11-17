"""What the app shows under "Today": a few plain items made from the plan (docs/SPEC.md §5.5).

Wording rules (§4.4): money and times, never kW or kWh. German and English.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Optional

from .config import Config
from .planner import Plan, Slot, SLOT

# what each machine is called in the app
NAMES = {"de": {"Washer": "Waschmaschine", "Dryer": "Trockner", "Dishwasher": "Spülmaschine"}}
ICONS = {"Washer": "washer", "Dryer": "dryer", "Dishwasher": "dishwasher"}


@dataclass
class TodayItem:
    id: str
    title: str
    subtitle: str
    icon: str
    time: datetime
    kind: str                    # manual_task | auto | info
    saves: float = 0.0           # money vs. the usual time (0 = nothing to say)
    deep_link: str = "smarte://today"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["time"] = self.time.isoformat(timespec="minutes")
        d["saves"] = round(self.saves, 2)
        return d


def money(cfg: Config, amount: float, lang: str) -> str:
    cur = cfg.home.currency
    if lang == "de":
        return f"{amount:.2f}".replace(".", ",") + f" {cur}"
    return f"{cur}{amount:.2f}"


def cents(cfg: Config, price: float, lang: str = "en") -> str:
    """A price per kWh as people say it: 31 ct / 31¢."""
    c = round(price * 100)
    return f"{c} ct" if cfg.home.currency == "€" else f"{c}¢"


def default_lang(cfg: Config) -> str:
    return "de" if cfg.home.country.upper() in ("DE", "AT", "CH") else "en"


def _name(machine: str, lang: str) -> str:
    return NAMES.get(lang, {}).get(machine, machine.lower() if lang == "en" else machine)


def _duration(td: timedelta, lang: str) -> str:
    """4 h 30 min -> "4½ hours" / "4½ Stunden"."""
    halves = max(1, round(td.total_seconds() / 1800))
    h, half = divmod(halves, 2)
    num = (str(h) if h else "") + ("½" if half else "")
    if lang == "de":
        return f"{num} Stunde" + ("" if num == "1" else "n")
    return f"{num} hour" + ("" if num == "1" else "s")


def _at(t: datetime, now: datetime, lang: str) -> str:
    """"um 08:00" / "morgen um 08:00" / "at 08:00" / "tomorrow at 08:00"."""
    day = (t.date() - now.date()).days
    word = "um" if lang == "de" else "at"
    if day == 0:
        return f"{word} {t:%H:%M}"
    if day == 1:
        return f"{'morgen' if lang == 'de' else 'tomorrow'} {word} {t:%H:%M}"
    return f"{t:%a} {word} {t:%H:%M}"


def _hm(t: datetime, now: datetime, lang: str) -> str:
    day = (t.date() - now.date()).days
    if day == 0:
        return f"{t:%H:%M}"
    if day == 1:
        return f"{'morgen' if lang == 'de' else 'tomorrow'} {t:%H:%M}"
    return f"{t:%a %H:%M}"


def windows(plan: Plan, now: datetime, until_h: float = 24, cheap_only: bool = True,
            sky: bool = False) -> dict[str, list[tuple[datetime, datetime]]]:
    """Sunny (spare sun) and pricey stretches in the next hours, each at least 30 minutes long.
    cheap_only: "sunny & cheap" for the timeline, never inside a pricey hour; False = any spare sun.
    sky: when the sun is out, so the machines the plan itself put into the sun don't count against it."""
    end = now + timedelta(hours=until_h)
    out: dict[str, list[tuple[datetime, datetime]]] = {"sunny": [], "pricey": []}
    tests = {"sunny": lambda s: s.net_kw + (s.machines_kw if sky else 0.0) > 0.5
                                and (not cheap_only or s.buy < plan.expensive_price),
             "pricey": lambda s: s.buy >= plan.expensive_price}
    for kind, test in tests.items():
        run: Optional[list[Slot]] = None
        for s in plan.slots:
            if s.start >= end:
                break
            if test(s):
                run = (run or []) + [s]
                continue
            if run and len(run) >= 2:
                out[kind].append((run[0].start, run[-1].start + SLOT))
            run = None
        if run and len(run) >= 2:
            out[kind].append((run[0].start, run[-1].start + SLOT))
    return out


def today_items(cfg: Config, plan: Plan, now: datetime, lang: Optional[str] = None,
                running: Optional[dict[str, datetime]] = None) -> list[TodayItem]:
    """Items for the next 24 h, in time order. `running`: machines running now and when they finish."""
    lang = lang or default_lang(cfg)
    de = lang == "de"
    items: list[TodayItem] = []
    horizon = now + timedelta(hours=24)
    for name, end in (running or {}).items():
        n = _name(name, lang)
        items.append(TodayItem(f"running-{name.lower()}",
                               f"{n} läuft" if de else f"The {n} is running",
                               f"fertig um {end:%H:%M}" if de else f"done at {end:%H:%M}",
                               ICONS.get(name, "bolt"), now, "auto", deep_link=f"smarte://today/{name.lower()}"))
    for name, jp in plan.jobs.items():
        if jp.start >= horizon:
            continue
        a = cfg.appliance(name)
        n, at, when = _name(name, lang), _hm(jp.start, now, lang), _at(jp.start, now, lang)
        done = jp.start + timedelta(minutes=a.minutes)
        why = (("die Sonne deckt es" if de else "the sun covers it") if jp.sunny else
               ("da ist Strom am günstigsten" if de else "power is cheapest then"))
        if a.start == "manual":
            title = f"{n} {when} starten" if de else f"Start the {n} {when}"
            kind = "manual_task"
        elif a.start == "timer" and jp.usual_start and jp.start > jp.usual_start and \
                now <= a.ready.on(now.date(), now.tzinfo) + timedelta(minutes=30):
            # the timer is set when the machine is loaded, so count from then (later, it just runs by its timer)
            delay = _duration(jp.start - max(jp.usual_start, a.ready.on(now.date(), now.tzinfo)), lang)
            title = (f"{n}: Startzeit auf {delay} stellen" if de else f"Set the {n} timer to {delay}")
            why = (f"startet {at}, " if de else f"starts {at}, ") + why
            kind = "manual_task"
        elif a.start == "timer":
            title = f"{n} startet {when} (Timer)" if de else f"The {n} starts {when} (timer)"
            kind = "auto"
        else:
            title = f"{n} startet von selbst {when}" if de else f"The {n} starts by itself {when}"
            kind = "auto"
        sub = f"{why[0].upper()}{why[1:]} · " + (f"fertig um {done:%H:%M}" if de else f"done at {done:%H:%M}")
        items.append(TodayItem(f"job-{name.lower()}", title, sub, ICONS.get(name, "bolt"), jp.start, kind, jp.saves,
                               f"smarte://today/{name.lower()}"))

    w = windows(plan, now)
    # a stretch that already began says "until …", so its text stays the same until it ends
    span = lambda a, b: ((f"Bis {b:%H:%M}" if de else f"Until {b:%H:%M}") if a <= now else f"{a:%H:%M}–{b:%H:%M}")
    today = lambda spans: [(a, b) for a, b in spans if a.date() == now.date()][:1]   # tomorrow's can wait until tomorrow
    for a, b in today(w["sunny"]):
        items.append(TodayItem("sunny", "Sonnig & günstig" if de else "Sunny & cheap",
                               span(a, b) + ": " + ("gute Zeit für alles, was Strom braucht" if de
                                                    else "a good time for anything that needs power"),
                               "sun", a, "info"))
    for a, b in today(w["pricey"]):
        car = (cfg.ev and cfg.ev.bidirectional and plan.discharge_threshold < math.inf
               and any(s.car_home and s.buy >= plan.discharge_threshold for s in plan.slots if a <= s.start < b))
        sub = ("Dein Auto versorgt das Haus" if de else "Your car powers the house") if car else \
              ("Wir kaufen dann so wenig wie möglich" if de else "We buy as little as we can then")
        when = (span(a, b)[0].lower() + span(a, b)[1:]) if a <= now else span(a, b)
        items.append(TodayItem("pricey", f"Teure Stunden {when}" if de else f"Pricey hours {when}", sub, "price", a, "info"))
    items.sort(key=lambda i: (i.time, i.id))
    return items


def morning_text(cfg: Config, plan: Plan, now: datetime, lang: Optional[str] = None) -> str:
    """One short morning message (§6.5 `morning_plan`)."""
    lang = lang or default_lang(cfg)
    de = lang == "de"
    w = windows(plan, now, cheap_only=False, sky=True)
    if not w["sunny"]:
        head = "Wenig Sonne heute." if de else "Little sun today."
    elif w["sunny"][0][0] > now + timedelta(hours=1):
        # the first stretch of sun that lasts more than an hour (a gap in the clouds doesn't count, and a forecast
        # that comes in whole hours would otherwise make one sunny hour "the sun is coming")
        t = next((a for a, b in w["sunny"] if b - a > timedelta(hours=1)), w["sunny"][0][0])
        head = f"Bewölkt, Sonne ab {t:%H:%M}." if de else f"Cloudy, sun from {t:%H:%M}."
    else:
        head = "Sonniger Tag." if de else "Sunny today."
    tasks = [i for i in today_items(cfg, plan, now, lang) if i.kind == "manual_task"]
    total = sum(i.saves for i in today_items(cfg, plan, now, lang))
    parts = [head] + [i.title + "." for i in tasks[:2]]
    if total >= 0.05:
        parts.append(f"Spart etwa {money(cfg, total, lang)}." if de else f"Saves about {money(cfg, total, lang)}.")
    return " ".join(parts)
