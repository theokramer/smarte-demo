"""Command line.

  python -m smarte run                                                    # real time, simulated Arduino
  python -m smarte run --port /dev/cu.usbmodem1101
  python -m smarte run --demo                                             # 1 day = 3 minutes
  python -m smarte run --replay 2026-06-20                                # a real past day (weather + prices)
  python -m smarte run --config engine/config/california.yaml             # Germany is the default
  python -m smarte plan                                                   # show today's plan
  python -m smarte rehearse                                               # the demo day's story, headless
  python -m smarte calibrate --port /dev/cu.usbmodem1101                  # photo sensor min/max
  python -m smarte ports                                                  # list serial ports
  python -m smarte hwtest                                                 # first contact with a real Arduino
"""
from __future__ import annotations

import argparse
import logging
import time
from datetime import datetime
from pathlib import Path

import json
import shutil
import subprocess

from .arduino import (LIGHT_NAMES, SerialLink, SimulatedLink, apply_calibration, calibration_range, find_arduino,
                      three_point_calibration)
from .clock import DemoClock, RealClock
from .config import hhmm_to_time, load_config
from .house import HouseState, update_jobs
from .logbook import Logbook
from .planner import Planner
from .prices import PriceBook
from .runner import SUN_MODES, Runner
from .scenario import load_scenario
from .weather import SolarForecast

LIGHT_SKETCH = Path(__file__).resolve().parents[2] / "demo" / "arduino" / "smarte_light"
R4_FQBN = "arduino:renesas_uno:unor4wifi"
CALIBRATION = Path(".cache") / "sensor_calibration.json"
NO_BOARD = """No Arduino found on USB. Check:
  1. The cable carries data (some USB-C cables only charge). Try another cable, plugged straight into the Mac.
  2. macOS may ask "Allow accessory to connect?" — click Allow (System Settings › Privacy & Security ›
     "Allow accessories to connect").
  3. `python -m smarte ports` should then list a /dev/cu.usbmodem… port."""
DEFAULT_CONFIG = str(Path(__file__).resolve().parents[1] / "config" / "germany.yaml")
DEMO_DAY = Path(__file__).resolve().parents[2] / "demo" / "scenarios" / "demo-day-de.yaml"


def _setup(args):
    cfg = load_config(args.config)
    forecast = SolarForecast(cfg, offline=args.offline)
    prices = PriceBook(cfg, offline=args.offline)
    return cfg, forecast, prices


def _resolve_port(args) -> None:
    if args.port == "auto":
        args.port = find_arduino()
        if not args.port:
            raise SystemExit(NO_BOARD)
        print(f"Arduino found at {args.port}")


def _apply_calibration(cfg) -> None:
    """Use the photo sensor range measured by `smarte hwtest` (room light = bright, covered = dark)."""
    if apply_calibration(cfg, CALIBRATION):
        print(f"Photo sensor: dark {cfg.sensor.dark_raw}, bright {cfg.sensor.bright_raw} (from smarte hwtest)")


