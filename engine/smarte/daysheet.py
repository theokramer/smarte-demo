"""The day sheet: an Excel file to collect the data of one day, and the importer that makes a scenario file from it.

    python -m smarte day-sheet demo/data/my-day.xlsx       # a new, empty sheet
    python -m smarte import-day demo/data/my-day.xlsx      # filled sheet -> demo/scenarios/<date>-<place>.yaml

The sheet only describes the world (sun, weather forecasts, prices, people, machines). What the house does with it is
never read from the sheet: a column like "when it really ran" is ignored. See docs/SPEC.md §8.4.

Needs openpyxl (`pip install openpyxl`, part of `make setup`). The rest of the engine doesn't.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import yaml

from .config import load_config
from .scenario import BASE_CONFIGS, CONFIG_DIR, ENGINE_WORDS, load_scenario

ROOT = Path(__file__).resolve().parents[2]
SCENARIO_DIR = ROOT / "demo" / "scenarios"
SHOWER_KWH_PER_MIN = 0.25     # about 8 litres a minute warmed by 28 K
KW, WM2 = "kW from the panels", "W/m² on the panel"
EXCHANGE, PAID = "exchange price", "what you pay"

# ----- what is on the sheet: (key, label, unit, example, where from, number format) -----
DAY = [
    ("date", "Date", "", "2026-06-27", "The day you describe.", "yyyy-mm-dd"),
    ("place", "Place", "", "Potsdam", "Name of the town.", None),
    ("latitude", "Latitude", "°", "52.39", "For the sun's path and the weather lookup.", "0.00"),
    ("longitude", "Longitude", "°", "13.06", "", "0.00"),
    ("timezone", "Time zone", "", "Europe/Berlin", "", None),
    ("market", "Market", "", "DE", "DE (exchange prices) or CA (time-of-use plan).", None),
    ("peak_kw", "Solar system size", "kWp", "6.0", "From the installer's papers or the inverter app.", "0.0"),
    ("tilt", "Panel tilt", "°", "35", "0 = flat, 90 = upright.", "0"),
    ("azimuth", "Panel direction", "°", "0", "0 = south, -90 = east, 90 = west.", "0"),
    ("sun_unit", "Sun column holds", "", KW, f"{KW} (inverter) or {WM2} (weather data). Also counts for the forecasts.", None),
    ("price_kind", "Price column holds", "", EXCHANGE, f"{EXCHANGE} (fees and VAT are added) or {PAID} (final price).", None),
    ("fees", "Fees on top of the exchange price", "ct/kWh", "17", "Grid fees, levies, supplier margin, before VAT. From the tariff sheet.", "0.0"),
    ("vat", "VAT", "%", "19", "", "0"),
    ("sell", "Price for power you sell", "ct/kWh", "7.78", "Feed-in tariff from the contract.", "0.00"),
    ("ev_soc", "Car battery when the day starts", "%", "45", "Car app.", "0"),
    ("ev_kwh", "Car battery size", "kWh", "60", "Car papers.", "0"),
    ("tank_c", "Hot water tank when the day starts", "°C", "48", "Tank thermostat.", "0"),
    ("t_in", "Room temperature when the day starts", "°C", "20.5", "Room thermostat.", "0.0"),
    ("notes", "Notes about the day", "", "grey morning, clears at 14", "Anything that explains the numbers.", None),
]
PEOPLE = [("wake", "Wake up", False), ("leave", "Leave home", False), ("back", "Come back", False),
          ("sleep", "Go to sleep", False), ("car_leaves", "Car leaves", False), ("car_back", "Car is back", False),
          ("breakfast", "Breakfast", True), ("lunch", "Lunch", True), ("dinner", "Dinner", True),
          ("quiet", "Quiet hours (no noisy machines)", True)]
TIMELINE = ["Time", "Sun: power from the panels (kW)", "Outdoor temperature (°C)", "Exchange price (ct/kWh)",
            "Cloud cover (%)", "House use, measured (kW)", "Note (a cloud, someone came home, …)"]
MACHINE_COLS = ["Machine", "Loaded at (hh:mm)", "Must be done by (hh:mm)", "Power (kW)", "Run time (min)",
                "How it is started", "Noisy?", "When it really ran (hh:mm)"]
MACHINES = ["Washer", "Dryer", "Dishwasher"]
ASKED = "Asked at →"
SNAPSHOTS = 6
SHEETS = ("Day", "Timeline 15 min", "Forecast snapshots", "People", "Machines", "Hot water")


class SheetError(ValueError):
    """The sheet can't become a day yet. The message lists everything that is missing or wrong."""


