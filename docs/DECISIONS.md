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
- Negative prices: first fixed by throttling, then corrected (see the next entry).
- Energy balance: leftovers under 0.05 kW disappeared. They are now sold or throttled.
- Comfort: below about -9 °C a 2.5 kW heat pump physically can't hold 20 °C. `backup_kw: 3.0` models the electric backup heater
  real air-source heat pumps have (Germany only). It adds only what the heat pump can't deliver in time. This extends §13.
- The 180 California "negative export" days were a validator mistake: California has no exchange price.

## 2026-11-05 · Export at negative prices (corrects the entry above)
Under EEG fixed feed-in, exporting at a negative exchange price pays 0 ct but is allowed, so the house keeps exporting. Export is
forbidden only when it costs money (sell price < 0, spot/direct-marketing mode). Throttling at negative exchange prices is optional:
`prices.export.grid_friendly_curtailment`, default off. The validator rule is now "no export when it costs money".

## 2026-11-05 · Hot water is planned
The planner covers the next shower with forecast spare sun first, then the cheapest non-expensive hours, aiming 1 °C above what's
needed. The controller's last call stays as the safety net and is the only thing that may heat in an expensive hour.

## 2026-11-05 · Machine days
`days:` per appliance (`daily` or a list), `after` machines follow. Defaults: washer Mon/Wed/Sat, dryer after it, dishwasher daily.
The per-cycle energy from §13 (3–3.6 kWh) is about three times a modern machine and is unchanged, because the demo uses those figures.

## 2026-11-05 · Clock changes
Python subtracts two times in one time zone by wall clock, so across a clock change one real minute could count as an hour.
All elapsed time now goes through UTC (`clock.elapsed`, `clock.later`). Demo and validation days are really 23 and 25 hours long.

## 2026-11-05 · Baseline details
- The baseline car charges to the level SmartE plans (`ev_target_soc`, at least the departure level), because the level SmartE really
  reaches isn't known yet during the day. The fair count evens out any remaining gap.
- "The price it replaces" = the mean over the next 24 h of the sell price in slots with forecast spare sun, otherwise the buy price.
- Warmth in the house also counts as carried energy, in both directions, not only car and hot water.
- The baseline thermostat has no night setback, as in §5.3.

## 2026-11-10 · Demo day inputs (M1)
- The family goes out on foot 13:00–16:00 and the car stays plugged in (`routine.weekend`: leave, back, `car: home`).
  The dryer can only be started by hand, so it waits for them: at 16:00 "YOU'RE HOME ► THE DRYER STARTS".
- Chapters added: 13:00 goes out, 16:00 comes home, 18:30 dinner and expensive power.
- The cloud at 11:00 makes charging *slow* (4.0 → 0.9 kW), not pause, because 1 kW of sun is still spare. The washer doesn't
  wait for the cloud: it was planned for 12:00, the cheapest time (selling pays nothing then). The caption says what really happens.

## 2026-11-10 · Stories (M1, §5.4 / §8.3)
- The controller now gives each device a short reason code (`Decision.codes`) and records which machines started on sunshine
  (`Decision.started`). Stories read these, never the status texts.
- A lasting effect becomes a story after 10 simulated minutes. Gaps under 5 minutes don't break it. A story that was told can only
  come back after 10 minutes off (car powering the house, heat pump resting: 2 h; buying, car charging: 1 h), so one evening
  doesn't repeat itself.
- Captions follow what happened, so they can differ from the table: "CHARGING SLOWS" instead of "PAUSES", "NOT ENOUGH SUN"
  instead of "NO SUN" when a little sun is there, "WE BUY ONLY WHAT WE NEED" unless it's really one of the cheapest hours.
- Added stories not in the table, all `info`: a machine starting in a cheap hour or at its deadline, the water heater heating for
  the next shower, the car charging from the grid for the next trip, panels turned down when selling would cost money,
  "YOU'RE BACK AT 16:00 / YOU GET UP AT 07:00 ► WE WARM/COOL THE HOUSE NOW".