def cmd_run(args) -> None:
    _resolve_port(args)
    scenario = load_scenario(args.scenario) if args.scenario else None
    if scenario:
        cfg, forecast, prices = scenario.cfg, scenario.forecast(), scenario.prices()
        args.demo = args.demo or not args.fast
        args.day_seconds = args.day_seconds or scenario.seconds_per_day
    elif args.replay:
        cfg = load_config(args.config)
        day = datetime.strptime(args.replay, "%Y-%m-%d").date()
        forecast = SolarForecast(cfg, offline=args.offline, replay_day=day)
        prices = PriceBook(cfg, offline=args.offline, replay_day=day)
        args.date, args.demo = args.replay, args.demo or not args.fast
    else:
        cfg, forecast, prices = _setup(args)
    args.day_seconds = args.day_seconds or 180
    tz = cfg.home.tz
    if args.port:
        _apply_calibration(cfg)
        link = SerialLink(args.port)
        print(f"Board: {link.hello or 'no answer yet (is the SmartE sketch on it? run: python -m smarte hwtest)'}")
    else:
        link = SimulatedLink(forecast, cfg.sensor.dark_raw, cfg.sensor.bright_raw, cfg.solar.peak_kw,
                             clouds=not args.no_clouds)
    if scenario:
        clock = DemoClock(tz, scenario.start, seconds_per_day=args.day_seconds, manual=args.fast)
        tick = 0.25
    elif args.demo or args.fast:  # (link first: opening the port takes ~2 s and must not eat demo time)
        t = hhmm_to_time(args.start)
        start = datetime.now(tz).replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if args.date:  # pretend it's another day (e.g. a sunny June day) -> built-in curves
            d = datetime.strptime(args.date, "%Y-%m-%d").date()
            start = start.replace(year=d.year, month=d.month, day=d.day)
            if not args.replay:
                forecast.offline = prices.offline = True
        clock = DemoClock(tz, start, seconds_per_day=args.day_seconds, manual=args.fast)
        tick = 0.25
    else:
        clock = RealClock(tz)
        tick = 1.0
    book = Logbook(args.db, run_id="") if args.db else None
    runner = Runner(cfg, clock, forecast, prices, link, logbook=book, tick_real_s=tick,
                    sun_mode=args.sun or ("blend" if scenario else "sensor"))
    if book:
        book.run_id = runner.run_id
    if not args.no_dashboard:
        from .dashboard import start_dashboard
        url = start_dashboard(runner, args.dashboard_port)
        print(f"Dashboard: {url}  (open it in your browser — the sun slider replaces the photo sensor)")
        if args.open:
            import webbrowser
            webbrowser.open(url)
    hours = args.hours if args.hours else (24 if (args.demo or args.fast) else None)
    print(f"SmartE · {cfg.home.name} · {'fast test' if args.fast else 'demo (1 day = %ds)' % args.day_seconds if args.demo else 'real time'}"
          f" · Arduino: {args.port or 'simulated'}")
    try:
        runner.run(sim_hours=hours, fast=args.fast)
    except KeyboardInterrupt:
        print(runner.summary())


def cmd_plan(args) -> None:
    cfg, forecast, prices = _setup(args)
    now = datetime.now(cfg.home.tz)
    if getattr(args, "date", None):
        d = datetime.strptime(args.date, "%Y-%m-%d").date()
        now = now.replace(year=d.year, month=d.month, day=d.day, hour=6, minute=0)
        forecast.offline = prices.offline = True
    forecast.refresh(now)
    prices.refresh(now)
    state = HouseState.initial(cfg, now)
    update_jobs(cfg, state, now)
    plan = Planner(cfg, forecast, prices).plan(now, state)
    cur = cfg.home.currency
    print(f"Weather: {forecast.source} · Prices: {prices.describe()}\n")
    print("time   sun kW  out °C  home  fixed  heat  machines  buy     sell")
    for s in plan.slots[: 24 * 4: 4]:
        print(f"{s.start:%H:%M}  {s.solar_kw:5.1f}  {s.t_out:6.1f}  {'yes ' if s.home else 'no  '}  {s.fixed_kw:5.1f}  "
              f"{s.climate_kw:4.1f}  {s.machines_kw:8.1f}  {cur}{s.buy:.3f}  {cur}{s.sell:.3f}")
    print("\n" + "\n".join("• " + n for n in plan.notes))


