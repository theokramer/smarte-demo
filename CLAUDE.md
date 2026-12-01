# SmartE — project context for Claude

## What SmartE is
An app + logic that helps homeowners with rooftop solar **use their own solar energy at the right time**
instead of exporting it for little money and buying expensive grid power later.
- **Primary market: Germany** (feed-in tariff EEG ~7.8 ct/kWh for new ≤10 kWp systems in 2026, 0 during negative
  exchange-price hours (Solarspitzengesetz); household price ≈ 35 ct or dynamic = exchange price + fees + VAT).
- **Secondary: California** (NEM 3.0 / Net Billing: export ≈ 4 ¢ avg vs ≈ 39 ¢ import, PG&E peak 4–9 pm).
- Built as a UC Berkeley course project (CIVENG 186, Team 6) by Theo; a physical **demo house** (wood, LEDs,
  a small motor, a photo sensor, Arduino UNO R4 WiFi) shows the logic live.
- User-facing design principle: **insanely easy** — plain language, money and times instead of kW/kWh, one tap per question.

## This folder (`smarte-demo`) = the "brain" for the demo house
Python program that decides, from **weather forecast** (sun + outdoor temperature), **electricity prices**, the household
**routine** (who is home when) and the **photo sensor** (= the sun), what the house does with its solar power, and
sends simple commands to the Arduino. See `README.md` for usage.

Monorepo: `engine/` (this Python package, config, tests), `demo/` (sketch, Wokwi), `docs/` (`SPEC.md` = source of truth,
`DECISIONS.md` = deviations). `backend/` and `ios/` follow in later milestones (SPEC §11).

```
engine/smarte/config.py      YAML config -> dataclasses (routine, rooms, climate, water heater, appliances, ev)
engine/smarte/house.py       who is home, fixed loads, heat-pump & water-tank physics, machine jobs, commuting car
engine/smarte/weather.py     Open-Meteo (irradiance on tilted panels + temperature) + offline curves
engine/smarte/prices.py      aWATTar / ENTSO-E day-ahead (DE), time-of-use schedules (US), EEG / spot feed-in
engine/smarte/planner.py     36 h plan in 15-min slots: machine start times, expensive/cheap hours, EV strategy
engine/smarte/controller.py  decision every tick (priority order below) + per-device status texts
engine/smarte/runner.py      main loop; overrides for sun / outdoor temp / someone home (dashboard)
engine/smarte/dashboard.*    browser dashboard on http://localhost:8000 (stdlib only)
engine/smarte/arduino.py     serial protocol, SerialLink (real port or rfc2217:// URL), SimulatedLink
engine/smarte/scenario.py    scripted days (inputs only, whitelist schema)
engine/smarte/baseline.py    the same house without SmartE + the fair "saved" count
engine/smarte/story.py       Director stories (SPEC §8.3): cause ► effect from consecutive decisions, 10-min debounce
engine/smarte/today.py       Today items for the app (money + times, never kW), DE/EN; morning message
engine/smarte/daysheet.py    day sheet (Excel): `smarte day-sheet` writes the empty one, `smarte import-day` makes a scenario of a filled one
engine/smarte/rehearse.py    `make rehearse`: the demo day headless, chapter by chapter, checks all story types
engine/smarte/validate.py    `make validate`: 365 days per market, every promise checked each tick
engine/smarte/clock.py       clocks; use `elapsed`/`later` for real time, never subtract local times
backend/smarte_backend/video.py + watch.py + static/video.html   the split screen for the demo video (`/video`, `make video`)
demo/arduino/smarte_house/smarte_house.ino   full demo-house sketch (8 LED channels, motor, EV bar; Wokwi)
demo/arduino/smarte_light/smarte_light.ino   the real board today: traffic light R/Y/G on pins 8/9/10, photo sensor A0
demo/wokwi/           diagram.json, wokwi.toml, build/ (open this folder in VS Code for Wokwi)
engine/config/germany.yaml, california.yaml, wokwi.yaml
engine/tests/test_smarte.py  tests incl. full simulated days (energy balance, comfort kept)
```

### Decision order every tick
1. Can't wait: fridge, lights (home + awake + dark), cooking at mealtimes
2. Machines at their planned time if allowed (`manual` needs someone home & awake, `noisy` not in quiet hours)
3. Heat pump/AC: stay in the comfort band (wider when away/asleep; starts early enough before wake-up / coming home),
   store spare sun as warmth/coolness, rest through expensive hours
4. Water heater: never below min, ready for showers, spare sun up to 65 °C
5. Leftover: car (if home and stored kWh is worth more later than selling now) → sell (or throttle if price < 0);
   shortfall: car powers the house in expensive hours (bidirectional, above departure level) → else buy

### Arduino protocol (115200 baud, text lines)
Laptop → Arduino: `L <1-8> <0|1>` LED channels (1–3 rooms, 4 heat pump, 5 water heater, 6 dryer, 7 dishwasher,
8 someone home), `M <0-255>` washer motor, `EV <0-4> <C|D|I>` EV bar + mode, `G <B|S|O>` grid buy/sell/off, `PING`.
Arduino → laptop: `HELLO smarte-house 1`, `S <0-1023>` photo sensor 5×/s, `OK`/`PONG`/`ERR …`.
Failsafe: 5 s without messages → motor off. Default pins are at the top of the sketch.
Traffic-light board (`smarte_light`, answers `HELLO smarte-light 1` to `HELLO?`): only `T <R|Y|G|O>`, `LED <R|Y|G> <0|1>`,
`PING`; it also sends `RAW <A0..A5>` once a second. Green = sun to spare, yellow = own power (sun/car), nothing spare,
red = buying. The laptop picks the command set from the HELLO. Failsafe: yellow blinks. `make hwtest` uploads it and tests it.