- Morning plan = wake-up + 30 min (07:30 on the demo day). End of day = 22:00, with the fair count so far.
- When someone comes home and a hand-started machine starts in the same minute, it's one story, not two.

## 2026-11-10 · Today items and per-job savings (M1, §5.5 / §5.6)
- "Usual time" = as soon as the machine is loaded and allowed, which is what the baseline house does. A job's saving is the cost there
  minus the cost at the planned time, with the same slot prices (sun used is worth its selling price).
- A timer machine planned later than its load time becomes a task: "Set the washer timer to 4½ hours".
- The planner now also plans a machine that is loaded in the same minute (it used to skip it until the next re-plan, so the
  07:30 morning message missed the washer).

## 2026-11-10 · Replay a real past day (M1, §5.9)
- Weather: Open-Meteo archive (ERA5, has irradiance on tilted panels), else the archived forecasts for days ERA5 doesn't have
  yet (about the last 5 days). Prices: aWATTar for that date. Cached in `.cache/` per date. Offline: the built-in curves for that date.
- In a replay the forecast is what really came (perfect foresight). That flatters SmartE a little. Use scenarios for surprises.

## 2026-11-10 · Real Arduino instead of the Wokwi house (replaces M2)
The user dropped the Wokwi house. The first real board is an UNO R4 WiFi with three LEDs (red pin 8, yellow 9, green 10) and a
photo resistor on A0. New sketch `demo/arduino/smarte_light` (traffic light) next to the full-house sketch.
- Green = the sun has power to spare (selling, storing in car, tank or house), yellow = the house runs on its own power and nothing
  is spare or bought, red = buying from the grid. Computed in the controller (`Outputs.light`).
- The R4 doesn't reset when the port opens, so the laptop asks `HELLO?`. The answer picks the command set (house or light).
- `smarte hwtest` finds the board, uploads the sketch with arduino-cli when needed, tests the LEDs, and calibrates the photo sensor
  (covered = dark, room light = bright, saved in `.cache/sensor_calibration.json`, used by every run with a board).


## 2026-11-10 · The board: red/green + servo washer; a harder cloudy day
- The yellow LED is gone. Pin 9 drives a servo, the washing machine: it swings 35–145° while the washer runs and rests at 90° when
  it's off (`M <0-255>`). Green = we use our own energy (sun, car) and sell what's left. Red = we buy from the grid.
- Demo days run at 90 s per day.
- Scenario clouds can be `forecast: true` (the weather service saw them coming), otherwise they stay a surprise. Real cloudy
  mornings are forecast, and that's what lets the plan see that a short gap is too short for a 90-minute wash.
- `demo/scenarios/demo-day-de-cloudy.yaml` (Sat 2026-06-27): grey until 13:30 with a sunny gap 09:30–10:00. The washer waits
  through the gap and starts at 13:30 on sunshine, then the dryer follows at 15:00. New story "SUN FOR A MOMENT ► THE WASHER STILL
  WAITS" (only for a machine planned later the same day). The car story needs at least 0.5 kW of charging.

## 2026-11-17 · A forecast that changes during the day (cloudy demo day)
- New scenario input on a cloud: `forecast_from: "11:00"` = the weather service only sees this cloud from 11:00 on. Before that
  its forecast is too rosy. `forecast: true` still means "seen all day", no key means "never seen" (a surprise). Both keys on one
  cloud are rejected. This is an input about the world: the script never says what the house does with it.
- The cloudy day (`demo-day-de-cloudy.yaml`) now uses it: in the morning the forecast promises sun from 12:00, at 11:00 it says
  the clouds stay until 14:00. The washer is planned for 12:00, moves to 14:00 when the new forecast arrives, and the dryer
  follows at 15:30. Tests move the late cloud to other times and the plan follows each time.
- The runner fetches forecast (every 30 min) and prices (every 60 min) by the house's clock and plans again with the answer. It
  used to count real minutes, so a 90-second demo day never asked twice. A source that downloads (Open-Meteo, aWATTar) is still
  asked at most that often in real time; scripted sources (`local = True`) are asked whenever the house's clock says so.
