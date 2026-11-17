"""`make rehearse`: run a scripted day headless and print its story, chapter by chapter (sanity check before presenting)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from .arduino import SimulatedLink
from .clock import DemoClock
from .config import hhmm_to_time
from .runner import Runner
from .scenario import load_scenario
from .story import StoryEvent

# the story types in docs/SPEC.md §8.3 a summer demo day should show
EXPECTED = {
    "water_sun": "sun up → water heated for free",
    "car_sun": "spare sun → car charging",
    "cloud": "a cloud → something waits",
    "machine_start": "enough sun → a machine starts",
    "negative": "selling pays nothing → into the car",
    "car_powers": "expensive hours → car powers the house",
    "preheat": "pricey hours coming → warm/cool now",
    "hp_rest": "expensive hour → heat pump rests",
    "home": "someone comes home",
    "buy": "buying is unavoidable",
    "morning_plan": "the morning plan",
    "end_of_day": "today you saved …",
}


@dataclass
class Rehearsal:
    stories: list[StoryEvent] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    summary: str = ""

    @property
    def missing(self) -> list[str]:
        seen = {s.kind for s in self.stories}
        return [k for k in EXPECTED if k not in seen]


def rehearse(path: str, step_s: float = 60, printer: Callable[[str], None] = lambda s: None) -> Rehearsal:
    sc = load_scenario(path)
    cfg, fc, pb = sc.cfg, sc.forecast(), sc.prices()
    clock = DemoClock(cfg.home.tz, sc.start, manual=True)
    link = SimulatedLink(fc, cfg.sensor.dark_raw, cfg.sensor.bright_raw, cfg.solar.peak_kw, clouds=False)
    r = Runner(cfg, clock, fc, pb, link, tick_real_s=0, printer=lambda s: None, sun_mode="script")
    out = Rehearsal()

    def say(line: str) -> None:
        out.lines.append(line)
        printer(line)

    r.on_story = lambda st: (out.stories.append(st), say(
        f"  {st.t:%H:%M}  {'★' if st.severity != 'info' else '·'} {st.caption}\n"
        f"         {st.detail}" + (f"\n         phone: {st.push or st.phone_screen}" if st.push or st.phone_screen else "")))
    chapters = sorted((datetime.combine(sc.start.date(), hhmm_to_time(at), tzinfo=cfg.home.tz), title)
                      for at, title in sc.chapters)
    end = datetime.combine(sc.start.date() + timedelta(days=1), hhmm_to_time("00:00"), tzinfo=cfg.home.tz)
    say(f"{cfg.home.name} · {sc.start:%A %d %B %Y} · scenario {path}")
    r.refresh_data(sc.start, force=True)
    while clock.now() < end:
        now = clock.now()
        while chapters and chapters[0][0] <= now:
            at, title = chapters.pop(0)
            say(f"\n{at:%H:%M}  ── {title} ──")
        r.step()
        clock.advance(step_s)
    t = r.compare.today
    if t:
        cur = cfg.home.currency
        out.summary = (f"Without SmartE {cur}{t.baseline_cost:.2f} · with SmartE {cur}{t.smarte_cost:.2f} · "
                       f"carried into tomorrow {cur}{t.carried:+.2f} · saved {cur}{t.saved:.2f}")
        say("\n" + out.summary)
    seen = {s.kind for s in out.stories}
    say(f"\nStory types: {len(EXPECTED) - len(out.missing)} of {len(EXPECTED)}")
    for k, what in EXPECTED.items():
        say(f"  {'✓' if k in seen else '✗'} {what}")
    return out