def _openpyxl():
    try:
        import openpyxl
        return openpyxl
    except ImportError:
        raise SystemExit("Reading and writing Excel files needs openpyxl:  pip install openpyxl   (or: make setup)")


# =====================================================================================================================
#  the empty sheet
# =====================================================================================================================

def write_template(path) -> Path:
    """A new sheet with nothing filled in."""
    xl = _openpyxl()
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as col
    from openpyxl.worksheet.datavalidation import DataValidation

    ink, muted, green = "20251F", "74796F", "527346"
    fill_in, optional, head = (PatternFill("solid", start_color=c) for c in ("FFF7D6", "F1F3EC", green))
    side = Side(style="thin", color="D9DDD2")
    box = Border(left=side, right=side, top=side, bottom=side)
    wrap, center = Alignment(wrap_text=True, vertical="top"), Alignment(horizontal="center", vertical="center", wrap_text=True)
    wb = xl.Workbook()

    def sheet(name, widths):
        ws = wb.active if len(wb.sheetnames) == 1 and wb.active.title == "Sheet" else wb.create_sheet()
        ws.title = name
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.tabColor = green
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[col(i)].width = w
        return ws

    def text(ws, ref, value, size=10, bold=False, color=ink, fill=None, align=wrap, border=False):
        c = ws[ref]
        c.value, c.font, c.alignment = value, Font(name="Arial", size=size, bold=bold, color=color), align
        if fill:
            c.fill = fill
        if border:
            c.border = box

    def title(ws, name, sub):
        text(ws, "A1", name, 16, True, green, align=Alignment(vertical="center"))
        text(ws, "A2", sub, color=muted, align=Alignment(vertical="top"))
        ws.row_dimensions[1].height = 26

    def header(ws, row, labels, height=44, freeze=True):
        for i, label in enumerate(labels, 1):
            text(ws, f"{col(i)}{row}", label, 10, True, "FFFFFF", head, center, True)
        ws.row_dimensions[row].height = height
        if freeze:
            ws.freeze_panes = f"B{row + 1}"

    def blank(ws, ref, fill=fill_in, fmt=None, left=False):
        c = ws[ref]
        c.fill, c.border, c.font = fill, box, Font(name="Arial", size=10, color=ink)
        c.alignment = Alignment(horizontal="left" if left else "center", vertical="center")
        if fmt:
            c.number_format = fmt

    def choices(ws, options):
        dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True)
        ws.add_data_validation(dv)
        return dv

    ws = sheet("Read me", [26, 44, 22, 12, 58])
    title(ws, "SmartE · data for one simulated day",
          "Fill one copy of this file per day. Yellow cells are for you. Nothing is filled in yet.")
    text(ws, "A4", "Colours", bold=True)
    text(ws, "B4", "Yellow = fill this in", fill=fill_in, border=True)
    text(ws, "C4", "Grey = nice to have, can stay empty", fill=optional, border=True)
    header(ws, 6, ["Sheet", "What goes in", "Interval", "Needed?", "Where to get it"], 30, freeze=False)
    rows = [
        ("Day", "The day, the place, the solar system, and where things stand when the day starts (car, hot water, "
                "room temperature).", "once", "must",
         "You know it, or read it off: car app, tank thermostat, room thermostat. The example column shows the format."),
        ("Timeline 15 min", "What really happened: power from the panels, outdoor temperature, exchange price.",
         "every 15 min (96 rows). Hourly source: fill only the :00 rows.", "sun: must",
         "Sun: inverter app export (5 or 15 min), else Open-Meteo history. Temperature: Open-Meteo history (hourly). "
         "Price: aWATTar market data (hourly). Night rows of the sun can stay empty."),
        ("Forecast snapshots", "What the weather service promised for the day, each time you asked. This is what makes "
                               "the house change its plan when the forecast changes.",
         "hourly values, one snapshot every 1 to 3 hours", "must for a re-plan day",
         "Open-Meteo forecast, saved at each time you ask (a forecast can't be asked for again later). Write the time "
         "you asked above each column."),
        ("People", "The household's day: wake up, leave, come back, sleep, meals, quiet hours, the car.",
         "one time per event", "must", "Decide it for the story, or note a real day."),
        ("Machines", "Washer, dryer, dishwasher: when each was loaded and when it has to be done.",
         "one row per machine", "must", "Decide it, or note a real day. Power and run time: type plate or manual."),
        ("Hot water", "Showers and baths.", "one row per shower", "nice to have", "Decide it, or note a real day."),
    ]
    for r, row in enumerate(rows, 7):
        for c, v in enumerate(row):
            text(ws, f"{col(c + 1)}{r}", v, bold=c == 0, border=True)
        ws.row_dimensions[r].height = 48
    for r, (k, v) in enumerate([
            ("Not gathered", "The photo sensor (Arduino A0) is read live during the demo. What the house decides is never "
                             "written down here: this file only describes the world."),
            ("Units", "Power in kW, energy in kWh, temperature in °C, prices in ct/kWh, times as hh:mm in local time."),
            ("Then", "python -m smarte import-day <this file>   makes a demo day of it (Director, app, make rehearse).")], 14):
        text(ws, f"A{r}", k, bold=True)
        text(ws, f"B{r}", v)
        ws.merge_cells(f"B{r}:E{r}")
        ws.row_dimensions[r].height = 30 if r == 14 else 16

    ws = sheet("Day", [34, 20, 12, 22, 60])
    title(ws, "Day", "One value each. The example column only shows the format.")
    header(ws, 4, ["What", "Your value", "Unit", "Example (format only)", "Where from / what it is for"], 30)
    lists = {"market": choices(ws, ["DE", "CA"]), "sun_unit": choices(ws, [KW, WM2]),
             "price_kind": choices(ws, [EXCHANGE, PAID])}
    for r, (key, what, unit, example, where, fmt) in enumerate(DAY, 5):
        text(ws, f"A{r}", what, bold=True, border=True)
        blank(ws, f"B{r}", fmt=fmt)
        for c, v in (("C", unit), ("D", example)):
            text(ws, f"{c}{r}", v, color=muted, border=True, align=center)
        text(ws, f"E{r}", where, color=muted, border=True)
        ws.row_dimensions[r].height = 20
        if key in lists:
            lists[key].add(f"B{r}")

    ws = sheet("Timeline 15 min", [10, 20, 20, 20, 16, 18, 40])
    title(ws, "Timeline · what really happened",
          "96 rows, one per 15 minutes. From an hourly source, fill only the :00 rows and leave the rest empty.")
    header(ws, 4, TIMELINE)
    for i in range(96):
        r, full = 5 + i, i % 4 == 0
        text(ws, f"A{r}", f"{i // 4:02d}:{i % 4 * 15:02d}", bold=full, color=ink if full else muted, border=True, align=center)
        blank(ws, f"B{r}", fmt="0.00"); blank(ws, f"C{r}", fmt="0.0"); blank(ws, f"D{r}", fmt="0.00")
        blank(ws, f"E{r}", optional, "0"); blank(ws, f"F{r}", optional, "0.00"); blank(ws, f"G{r}", optional, left=True)

    ws = sheet("Forecast snapshots", [12] + [18] * SNAPSHOTS)
    title(ws, "Forecast snapshots · what the weather service promised",
          "Each column is one time you asked. Values: the sun forecast for that hour, in the same unit as the Sun column.")
    text(ws, "A4", ASKED, bold=True, align=center, border=True)
    for c in range(2, 2 + SNAPSHOTS):
        blank(ws, f"{col(c)}4", fmt="hh:mm")
    header(ws, 5, ["Hour"] + [f"Snapshot {n}: sun forecast" for n in range(1, SNAPSHOTS + 1)])
    for h in range(24):
        text(ws, f"A{6 + h}", f"{h:02d}:00", bold=True, border=True, align=center)
        for c in range(2, 2 + SNAPSHOTS):
            blank(ws, f"{col(c)}{6 + h}", fill_in if c <= 3 else optional, "0.00")
    text(ws, "A31", "Two snapshots are the minimum for a day where the plan changes (one in the morning, one later). "
                    "More snapshots make it more real: the house asks every 30 minutes.", color=muted)
    ws.merge_cells(f"A31:{col(1 + SNAPSHOTS)}31")
    ws.row_dimensions[31].height = 30

    ws = sheet("People", [30, 14, 14, 50])
    title(ws, "People · the household's day",
          "Times as hh:mm. Leave a row empty if it doesn't happen (nobody leaves = someone is home all day).")
    header(ws, 4, ["What", "From (hh:mm)", "To (hh:mm)", "Note"], 30)
    for r, (_key, what, has_to) in enumerate(PEOPLE, 5):
        text(ws, f"A{r}", what, bold=True, border=True)
        blank(ws, f"B{r}", fmt="hh:mm")
        if has_to:
            blank(ws, f"C{r}", fmt="hh:mm")
        else:
            text(ws, f"C{r}", "–", color=muted, border=True, align=center)
        blank(ws, f"D{r}", optional, left=True)
        ws.row_dimensions[r].height = 20

    ws = sheet("Machines", [18, 14, 16, 12, 14, 18, 10, 20])
    title(ws, "Machines", "One row per machine. The dryer is loaded when the washer is done: leave its \"Loaded at\" empty.")
    header(ws, 4, MACHINE_COLS)
    how, yes = choices(ws, ["smart", "timer", "manual"]), choices(ws, ["yes", "no"])
    for r, name in enumerate(MACHINES, 5):
        text(ws, f"A{r}", name, bold=True, border=True)
        blank(ws, f"B{r}", fmt="hh:mm"); blank(ws, f"C{r}", fmt="hh:mm"); blank(ws, f"D{r}", fmt="0.0"); blank(ws, f"E{r}", fmt="0")
        blank(ws, f"F{r}"); blank(ws, f"G{r}"); blank(ws, f"H{r}", optional, "hh:mm")
        how.add(f"F{r}"); yes.add(f"G{r}")
        ws.row_dimensions[r].height = 20
    text(ws, "A9", "smart = the app starts it · timer = a delay timer is set when it is loaded · manual = someone has to "
                   "be home to press start. \"When it really ran\" is only for your own comparison: the house decides "
                   "that itself.", color=muted)
    ws.merge_cells("A9:H9")
    ws.row_dimensions[9].height = 30

    ws = sheet("Hot water", [16, 16, 18, 44])
    title(ws, "Hot water · showers and baths", "One row each. Give minutes, or kWh if you know it.")
    header(ws, 4, ["Time (hh:mm)", "How long (min)", "or energy (kWh)", "Note"], 30, freeze=False)
    for r in range(5, 11):
        blank(ws, f"A{r}", optional, "hh:mm"); blank(ws, f"B{r}", optional, "0"); blank(ws, f"C{r}", optional, "0.0")
        blank(ws, f"D{r}", optional, left=True)
        ws.row_dimensions[r].height = 20

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# =====================================================================================================================
#  reading a filled sheet
# =====================================================================================================================