- New story `replan`: "NEW FORECAST: SUN ONLY FROM 14:00 ► THE WASHER WAITS UNTIL 14:00". It is told when a machine's planned
  start moves by 30 minutes or more between two plans and the sun the forecast promises for the old or the new run changed by at
  least half the machine's power. A plan that moves for another reason (someone leaves, a price) is not this story. It sends the
  new notification `plan_changed` ("New forecast: the washer starts at 14:00 instead of 12:00.").
- "Cloudy, sun from 12:00" (morning message, Today headline) now means when the sun is out. It used to subtract the machines
  the plan itself had put into the sun, so with the washer at 12:00 and lunch at 12:30 it said "sun from 13:15".
- Open: the washer is a `timer` machine. The engine moves its start after the timer was set, which a real delay timer can't do
  without someone setting it again. For the demo the washer behaves like a `smart` one.


## 2026-11-17 · A calmer demo day
A 90-second day showed 12 to 14 big captions, and the app's Today screen rewrote itself about 50 times. Now:
- Stories have headline moments (severity `story` / `big`) and quiet ones (`info`). Headlines: the morning plan, a machine
  starting, a surprise cloud, a new forecast, selling pays nothing, the car powers the house, someone comes home, the day's
  savings, the car charging on sun (once a day). Quiet: water heated by the sun, warming before pricey hours, the heat pump
  resting, buying, showers. A cloud the forecast saw coming is quiet too. Both demo days now have 8 headlines.
- "SUN FOR A MOMENT ► THE WASHER STILL WAITS" is only told when the forecast says the sun halves before the run would be done.
  It used to appear on the sunny morning as well.
