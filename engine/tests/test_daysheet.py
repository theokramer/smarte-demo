"""The day sheet: an empty Excel file to collect one day's data, and the importer that makes a demo day of it."""
import math
from datetime import time
from pathlib import Path

import pytest
import yaml

openpyxl = pytest.importorskip("openpyxl")

from smarte.daysheet import SheetError, import_day, read_sheet, write_template
from smarte.rehearse import rehearse
from smarte.scenario import ScenarioError, load_scenario

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "demo/data/SmartE-day-data-template.xlsx"
SPOT = [9.2, 8.8, 8.5, 8.3, 8.5, 9.2, 10.5, 11.8, 11.2, 9.5, 7.5, 5.5, 4.0, 3.2, 3.5, 5.0, 7.8, 11.2, 14.5, 15.8, 15.8, 14.5,
        12.0, 10.0]


def clear(h):
    return 5.0 * max(0.0, math.sin(math.pi * (h - 5) / 16)) if 5 <= h <= 21 else 0.0


def sky(h, grey_until):
    """A grey day with a sunny gap 09:30-10:00 that clears at `grey_until`."""
    return clear(h) * (0.12 if h < grey_until and not 9.5 <= h < 10 else 1.0)


def row(ws, label):
    return next(r for r in ws.iter_rows() if r[0].value == label)