def cmd_calibrate(args) -> None:
    link = SerialLink(args.port)
    print("Reading the photo sensor for %d s — first make it DARK, then make it BRIGHT …" % args.seconds)
    readings: list[float] = []
    end = time.time() + args.seconds
    while time.time() < end:
        r = link.read_sensor(datetime.now())
        if r is not None:
            readings.append(r)
            print(f"\r raw {r:6.0f}   min {min(readings):6.0f}   max {max(readings):6.0f}", end="", flush=True)
        time.sleep(0.1)
    link.close()
    if not readings:
        print("\nNo sensor readings arrived. Is the Arduino (or the Wokwi simulator tab) running?")
        return
    dark, bright = calibration_range(readings)
    if abs(bright - dark) < 50:
        print(f"\n\nThe sensor barely changed (stayed near {dark}), so there is nothing to calibrate. "
              "Keep your config as it is and try again: dark first, then bright.")
        return
    print(f"\n\nPut this into your config:\nsensor:\n  dark_raw: {dark}\n  bright_raw: {bright}")


def cmd_validate(args) -> None:
    from multiprocessing import Pool
    from .validate import validate_one
    export = {}
    if args.grid_friendly:
        export["grid_friendly_curtailment"] = True
    if args.export_mode:
        export["mode"] = args.export_mode
    jobs = [(p, args.days, args.max_per_rule, args.seed, export) for p in args.configs]
    with Pool(len(jobs)) as pool:
        results = pool.map(validate_one, jobs)
    print("\n\n".join(text for text, _ in results))
    bad = sum(n for _, n in results)
    print(f"\n{'All promises kept.' if not bad else f'{bad} day(s) with a broken promise.'}")
    raise SystemExit(1 if bad else 0)


def cmd_rehearse(args) -> None:
    from .rehearse import rehearse
    r = rehearse(args.scenario, printer=print)
    raise SystemExit(1 if r.missing and not args.allow_missing else 0)


def _upload(port: str) -> bool:
    if not shutil.which("arduino-cli"):
        print("arduino-cli is missing: brew install arduino-cli && arduino-cli core install arduino:renesas_uno")
        return False
    print(f"Uploading the SmartE traffic-light sketch to {port} (about 20 s) …")
    r = subprocess.run(["arduino-cli", "compile", "--upload", "--fqbn", R4_FQBN, "-p", port, str(LIGHT_SKETCH)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-1500:] + r.stderr[-1500:])
        return False
    time.sleep(3.0)                     # the board restarts after the upload
    return True


def cmd_day_sheet(args) -> None:
    from .daysheet import write_template
    path = Path(args.file)
    if path.exists() and not args.force:
        raise SystemExit(f"{path} is already there. Pick another name, or add --force to replace it with an empty sheet.")
    print(f"Empty day sheet: {write_template(path)}\nFill the yellow cells, then:  python -m smarte import-day {path}")


def cmd_import_day(args) -> None:
    from .daysheet import SheetError, import_day
    from .rehearse import rehearse
    from .scenario import ScenarioError
    try:
        out, day = import_day(args.file, args.out)
    except (SheetError, ScenarioError) as e:
        raise SystemExit(f"{args.file} can't become a day yet:\n{e}")
    print(f"{day.raw['title']}  ->  {out}")
    for note in day.notes:
        print(f"  note: {note}")
    r = rehearse(str(out))
    print("\nThe day's headline moments (decided by the house, not read from the sheet):")
    for s in r.stories:
        if s.severity != "info":
            print(f"  {s.t:%H:%M}  {s.caption}")
    print(f"\n{r.summary}\nRun it:  make demo  (it is in the list of days)   or   python -m smarte rehearse {out} --allow-missing")


