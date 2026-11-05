# Decisions and deviations

Running log. Newest entries at the bottom. `docs/SPEC.md` is the source of truth; anything that differs from it is noted here.

## 2026-11-05 · Only the world is simulated (rule)
Scenario files contain **inputs only**: routine (including outings), load times, start temperatures, weather, prices.
They never contain outcomes. The schema check rejects outcome fields. Chapter titles describe what happens in the world
("11:00 a cloud passes"), not what the engine does. Every Director caption comes from a real engine decision.
The story is whatever really happens. If a story doesn't happen, change the world or fix the engine, never the script's claim.
Also in SPEC §8.4.

## 2026-11-05 · §8.4 demo day numbers may change
A probe of the spec's day against the engine showed several chapters that wouldn't be true (car powering the house at 18:00
while the sun still exceeds the load, washer finished before the cloud, nobody ever arriving on an all-home Saturday).
The inputs get tuned under the rule above. Each change is logged here when the scenario is written (M1).

## 2026-11-05 · "Saved today" is a fair count
Tick-by-tick cost alone flatters SmartE: it pays today for a fuller car and it pushes the dishwasher into tomorrow.
So the comparison adjusts for what is carried into tomorrow: stored energy (car, hot water) is valued at the price it replaces,
and a postponed job counts as a cost tomorrow, not a saving today. The baseline car, which never "arrives" on a day it stays
home, charges at full power from the start of the day up to the level SmartE reaches.

## 2026-11-05 · Scope of M1 extended
Added `make validate` (365 days, DE and CA, with a short version in `make test`) and `run --replay <date>` (real past day).
The year validation covers winter and California now; the CA and winter *scenarios* stay in M8.

## 2026-11-05 · Deferred or dropped from the spec
- Home battery (§5.7) is not in the M1 deliverable: deferred.
- `engine/config/demo-day.yaml` (§2) was never defined: dropped. A scenario names its base config instead.
- Story captions are English only for now; Today items are German and English.

## 2026-11-05 · Monorepo details (M0)
- The test count in the spec (24) was out of date: 34 tests at the time of the move.
- `requirements.txt` is replaced by `engine/pyproject.toml` (`pip install -e "engine[dev]"`).
- `start_mac.command` and `start_windows.bat` stay in the root so they can be double-clicked.
- `wokwi.toml` moved to `demo/wokwi/`, so Wokwi needs that folder opened or the config selected.

## 2026-11-05 · Live APIs checked (M1)
Open-Meteo and aWATTar both answer, and `python -m smarte plan` runs on live data. aWATTar matched the parser (hourly rows, Eur/MWh).
Open-Meteo did not: it applies one fixed UTC offset to a whole response, the one in force at request time, so a June day requested
in November came back an hour off. The parser now reads `utc_offset_seconds`. Real responses are fixtures in `engine/tests/fixtures/`.

## 2026-11-05 · Year validation: what it found and what changed (M1)
Full lists: `docs/validation/`. 1,132 day-failures before, 0 after, on the default year and three other seeds.
- Hot water: showers took the tank below the minimum. The tank now heats ahead of each shower, whatever the price.
- Car: forecast sun that never came left it up to 0.48 points short. It now gets a last-call grid charge, only what the trip needs.
- Negative prices: the house fed in at 0 ct while the exchange price was negative. It now throttles the panels. This costs no
  money but discards energy (about 620 kWh a year in the synthetic German year).
- Energy balance: leftovers under 0.05 kW disappeared. They are now sold or throttled.
- Comfort: below about -9 °C a 2.5 kW heat pump physically can't hold 20 °C. `backup_kw: 3.0` models the electric backup heater
  real air-source heat pumps have (Germany only). It adds only what the heat pump can't deliver in time. This extends §13.
- The 180 California "negative export" days were a validator mistake: California has no exchange price.