- Director: the big caption only shows headline moments, each for at least 6 seconds, and skips ones the clock left behind
  after a jump. The default view is simple (house, sun / price / who's home, car / washer / dryer / grid, one caption).
  "Details" (key I) brings back the numbers line, the other chips, the energy chart, the story log and the key hints.
- App, Today headline: it follows the big things (a machine runs, what kind of day it is, pricey hours, a good time to run
  things) and no longer flips between "power comes from the grid" and "runs on its own power" (that one needs about 45 minutes
  of buying). Headline changes per day: 11 before, 6 to 7 now.
- App, Today list: a stretch that already began says "until 12:30" instead of a start time that moved every 15 minutes, and
  tomorrow's stretches are left out. List changes per day: 59 / 46 before, 15 to 17 now.
- App, Today list: the "Sunny & cheap" and "Pricey hours" rows are gone from the list (the API still sends them as `info`).
  By day the timeline shows them, in the evening the headline says it.

## 2026-11-17 · Live mode: real time, real data
- A third choice next to the two demo days (Director "Days", the app, `make live`, `--day live`): the real clock, the
  Open-Meteo forecast, the aWATTar exchange prices and the photo sensor on A0 as the sun (`sun_mode = sensor`). Without a board
  the forecast stands in for the sensor. The home is `engine/config/germany.yaml` (`--live-config` picks another one).
- Nothing is scripted, so pause, speed, chapters, jumps and the world buttons answer with an error in live mode.
- The live frame names its sources (`sources`: weather, prices, sun, the sensor's raw A0 reading), and the Director shows them
  next to a LIVE badge. Its caption says what the house does right now (`now`: cause and effect from the last decision),
  because a story needs 10 real minutes to count.
- The backend now uses the photo sensor calibration from `smarte hwtest` (`.cache/sensor_calibration.json`). It didn't before,
  so with the real board (dark 998, bright 921) the sensor read as "always bright" and did nothing on demo days either.

## 2026-11-17 · A day from real data: the day sheet and its importer
- `python -m smarte day-sheet <file.xlsx>` writes an empty Excel sheet for one day (the copy in the repo is
  `demo/data/SmartE-day-data-template.xlsx`). `python -m smarte import-day <file.xlsx>` makes a scenario file of a filled one
  in `demo/scenarios/<date>-<place>.yaml`, runs it once and prints the day's headline moments. The backend lists every scenario
  file with a `title` in that folder, so an imported day appears in the Director and the app next to the two scripted days.
- Scenario files can now hold measured curves, all inputs: `sun.actual` (kW, 96 quarter hours or 24 hours), `sun.forecasts`
  (what the weather service promised, each with `asked_at`), `temperature.actual`, `prices.exchange` (ct/kWh) with
  `fees_ct_per_kwh`, `vat_percent`, `sell_ct_per_kwh`, plus `home`, `car.battery_kwh`, `machines` (done by, power, run time,
  how it is started, noisy), `routine.meals` / `quiet_hours`, `title`, `subtitle`.
- The forecast the house sees is the latest snapshot asked at or before now. An hour a later snapshot leaves empty keeps the
  earlier value. Before the first snapshot of the day the house holds that first one. Without snapshots the forecast is what
  really happened, so nothing gets re-planned.
- One day is described, so the days before and after look the same (the plan looks 36 hours ahead).
- Never read from the sheet: "when it really ran", measured house use, cloud cover. A timeline note that says what the house
  does ("the washer waits") doesn't become a chapter. `machines` rejects any key that isn't a setting.
- Conversions the importer makes, each printed as a note: W/m² on the panel to kW (system size × 85 %), a final price back to
  the exchange price (fees and VAT taken off), shower minutes to 0.25 kWh a minute, empty night rows of the sun to 0.
- Not supported yet: a price curve for the California home (it pays by a fixed plan), a car that leaves at other times than
  the people, machines other than washer, dryer and dishwasher.
- `openpyxl` is needed for the sheet only (`engine[xlsx]`, part of `engine[dev]` and so of `make setup`). The engine itself
  still runs without it.
- "Sun from 12:00" now needs a stretch of more than an hour. With forecasts in whole hours, one sunny hour used to count.

## 2026-11-17 · Photo sensor: the calibration was upside down; a phone light is full sun
- Measured on the real board: covered 546, room light 918, phone light 983. It reads higher when it gets brighter (5 V –
  photo resistor – A0 – 10 kΩ – GND). The saved calibration said dark 998, bright 921, so in live mode a phone light made
  the sun go down. Cause: `smarte hwtest` took "the extreme reached first" as dark.
- `smarte hwtest` now asks for three steps on purpose (leave it alone, cover it, phone light on it) and takes the direction
  from the covered step (`three_point_calibration`). It saves `dark_raw`, `bright_raw` (room light) and `sun_raw`.
- Live mode (the sensor is the sun) measures light by the photo resistor's conductance, not the raw reading. The reading is
  a voltage divider and flattens near the top: room and phone light are 65 counts apart, covered is 370 below. By
  conductance the room is about a third of the phone's light: phone light 6 kW, room light about 1.9 kW, covered 0.
- If a calibration has no `sun_raw`, live mode learns it: clearly more light than anything so far (1.5× at first, 1.15×
  later), held for 4 readings, becomes the top and is saved with the calibration. A single flash doesn't count.
- Scripted days are unchanged: room light is "the sky as scripted", covering the sensor is a cloud, a phone light adds nothing.
- The Director shows the light on the sensor in percent instead of the raw number (`sources.sensor_light`).

## 2026-11-19 · The split screen for the demo video (`/video`)
- A new page next to the Director, made to be recorded: 1920 × 1080, scaled to the window.
  `make video DAY=cloudy SECONDS=240` starts the backend with that day and opens the page.
- Second version, after the first was "overwhelming" and "too AI-looking": it shows as little as the sketch did.
  Left two thirds: the sky with the sun (a plain disc on a dotted line, its way across the day) and flat clouds, a free
  rectangle for the film of the physical house (860 × 484 at 210, 316; key G makes it pure green for keying), and one
  caption with one coloured word. Right third: the analog clock with the time under it, and the three machines in the order
  they run: name and time, the old time struck through when a new plan moved it, "until 15:30" and a bar while it runs,
  "done" after. A dot travels down the line between them: where the day is. Gone: the drawn car and grid pole, the power
  dots, the icon next to the caption, the date, "saved today", the sun chart with forecast and pricey hours, and the
  car / heat pump / hot water chips. The message still carries that data (`strip`, `chips`, `flows`, `saved`).
- Under the machines: the car's battery. A bar and a percentage; the dim part is what was in the car when the day began,
  the bright part what the day added. While power flows the bright part and the number take the colour of where it comes
  from or goes (sun gold, grid red, powering the house blue), with one word next to it ("charging", "powering the house").
- The battery has a line at what the car keeps (`car.keep`: the engine's own floor, the larger of its reserve and what
  the next trip needs), with "keeps 20%" under it. A machine that runs on the car's power is blue, not grid red.
- The video has its own day, `demo-day-de-evening.yaml` (`make video` starts it): the cloudy Saturday with two inputs
  changed. Clouds again from 17:00 (2 % of the sun gets through) with half an hour of sun at 18:00, and a car that keeps
  20 % instead of half. Everything else is the cloudy day: the washer is planned for 12:00 and the 11:00 forecast moves
  it to 14:00, the dishwasher waits for tomorrow's sun. The house now leans on the car in the grey morning (45 → 37 %),
  the afternoon sun puts a little back (40 %), and the grey evening runs on it (36 % at midnight).
  The two Director days were left alone: their stories are pinned by tests and the calm rule (this day has nine
  headline moments).
  Tried and taken out again, both mine and both confusing in the video: building this day on the sunny Saturday (the
  washer then simply runs at 12:00), and a dishwasher that has to be clean by 23:30 (the engine starts it at 21:30, the
  last possible and cheapest start). A smaller car (40 kWh) would make the bar move more; the house only needs about
  4 kWh on a summer evening, which is 7 % of this 60 kWh car. Not done: it wasn't asked for.
- New scenario input `car.keep_percent`: the least the car keeps. It sets the home's `reserve_soc` and
  `needed_soc_at_departure` (the house's floor is the larger of the two).
- Clouds are kept few on purpose: at most three drift across the sky, they thin out near the sun, and one stays with the
  sun and covers part of it. Only when over 90 % of the sun is missing do they close over it. A grey sky still gives the house some sun, and "running on sunshine" under a
  sky full of clouds was hard to believe. How many there are still comes from `cloud_cover`.
- Everything on it comes from the engine (`GET /v1/demo/video`, WebSocket `/v1/demo/video/stream`, 5 messages a second):
  the caption from the decision, the list from the plan, the sky from the sun the house really gets. Nothing is scripted
  on the page, so changing a scenario's inputs changes the video. It reads the same session that drives the Arduino, the
  Director and the app, live mode included. The page only moves the clock smoothly between messages.
- The sun crosses from left to right between the day's sunrise and sunset. It is fainter and redder when the clear-sky sun
  is weak (morning, evening) and full at the day's best moment. Clouds = what is missing from the clear sky right now
  (`cloud_cover`): the scripted clouds, an injected cloud (key C), a hand over the photo sensor. On a measured day the
  clear sky is the measured curve with its dips filled in, so a passing cloud shows and a hazy morning doesn't.
- The machines' list needs a memory the engine doesn't have, so the backend keeps a `Watch` per day (`watch.py`): first
  plan, where a new plan moved it (in steps of at least 30 minutes, the same step that makes a `replan` story), when it
  really ran.
- The big caption is one of six (running on sunshine, sunshine charges the car, buying from the grid, the car powers the
  house, the grid charges the car, panels turned down). Minute by minute the house flips between them when sun and need
  are close, so the caption shows what the house mostly did over the last 20 minutes and switches at a 60 % share: about
  a dozen changes a day, never two within ten minutes. The car is named only when it takes at least 0.5 kW.
- The Director's headline stories take the line under the caption for 7 seconds each (cause → effect, in sentence case);
  otherwise that line is empty. Key I fills it with what else is going on ("the washer is running · we sell what's
  left"). The morning message is left out: it belongs to the phone.
- Fonts are the Mac's own (Avenir Next Condensed Heavy, DIN Alternate), so recording needs no network.