def cmd_hwtest(args) -> None:
    """First contact: find the board, put the sketch on it if needed, test the LEDs and the photo sensor."""
    port = args.port if args.port and args.port != "auto" else find_arduino()
    if not port:
        raise SystemExit(NO_BOARD)
    print(f"1/4 Arduino at {port}")
    link = SerialLink(port)
    if args.upload or not (link.hello and "smarte-light" in link.hello):
        print(f"    it says: {link.hello or 'nothing (no SmartE sketch yet)'}")
        link.close()
        port = find_arduino() or port
        if not _upload(port):
            raise SystemExit("Upload failed.")
        port = find_arduino() or port   # the port name can change after the upload
        link = SerialLink(port)
    print(f"2/4 Connected: {link.hello}")
    if not link.hello:
        raise SystemExit("The board doesn't answer. Unplug it, plug it back in and run this again.")

    print("3/4 LED and washer test — watch the board:")
    for c, name in (("R", "red"), ("G", "green")):
        link._send([f"T {c}"])
        print(f"    {name} (pin {dict(R=8, G=10)[c]}) should be on now")
        time.sleep(1.2)
    link._send(["T O", "M 200"])
    print("    the washer (servo, pin 9) should swing back and forth now")
    for _ in range(8):
        link._send(["PING"])
        time.sleep(0.5)
    link._send(["M 0"])
    print("    … and stop in the middle")

    print("4/4 Photo sensor — three short steps, follow the prompts:")
    seen: list[list[int]] = []

    def step(what: str, seconds: float) -> list[float]:
        """Say what to do, give two seconds to do it, then read for `seconds`."""
        print(f"    {what}")
        values: list[float] = []
        end = time.time() + 2 + seconds
        while time.time() < end:
            link._send(["PING"])
            if link.raw_pins:
                seen.append(list(link.raw_pins))
            if link.raw is not None:
                left = end - time.time()
                if left <= seconds:
                    values.append(link.raw)
                bar = "#" * int(link.raw / 1023 * 40)
                print(f"\r      A0 {link.raw:6.0f}  {bar:<40} {'get ready' if left > seconds else 'reading  '}", end="", flush=True)
            time.sleep(0.2)
        print()
        return values

    each = max(3.0, args.seconds / 3)
    room = step("1) Leave the sensor alone (room light).", each)
    covered = step("2) COVER the sensor completely with your hand and keep it covered.", each)
    lit = step("3) Take your hand away and hold your PHONE LIGHT right on the sensor.", each)
    if seen:
        spans = [max(r[i] for r in seen) - min(r[i] for r in seen) for i in range(len(seen[0]))]
        best = max(range(len(spans)), key=lambda i: spans[i])
        print("    change per pin: " + "  ".join(f"A{i} {s}" for i, s in enumerate(spans)))
        if best != 0 and spans[best] > 50:
            print(f"    The sensor seems to be on A{best}, not A0. Change SENSOR_PIN in {LIGHT_SKETCH.name}.ino.")
    try:
        cal = three_point_calibration(room, covered, lit)
        CALIBRATION.parent.mkdir(exist_ok=True)
        CALIBRATION.write_text(json.dumps(dict(cal, port=port)))
        way = "higher" if cal["bright_raw"] > cal["dark_raw"] else "lower"
        print(f"    covered = {cal['dark_raw']}, room light = {cal['bright_raw']}, phone light = "
              f"{cal.get('sun_raw', 'not seen (live mode learns it when you hold a light on it)')}"
              f"  → saved. This sensor reads {way} when it gets brighter.")
    except ValueError as e:
        print(f"    Not saved: {e}")
    link._send(["T G"])
    link.close()
    print(f"\nAll set. Start the demo day on the real board:\n"
          f"  python -m smarte run --scenario demo/scenarios/demo-day-de.yaml --port auto --open\n"
          f"Lights: " + " · ".join(LIGHT_NAMES[c] for c in "GR") + " · servo = the washing machine")


def cmd_ports(_args) -> None:
    from serial.tools import list_ports
    for p in list_ports.comports():
        print(f"{p.device}\t{p.description}")