### Run / test
```
make setup && source .venv/bin/activate
make test                                             # = python -m pytest -q engine/tests
make compile                                          # sketch -> demo/wokwi/build
python -m smarte run --demo --open                    # 1 day = 3 min, simulated Arduino, dashboard
python -m smarte run --demo --port <port|rfc2217://localhost:4000> --open
python -m smarte calibrate --port <port>              # photo sensor dark/bright -> config
python -m smarte run --scenario demo/scenarios/demo-day-de.yaml --open   # the scripted demo day
python -m smarte run --demo --replay 2026-06-20 --open                   # a real past day (Open-Meteo + aWATTar history)
make rehearse                                         # the demo day's stories, must show 12 of 12 types
make demo                                             # backend + Director (http://localhost:8000/director) + iOS app
make video SECONDS=240                                # backend + the video split screen (http://localhost:8000/video);
                                                      # its day: demo-day-de-evening (DAY=sunny|cloudy|… for another)
bash start_video.command [day] [seconds]              # the same, double-click friendly (non-technical users; README top)
make live                                             # backend in live mode: real clock, Open-Meteo, aWATTar, photo sensor A0 = the sun
```

### Known status
- Live APIs (Open-Meteo, aWATTar) checked on 2026-11-05; real responses are fixtures in `engine/tests/fixtures/`.
  Open-Meteo uses one fixed UTC offset per response, so always read `utc_offset_seconds`.
- `smarte_house` compiles for `arduino:avr:uno` and runs in Wokwi. `smarte_light` compiles for `arduino:renesas_uno:unor4wifi`
  (core installed 2026-11-10). The user decided not to pursue the Wokwi house (M2); real hardware instead.
- California prices in the config are illustrative.
- The real board's photo sensor reads HIGHER when brighter: covered ≈ 546, room light ≈ 918, phone light ≈ 983
  (`.cache/sensor_calibration.json`, measured 2026-11-17; `smarte hwtest` measures all three in guided steps).
  Scripted days measure against room light; live mode measures against the phone light (`sun_raw`) by conductance.

## Demo rule: calm
A demo day has about 8 headline moments (story severity `story`/`big`); everything else is `info` and only goes to the log.
The Director's default view is simple ("Details" / key I shows the rest). The app's Today headline and list change only when
something real happens. Keep it that way: `backend/tests/test_api.py::test_a_demo_day_is_calm` counts.

## Video page rule
`/video` (1920 × 1080) has little on it, on purpose: left two thirds sky + sun + clouds + the place for the house film + one
caption (one word coloured), right third the clock + the machines in the order they run, with a dot for where the day is,
and the car's battery (dim = this morning's charge, bright = what today added, a line at what it keeps). At most three
clouds plus one on the sun; they close over it only when almost no sun gets through. The video's own day is
`demo/scenarios/demo-day-de-evening.yaml` = the cloudy day (washer waits 12:00 → 14:00) + clouds again from 17:00 + a car
that keeps 20 %. Change that file for the video; the two Director days (`demo-day-de*.yaml`) are pinned by tests and the
calm rule. For the video, change scenario inputs, not the engine (the user asked for that on 2026-11-19).
The user found a fuller version overwhelming (no chart, no chips, no car/grid drawings, no date or savings): add nothing
without asking. It shows only what the engine says: `video.py` reads the decision and the plan, `watch.py` remembers the day
(each machine's planned / moved / ran, the sun so far, a calm "now" over the last 20 minutes). Nothing on the page is scripted,
so a changed scenario changes the video (`backend/tests/test_video.py::test_changing_a_day_changes_the_video`). No kW in captions.

## Scenario rule
Only the world is simulated. Scenario files hold inputs only (routine, load times, start temperatures, weather, prices), never
outcomes, and a schema check rejects outcome fields. Chapter titles describe the world, and every Director caption comes from
a real engine decision. See `docs/SPEC.md` §8.4.
A cloud in a scenario is a surprise, or the weather service sees it all day (`forecast: true`) or only from some time on
(`forecast_from: "11:00"`). The cloudy day uses that to make the forecast change at 11:00; the washer's move from 12:00 to 14:00
comes from the planner, and the runner re-fetches forecast and prices by the house's clock.
A scenario can also hold measured curves (`sun.actual`, `sun.forecasts` with `asked_at`, `temperature.actual`,
`prices.exchange`): that is what `python -m smarte import-day <sheet.xlsx>` writes into `demo/scenarios/`, and the backend
lists every scenario file there that has a `title`. The sheet's "when it really ran" column is never read.

## Design files (Figma)
- App design: https://www.figma.com/design/UGwpwI24XSYrrIs6Hw86gR — page **"SmartE · Simple (v3)"** is the latest:
  11 onboarding screens (address, solar found, install date, price type, "your sunshine is worth more at home" 4¢ vs 39¢,
  tap-the-house appliance picker, smart appliances, routine, morning message) + app screens with a "living house" hero
  (Today morning/now/evening, Week, Savings). Page 1 has older iterations (incl. Germany feed-in variants).
- Architecture board (FigJam): https://www.figma.com/board/MroCCzmQkY21DQoZ3P2XZL — full app architecture, daily plan
  loop, data model, "Demo v1 – System architecture", "Demo v2 – Decision every tick".
- To use them from Claude Code, add Figma's MCP server (`claude mcp add --transport http figma https://mcp.figma.com/mcp`,
  then `/mcp` to sign in).

## Conventions
- Python 3.9+ compatible, only small dependencies (requests, PyYAML, pyserial). No new heavy libraries without a reason.
- Every decision must be explainable in one plain sentence (`reason`, device status texts).
- Keep `make test` green; add a test for every behaviour change.