def filled(tmp_path, change=None, clears=14, forecast_first=12, asked_again="11:00"):
    """A sheet filled the way a person would: grey until `clears`, the 06:00 forecast promised sun from `forecast_first`,
    the forecast asked at `asked_again` got it right. `change(workbook)` edits it before it is saved."""
    path = tmp_path / "day.xlsx"
    write_template(path)
    wb = openpyxl.load_workbook(path)
    for label, value in {"Date": "2026-06-30", "Place": "Werder", "Latitude": 52.38, "Longitude": 12.93,
                         "Time zone": "Europe/Berlin", "Market": "DE", "Solar system size": 6,
                         "Fees on top of the exchange price": 17, "VAT": 19, "Price for power you sell": 7.78,
                         "Car battery when the day starts": 45, "Car battery size": 60,
                         "Hot water tank when the day starts": 48, "Room temperature when the day starts": 20.5,
                         "Notes about the day": "grey until 14:00"}.items():
        row(wb["Day"], label)[1].value = value
    t = wb["Timeline 15 min"]
    for i in range(96):
        h = i / 4
        if 4.5 <= h <= 21.5:                               # an inverter writes nothing at night
            t.cell(5 + i, 2).value = round(sky(h + 0.125, clears), 2)
        if i % 4 == 0:                                     # hourly sources: only the :00 rows
            t.cell(5 + i, 3).value = round(16.5 + 4.5 * math.cos(2 * math.pi * (h - 15) / 24), 1)
            t.cell(5 + i, 4).value = SPOT[i // 4]
    t.cell(5 + clears * 4, 7).value = "The sky clears"
    f = wb["Forecast snapshots"]
    f["B4"].value, f["C4"].value = time(6, 0), asked_again  # a real time cell and typed text
    again = int(asked_again[:2])
    for h in range(24):
        f.cell(6 + h, 2).value = round(sky(h + 0.5, forecast_first), 2)
        if h >= again:                                     # the later forecast only covers the rest of the day
            f.cell(6 + h, 3).value = round(sky(h + 0.5, clears), 2)
    for label, a, b in (("Wake up", time(7, 0), None), ("Go to sleep", "23:00", None), ("Breakfast", "07:15", "07:45"),
                        ("Dinner", "18:30", "19:15"), ("Quiet hours (no noisy machines)", "22:00", "07:00")):
        r = row(wb["People"], label)
        r[1].value, r[2].value = a, b
    for name, vals in {"Washer": ["07:30", "21:00", 2.0, 90, "smart", "yes"], "Dryer": [None, "22:00", 2.5, 75, "manual", "yes"],
                       "Dishwasher": ["19:30", "17:00", 1.8, 120, "smart", "no"]}.items():
        for c, v in zip(row(wb["Machines"], name)[1:], vals):
            c.value = v
    w = wb["Hot water"]
    w["A5"].value, w["B5"].value = "06:45", 10
    w["A6"].value, w["C6"].value = "21:00", 1.5
    if change:
        change(wb)
    wb.save(path)
    return path


def hm(story):
    return story.t.strftime("%H:%M")


def start_of(r, machine):
    return next(hm(s) for s in r.stories if s.kind == "machine_start" and s.effect["kind"] == machine)


def test_the_empty_sheet_says_what_is_missing():
    """The sheet in the repo is the one the importer reads, and an empty one names every must-have at once."""
    with pytest.raises(SheetError) as e:
        read_sheet(TEMPLATE)
    said = str(e.value)
    for must in ("Day · Date is empty", "Timeline · Sun is empty", "People · Wake up is empty", "People · Go to sleep is empty"):
        assert must in said


def test_a_filled_sheet_becomes_a_day_the_house_plans_by_itself(tmp_path):
    out, day = import_day(filled(tmp_path), tmp_path / "day.yaml")
    sc = load_scenario(out)
    assert sc.title == "Werder · Tue 30 Jun 2026" and sc.cfg.home.name == "Werder" and sc.cfg.home.latitude == 52.38
    assert sc.cfg.routine.weekdays.leave is None            # nobody leaves: the demo home's commute is gone
    assert sc.cfg.appliance("Washer").start == "smart" and sc.cfg.appliance("Dishwasher").done_by.plus_days == 1
    assert [round(k, 2) for _, k in sc.cfg.water.draws] == [2.5, 1.5]      # 10 minutes of shower, and 1.5 kWh
    assert sc.cfg.ev.start_soc == 0.45 and sc.cfg.water.start_c == 48
    fc, noon = sc.forecast(), sc.start.replace(hour=12, minute=30)
    assert fc.solar_kw(noon) > 4 and fc.actual_solar_kw(noon) < 1          # the 06:00 forecast was too rosy
    fc.refresh(sc.start.replace(hour=11))
    assert fc.solar_kw(noon) < 1 and fc.solar_kw(sc.start.replace(hour=9, minute=40)) > 3   # 11:00 forecast; older hours stay
    assert fc.temperature(noon) == pytest.approx(19.7, abs=0.2)
    assert sc.prices().spot_at(noon) == pytest.approx(0.04)
    assert any("night" in n for n in day.notes) and any("0.25 kWh a minute" in n for n in day.notes)

    r = rehearse(str(out))
    moved = [s for s in r.stories if s.kind == "replan"]
    assert [(hm(s), s.effect["value"]) for s in moved] == [("11:00", "12:00 → 14:00")]
    assert start_of(r, "washer") == "14:00" and start_of(r, "dryer") == "15:30"
    assert "sun from 12:00" in next(s for s in r.stories if s.kind == "morning_plan").detail
    assert ("14:00", "The sky clears") in sc.chapters


@pytest.mark.parametrize("clears, first, again, moved, washer", [
    (15, 12, "10:00", ("10:00", "12:00 → 15:00"), "15:00"),   # other data, another plan
    (12, 12, "11:00", None, "12:00"),                           # the first forecast was right: nothing to change
])
def test_the_plan_follows_the_data_in_the_sheet(tmp_path, clears, first, again, moved, washer):
    out, _ = import_day(filled(tmp_path, clears=clears, forecast_first=first, asked_again=again), tmp_path / "day.yaml")
    r = rehearse(str(out))
    assert [(hm(s), s.effect["value"]) for s in r.stories if s.kind == "replan"] == ([moved] if moved else [])
    assert start_of(r, "washer") == washer


def test_what_the_house_did_is_never_read_from_the_sheet(tmp_path):
    def change(wb):
        row(wb["Machines"], "Washer")[7].value = "08:00"                        # "when it really ran"
        wb["Timeline 15 min"].cell(5 + 44, 7).value = "The washer waits for the sun"
    out, day = import_day(filled(tmp_path, change), tmp_path / "day.yaml")
    text = out.read_text(encoding="utf-8")
    assert "08:00" not in text and "waits" not in text
    assert any("When it really ran" in n for n in day.notes) and any("left out as a chapter" in n for n in day.notes)
    assert start_of(rehearse(str(out)), "washer") == "14:00"


def test_weather_data_and_final_prices_are_converted(tmp_path):
    def change(wb):
        row(wb["Day"], "Sun column holds")[1].value = "W/m² on the panel"
        row(wb["Day"], "Price column holds")[1].value = "what you pay"
        t = wb["Timeline 15 min"]
        for i in range(96):
            if t.cell(5 + i, 2).value is not None:
                t.cell(5 + i, 2).value = 800
            if t.cell(5 + i, 4).value is not None:
                t.cell(5 + i, 4).value = 30.94                                  # (9 + 17) * 1.19
    day = read_sheet(filled(tmp_path, change))
    assert max(day.raw["sun"]["actual"]["kw"]) == pytest.approx(800 / 1000 * 6 * 0.85)
    assert set(day.raw["prices"]["exchange"]["ct_per_kwh"]) == {9.0}
    assert day.raw["prices"]["exchange"]["step_minutes"] == 60 and day.raw["sun"]["actual"]["step_minutes"] == 15


def test_everything_wrong_is_named_at_once(tmp_path):
    def change(wb):
        wb["Timeline 15 min"].cell(5 + 50, 2).value = None                       # a hole in the sun at 12:30
        wb["Forecast snapshots"]["C4"].value = None                              # a snapshot without its time
        row(wb["People"], "Leave home")[1].value = "08:00"                       # leaves, never comes back
        row(wb["Machines"], "Washer")[5].value = "by hand"
        row(wb["Day"], "Solar system size")[1].value = "six"
    with pytest.raises(SheetError) as e:
        read_sheet(filled(tmp_path, change))
    said = str(e.value)
    for part in ("Sun: 1 empty quarter hours (first: 12:30)", "snapshot 2 has values but no \"Asked at\"",
                 "Leave home and Come back", "smart, timer or manual", "Solar system size: expected a number"):
        assert part in said, part


def test_a_scenario_never_holds_when_a_machine_runs(tmp_path):
    out, _ = import_day(filled(tmp_path), tmp_path / "day.yaml")
    raw = yaml.safe_load(out.read_text(encoding="utf-8"))
    raw["machines"]["Washer"]["started_at"] = "12:00"
    out.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ScenarioError, match="not an input"):
        load_scenario(out)
    del raw["machines"]["Washer"]["started_at"]
    raw["sun"]["actual"]["kw"] = raw["sun"]["actual"]["kw"][:50]
    out.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ScenarioError, match="don't make a day"):
        load_scenario(out)