def main() -> None:
    p = argparse.ArgumentParser(prog="smarte")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run the house")
    r.add_argument("--config", default=DEFAULT_CONFIG)
    r.add_argument("--port", help="serial port of the Arduino, 'auto' to find it, or rfc2217://localhost:4000 for Wokwi "
                                  "(leave out to simulate it)")
    r.add_argument("--demo", action="store_true", help="fast demo clock")
    r.add_argument("--day-seconds", type=float, help="real seconds per simulated day (demo, default 180)")
    r.add_argument("--scenario", help="run a scripted day, e.g. demo/scenarios/demo-day-de.yaml")
    r.add_argument("--sun", choices=SUN_MODES, help="sun source (default: sensor, or blend for a scenario)")
    r.add_argument("--start", default="05:00", help="simulated start time (demo)")
    r.add_argument("--date", help="simulate another date, e.g. 2026-06-21 (uses built-in weather/price curves)")
    r.add_argument("--replay", metavar="DATE", help="replay a real past day: its real weather and exchange prices "
                                                     "(e.g. 2026-06-20; falls back to built-in curves offline)")
    r.add_argument("--hours", type=float, help="stop after this many simulated hours")
    r.add_argument("--fast", action="store_true", help="no waiting at all (for testing the logic)")
    r.add_argument("--offline", action="store_true", help="don't call any API, use built-in curves")
    r.add_argument("--no-clouds", action="store_true", help="simulator: no random clouds")
    r.add_argument("--db", default="smarte_log.sqlite", help="SQLite log file ('' to disable)")
    r.add_argument("--dashboard-port", type=int, default=8000)
    r.add_argument("--no-dashboard", action="store_true")
    r.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    r.set_defaults(func=cmd_run)

    pl = sub.add_parser("plan", help="print the plan for the next 24 h")
    pl.add_argument("--config", default=DEFAULT_CONFIG)
    pl.add_argument("--offline", action="store_true")
    pl.add_argument("--date", help="plan another date with built-in curves, e.g. 2026-01-15")
    pl.set_defaults(func=cmd_plan)

    c = sub.add_parser("calibrate", help="find dark/bright values of the photo sensor")
    c.add_argument("--port", required=True)
    c.add_argument("--seconds", type=int, default=20)
    c.set_defaults(func=cmd_calibrate)

    v = sub.add_parser("validate", help="run whole years and check every promise")
    v.add_argument("configs", nargs="*", default=[DEFAULT_CONFIG, str(Path(DEFAULT_CONFIG).with_name("california.yaml"))])
    v.add_argument("--days", type=int, default=365)
    v.add_argument("--grid-friendly", action="store_true", help="turn grid_friendly_curtailment on")
    v.add_argument("--export-mode", help="try another export mode, e.g. spot (direct marketing)")
    v.add_argument("--seed", type=int, default=2026, help="another seed = another year of weather")
    v.add_argument("--max-per-rule", type=int, help="print at most this many days per rule")
    v.set_defaults(func=cmd_validate)

    rh = sub.add_parser("rehearse", help="run a scripted day headless and print its story")
    rh.add_argument("scenario", nargs="?", default=str(DEMO_DAY))
    rh.add_argument("--allow-missing", action="store_true", help="don't fail when a story type didn't happen")
    rh.set_defaults(func=cmd_rehearse)

    hw = sub.add_parser("hwtest", help="first contact with the Arduino: upload the sketch, test LEDs and sensor")
    hw.add_argument("--port", default="auto")
    hw.add_argument("--upload", action="store_true", help="upload the sketch even if it's already there")
    hw.add_argument("--seconds", type=int, default=10)
    hw.set_defaults(func=cmd_hwtest)

    ds = sub.add_parser("day-sheet", help="write an empty Excel sheet for the data of one day")
    ds.add_argument("file", help="e.g. demo/data/my-day.xlsx")
    ds.add_argument("--force", action="store_true", help="replace the file if it is already there")
    ds.set_defaults(func=cmd_day_sheet)

    im = sub.add_parser("import-day", help="make a demo day (scenario file) from a filled day sheet")
    im.add_argument("file", help="the filled Excel sheet")
    im.add_argument("--out", help="where to write the scenario (default: demo/scenarios/<date>-<place>.yaml)")
    im.set_defaults(func=cmd_import_day)

    sub.add_parser("ports", help="list serial ports").set_defaults(func=cmd_ports)

    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    args.func(args)


if __name__ == "__main__":
    main()