def _empty(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() in ("", "–", "-"))


def _num(v, where: str, problems: list) -> Optional[float]:
    if _empty(v):
        return None
    if isinstance(v, bool):
        problems.append(f"{where}: expected a number, found {v!r}")
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip().replace(" ", "").replace(",", "."))
    except ValueError:
        problems.append(f"{where}: expected a number, found {v!r}")
        return None


def _hhmm(v, where: str, problems: list) -> Optional[str]:
    """A clock time from whatever Excel or Numbers stored: a time, a date-time, a fraction of a day, or text."""
    if _empty(v):
        return None
    if isinstance(v, datetime):
        v = v.time()
    if isinstance(v, timedelta):
        v = (datetime.min + v).time()
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1:
        v = (datetime.min + timedelta(seconds=round(v * 86400))).time()
    if isinstance(v, time):
        return f"{v.hour:02d}:{v.minute:02d}"
    m = re.fullmatch(r"(\d{1,2})[:.h](\d{2})(?::\d{2})?", str(v).strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    problems.append(f"{where}: expected a time like 07:30, found {v!r}")
    return None


def _date(v, where: str, problems: list) -> Optional[date]:
    if _empty(v):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(str(v).strip(), fmt).date()
        except ValueError:
            pass
    problems.append(f"{where}: expected a date like 2026-06-27, found {v!r}")
    return None


def _label(v) -> str:
    return "" if v is None else str(v).strip()


def _curve(values: list, name: str, problems: list, notes: list, night_is_zero: bool = False) -> Optional[dict]:
    """96 quarter-hour cells -> {step_minutes, values}: all 96, or only the 24 full hours. None if the column is empty."""
    if all(v is None for v in values):
        return None
    hours = values[::4]
    hourly = all(v is None for i, v in enumerate(values) if i % 4)
    vals, step = (hours, 60) if hourly else (list(values), 15)
    if night_is_zero:                       # an inverter writes nothing at night
        first = next(i for i, v in enumerate(vals) if v is not None)
        last = len(vals) - next(i for i, v in enumerate(reversed(vals)) if v is not None)
        if first or last < len(vals):
            notes.append(f"{name}: {first + len(vals) - last} empty rows before the first and after the last value were "
                         f"taken as 0 (night).")
        vals = [0.0] * first + vals[first:last] + [0.0] * (len(vals) - last)
    gaps = [f"{i * step // 60:02d}:{i * step % 60:02d}" for i, v in enumerate(vals) if v is None]
    if gaps:
        problems.append(f"Timeline · {name}: {len(gaps)} empty " + ("hours" if hourly else "quarter hours")
                        + f" (first: {', '.join(gaps[:4])}). Fill every row, or only the :00 rows.")
        return None
    return {"step_minutes": step, "values": [round(v, 3) for v in vals]}


@dataclass
class ImportedDay:
    raw: dict                               # the scenario, ready to be written as YAML
    notes: list = field(default_factory=list)   # what was assumed or left out


def read_sheet(path) -> ImportedDay:
    """Read a filled sheet. Raises SheetError with everything that is missing or wrong."""
    xl = _openpyxl()
    wb = xl.load_workbook(path, data_only=True)
    problems: list[str] = []
    notes: list[str] = []
    missing = [n for n in SHEETS if n not in wb.sheetnames]
    if missing:
        raise SheetError(f"{path}: no sheet named {', '.join(missing)}. Start from a fresh sheet: python -m smarte day-sheet <file>")

    # ----- Day -----
    cells = {_label(r[0].value): r[1].value for r in wb["Day"].iter_rows(min_row=1, max_col=2)}
    raw_day = {key: cells.get(label) for key, label, *_ in DAY}
    num = lambda key: _num(raw_day[key], f"Day · {dict((k, l) for k, l, *_ in DAY)[key]}", problems)
    day = _date(raw_day["date"], "Day · Date", problems)
    if _empty(raw_day["date"]):
        problems.append("Day · Date is empty")
    market = (_label(raw_day["market"]) or "DE").upper()
    if market not in BASE_CONFIGS:
        problems.append(f"Day · Market: DE or CA, found {raw_day['market']!r}")
        market = "DE"
    base = load_config(CONFIG_DIR / BASE_CONFIGS[market])
    place = _label(raw_day["place"])
    tz = _label(raw_day["timezone"])
    if tz:
        try:
            ZoneInfo(tz)
        except Exception:
            problems.append(f"Day · Time zone: {tz!r} is not a time zone name (like Europe/Berlin)")
    home = {k: v for k, v in (("name", place), ("latitude", num("latitude")), ("longitude", num("longitude")),
                              ("timezone", tz)) if v not in (None, "")}
    peak = num("peak_kw")
    if peak is None:
        peak = base.solar.peak_kw
        notes.append(f"Solar system size is empty: the demo home's {peak:g} kWp is used.")
    sun_unit = _label(raw_day["sun_unit"]) or KW
    if sun_unit not in (KW, WM2):
        problems.append(f"Day · Sun column holds: '{KW}' or '{WM2}', found {sun_unit!r}")
    # weather data gives light on the panel; the engine wants power from the panels
    to_kw = (lambda v: v / 1000 * peak * base.solar.performance_ratio) if sun_unit == WM2 else (lambda v: v)
    if sun_unit == WM2:
        notes.append(f"Sun given as W/m² on the panel: turned into kW with {peak:g} kWp and "
                     f"{base.solar.performance_ratio:.0%} system efficiency.")

    # ----- Timeline -----
    ws = wb["Timeline 15 min"]
    by_time: dict[str, tuple] = {}
    for r in ws.iter_rows(min_row=1, max_col=7):
        t = _hhmm(r[0].value, "", []) if not _empty(r[0].value) else None
        if t:
            by_time[t] = tuple(c.value for c in r)
    slots = [f"{i // 4:02d}:{i % 4 * 15:02d}" for i in range(96)]
    column = lambda i, name: [_num(by_time.get(t, (None,) * 7)[i], f"Timeline · {name} at {t}", problems) for t in slots]
    sun = _curve([None if v is None else to_kw(v) for v in column(1, "Sun")], "Sun", problems, notes, night_is_zero=True)
    temp = _curve(column(2, "Outdoor temperature"), "Outdoor temperature", problems, notes)
    price = _curve(column(3, "Exchange price"), "Exchange price", problems, notes)
    if sun is None and not any("Sun" in p for p in problems):
        problems.append("Timeline · Sun is empty: the power from the panels is the one curve a day can't do without")
    if sun and max(sun["values"]) > 1.3 * peak:
        notes.append(f"The sun reaches {max(sun['values']):.1f} kW, more than the {peak:g} kWp system: is the unit right?")
    if temp is None:
        notes.append("Outdoor temperature is empty: a mild day between 13 and 24 °C is used.")
    for i, name in ((4, "Cloud cover"), (5, "House use, measured")):
        if any(not _empty(by_time.get(t, (None,) * 7)[i]) for t in slots):
            notes.append(f"{name} is not used: the house works out its own use from the people and the machines.")
    chapters = []
    for t in slots:
        note = _label(by_time.get(t, (None,) * 7)[6])
        if not note:
            continue
        word = ENGINE_WORDS.search(note)
        if word:
            notes.append(f"Note at {t} left out as a chapter: \"{word.group(0)}\" says what the house does, and that is "
                         f"for the house to decide ({note!r}).")
        else:
            chapters.append({"at": t, "title": note})

    # ----- prices -----
    prices: dict = {}
    fees, vat, sell = num("fees"), num("vat"), num("sell")
    kind = _label(raw_day["price_kind"]) or EXCHANGE
    if kind not in (EXCHANGE, PAID):
        problems.append(f"Day · Price column holds: '{EXCHANGE}' or '{PAID}', found {kind!r}")
    dynamic = base.prices["import"]["mode"] == "dynamic"
    if price and not dynamic:
        notes.append(f"The price column is not used: the {market} home pays by a fixed plan, not the exchange price.")
    elif price:
        f = fees if fees is not None else base.prices["import"]["fees_per_kwh"] * 100
        v = vat if vat is not None else base.prices["import"]["vat"] * 100
        values = price["values"]
        if kind == PAID:                        # the engine adds fees and VAT itself, so take them off again
            values = [round(p / (1 + v / 100) - f, 3) for p in values]
            notes.append(f"Prices given as what you pay: fees ({f:g} ct) and VAT ({v:g} %) were taken off to get the "
                         f"exchange price.")
        prices["exchange"] = {"step_minutes": price["step_minutes"], "ct_per_kwh": values}
    else:
        notes.append("Exchange price is empty: a typical summer day's prices are used.")
    if dynamic:
        for key, value in (("fees_ct_per_kwh", fees), ("vat_percent", vat)):
            if value is not None:
                prices[key] = value
    if sell is not None and base.prices["export"]["mode"] == "eeg_fixed":
        prices["sell_ct_per_kwh"] = sell

    # ----- Forecast snapshots -----
    ws = wb["Forecast snapshots"]
    asked_row, hours = None, {}
    for r in ws.iter_rows(min_row=1, max_col=1 + SNAPSHOTS):
        if _label(r[0].value) == ASKED:
            asked_row = [c.value for c in r[1:]]
        elif not _empty(r[0].value) and _hhmm(r[0].value, "", []):
            hours[_hhmm(r[0].value, "", [])] = [c.value for c in r[1:]]
    forecasts = []
    for n in range(SNAPSHOTS):
        vals = [_num(hours.get(f"{h:02d}:00", [None] * SNAPSHOTS)[n], f"Forecast snapshots · snapshot {n + 1} at {h:02d}:00",
                     problems) for h in range(24)]
        asked = _hhmm((asked_row or [None] * SNAPSHOTS)[n], f"Forecast snapshots · snapshot {n + 1} · Asked at", problems)
        if all(v is None for v in vals):
            continue
        if asked is None:
            problems.append(f"Forecast snapshots · snapshot {n + 1} has values but no \"Asked at\" time above it")
            continue
        forecasts.append({"asked_at": asked, "step_minutes": 60,
                          "kw": [None if v is None else round(to_kw(v), 3) for v in vals]})
    if not forecasts:
        notes.append("No forecast snapshots: the forecast is what really happened, so the plan never has to change.")
    elif len(forecasts) == 1:
        notes.append("One forecast snapshot: the forecast never changes during the day, so the plan only moves when the "
                     "real sun differs from it.")

    # ----- People -----
    people = {_label(r[0].value): (r[1].value, r[2].value) for r in wb["People"].iter_rows(min_row=1, max_col=3)}
    when = {}
    for key, label, has_to in PEOPLE:
        a, b = people.get(label, (None, None))
        when[key] = (_hhmm(a, f"People · {label} · From", problems), _hhmm(b, f"People · {label} · To", problems) if has_to else None)
    routine_day: dict = {"leave": None, "back": None}     # said out loud, or the demo home's commute would stay
    for key, label in (("wake", "Wake up"), ("sleep", "Go to sleep")):
        if when[key][0]:
            routine_day[key] = when[key][0]
        else:
            problems.append(f"People · {label} is empty")
    leave, back = when["leave"][0], when["back"][0]
    if bool(leave) != bool(back):
        problems.append("People · Leave home and Come back: fill both, or neither (someone is home all day)")
    elif leave:
        routine_day.update(leave=leave, back=back)
        car_out, car_in = when["car_leaves"][0], when["car_back"][0]
        if not car_out and not car_in:
            routine_day["car"] = "home"             # the people go out, the car stays plugged in
        elif (car_out, car_in) != (leave, back):
            notes.append(f"The car leaves and comes back with the people ({leave}–{back}): its own times "
                         f"({car_out or '?'}–{car_in or '?'}) are not used.")
    elif when["car_leaves"][0] or when["car_back"][0]:
        notes.append("The car's times are not used: it only leaves when the people leave.")
    routine: dict = {"weekdays": dict(routine_day), "weekend": dict(routine_day)}   # tomorrow looks like today
    meals = []
    for key, label in (("breakfast", "Breakfast"), ("lunch", "Lunch"), ("dinner", "Dinner")):
        a, b = when[key]
        if a and b:
            meals.append(f"{a}-{b}")
        elif a or b:
            problems.append(f"People · {label}: fill From and To, or neither")
    if meals:
        routine["meals"] = meals
    else:
        notes.append("No meals given: the demo home's usual meal times are used.")
    if when["quiet"][0] and when["quiet"][1]:
        routine["quiet_hours"] = f"{when['quiet'][0]}-{when['quiet'][1]}"
    elif when["quiet"][0] or when["quiet"][1]:
        problems.append("People · Quiet hours: fill From and To, or neither")

    # ----- Machines -----
    known = {a.name: a for a in base.appliances}
    loads, machines = {}, {}
    for r in wb["Machines"].iter_rows(min_row=1, max_col=8):
        name = _label(r[0].value)
        if not name or name == MACHINE_COLS[0] or name not in known:
            if name and name != MACHINE_COLS[0] and any(not _empty(c.value) for c in r[1:]) and len(name) < 30:
                notes.append(f"Machine {name!r} is not in this home ({', '.join(known)}): left out.")
            continue
        a, w = known[name], f"Machines · {name}"
        loaded = _hhmm(r[1].value, f"{w} · Loaded at", problems)
        if a.after:
            if loaded:
                notes.append(f"{name}: \"Loaded at\" is not used, it is loaded when the {a.after.lower()} is done.")
        elif loaded:
            loads[name] = loaded
        else:
            loads[name] = f"{a.ready.t:%H:%M}"
            notes.append(f"{name}: \"Loaded at\" is empty, the demo home's usual {a.ready.t:%H:%M} is used.")
        settings: dict = {}
        done = _hhmm(r[2].value, f"{w} · Must be done by", problems)
        if done:
            settings["done_by"] = done if (a.after or done > loads.get(name, "00:00")) else f"+1 {done}"
        kw, minutes = _num(r[3].value, f"{w} · Power", problems), _num(r[4].value, f"{w} · Run time", problems)
        if kw is not None:
            settings["kw"] = kw
        if minutes is not None:
            settings["minutes"] = int(round(minutes))
        how = _label(r[5].value).lower()
        if how in ("smart", "timer", "manual"):
            settings["start"] = how
        elif how:
            problems.append(f"{w} · How it is started: smart, timer or manual, found {r[5].value!r}")
        noisy = _label(r[6].value).lower()
        if noisy in ("yes", "no"):
            settings["noisy"] = noisy == "yes"
        elif noisy:
            problems.append(f"{w} · Noisy?: yes or no, found {r[6].value!r}")
        if not _empty(r[7].value):
            notes.append(f"{name}: \"When it really ran\" is not read. The house decides that itself.")
        if settings:
            machines[name] = settings

    # ----- Hot water -----
    draws, in_minutes = [], False
    for r in wb["Hot water"].iter_rows(min_row=5, max_col=3):
        if all(_empty(c.value) for c in r):
            continue
        at = _hhmm(r[0].value, f"Hot water · row {r[0].row} · Time", problems)
        minutes, kwh = _num(r[1].value, f"Hot water · row {r[0].row}", problems), _num(r[2].value, f"Hot water · row {r[0].row}", problems)
        if at is None or (minutes is None and kwh is None):
            problems.append(f"Hot water · row {r[0].row}: needs a time and minutes or kWh")
            continue
        in_minutes = in_minutes or kwh is None
        draws.append({"at": at, "kwh": round(kwh if kwh is not None else minutes * SHOWER_KWH_PER_MIN, 2)})
    if in_minutes:
        notes.append(f"Showers given in minutes count {SHOWER_KWH_PER_MIN:g} kWh a minute (8 litres a minute, warmed by 28 K).")
    if not draws:
        notes.append("No showers given: the demo home's usual ones are used.")

    if problems:
        raise SheetError("\n".join(f"  · {p}" for p in problems))

    # ----- the scenario -----
    start_state = {k: v for k, v in (("ev_soc", None if num("ev_soc") is None else round(num("ev_soc") / 100, 3)),
                                     ("tank_c", num("tank_c")), ("t_in", num("t_in"))) if v is not None}
    sun_part: dict = {"peak_kw": peak}
    for key in ("tilt", "azimuth"):
        if num(key) is not None:
            sun_part[key] = num(key)
    sun_part["actual"] = {"step_minutes": sun["step_minutes"], "kw": sun["values"]}
    if forecasts:
        sun_part["forecasts"] = sorted(forecasts, key=lambda f: f["asked_at"])
    raw: dict = {"title": f"{place or base.home.name} · {day:%a %d %b %Y}",
                 "subtitle": _label(raw_day["notes"]) or "a measured day",
                 "date": day.isoformat(), "market": market, "seconds_per_day": 90, "start": "05:30"}
    for key, value in (("home", home), ("sun", sun_part),
                       ("temperature", {"actual": {"step_minutes": temp["step_minutes"], "c": temp["values"]}} if temp else None),
                       ("prices", prices), ("routine", routine), ("loads", loads), ("machines", machines),
                       ("hot_water", draws), ("car", {"battery_kwh": num("ev_kwh")} if num("ev_kwh") is not None else None),
                       ("start_state", start_state), ("chapters", chapters)):
        if value:
            raw[key] = value
    return ImportedDay(raw, notes)


# =====================================================================================================================
#  filled sheet -> scenario file
# =====================================================================================================================

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "day"


def import_day(xlsx, out=None) -> tuple[Path, ImportedDay]:
    """Write the scenario file for a filled sheet and check that the engine can run it."""
    xlsx = Path(xlsx)
    imported = read_sheet(xlsx)
    raw = imported.raw
    place = raw.get("home", {}).get("name") or raw["market"]
    out = Path(out) if out else SCENARIO_DIR / f"{raw['date']}-{_slug(place)}.yaml"
    head = (f"# {raw['title']}\n"
            f"# Imported from {xlsx.name} by `python -m smarte import-day`. Inputs only: the world is described here, the\n"
            f"# house decides for itself (docs/SPEC.md §8.4). Change the sheet and import again rather than editing this.\n")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(head + yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, default_flow_style=None, width=110),
                   encoding="utf-8")
    load_scenario(out)                      # the same checks every scenario gets
    return out, imported
