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

```
smarte/config.py      YAML config -> dataclasses (routine, rooms, climate, water heater, appliances, ev)
smarte/house.py       who is home, fixed loads, heat-pump & water-tank physics, machine jobs, commuting car
smarte/weather.py     Open-Meteo (irradiance on tilted panels + temperature) + offline curves
smarte/prices.py      aWATTar / ENTSO-E day-ahead (DE), time-of-use schedules (US), EEG / spot feed-in
smarte/planner.py     36 h plan in 15-min slots: machine start times, expensive/cheap hours, EV strategy
smarte/controller.py  decision every tick (priority order below) + per-device status texts
smarte/runner.py      main loop; overrides for sun / outdoor temp / someone home (dashboard)
smarte/dashboard.*    browser dashboard on http://localhost:8000 (stdlib only)
smarte/arduino.py     serial protocol, SerialLink (real port or rfc2217:// URL), SimulatedLink
arduino/smarte_house/smarte_house.ino   Arduino sketch (UNO R4 WiFi; also compiles for classic Uno)
config/germany.yaml, config/california.yaml
tests/test_smarte.py  24 tests incl. full simulated days (energy balance, comfort kept)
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

### Run / test
```
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
python -m pytest -q
python -m smarte run --demo --open                    # 1 day = 3 min, simulated Arduino, dashboard
python -m smarte run --demo --port <port|rfc2217://localhost:4000> --open
python -m smarte calibrate --port <port>              # photo sensor dark/bright -> config
```

### Known status
- Live APIs (Open-Meteo, aWATTar) were never reachable from the environment the code was written in; clients follow
  the documented formats and are tested with sample responses. Check them on the first real run (`python -m smarte plan`).
- The sketch compiles for `arduino:avr:uno` with arduino-cli and runs in Wokwi. Not yet compiled for the UNO R4 WiFi.
- California prices in the config are illustrative.

## NEXT TASK: Wokwi simulation connected to this program
Goal: see a simulated Arduino circuit react to the real Python program (instead of the built-in `SimulatedLink`).
Tinkercad can't do this (no serial bridge); Wokwi for VS Code can forward the simulated serial port via RFC2217.

Plan:
1. Create `wokwi/` (or put files in the project root as Wokwi expects) with:
   - `diagram.json`: `wokwi-arduino-uno` + LEDs with resistors on the sketch's pins (D2,D3,D4 rooms yellow; D10 heat pump red;
     D13 water heater orange; A1 dryer; A2 dishwasher; A3 home blue; D5–D8 EV bar green; D12 grid buy red; D11 grid sell green),
     a photoresistor on A0 (`wokwi-photoresistor-sensor`, AO → A0; it reads LOWER when brighter — the program supports
     inverted calibration), and something for the washer on D9 (Wokwi has no DC motor: use an LED or a servo + adapt the sketch).
     Use clear part labels so the board reads like the house.
   - `wokwi.toml` with `firmware`/`elf` pointing to the compiled sketch and `rfc2217ServerPort = 4000`.
2. Compile the sketch for `arduino:avr:uno` with arduino-cli (`brew install arduino-cli`, `arduino-cli core install arduino:avr`,
   `arduino-cli compile --fqbn arduino:avr:uno --output-dir build arduino/smarte_house`).
3. Start the simulator in VS Code (keep its tab visible), then
   `python -m smarte calibrate --port rfc2217://localhost:4000` (move the light slider) → put values in the config, and
   `python -m smarte run --demo --port rfc2217://localhost:4000 --open`.
4. Add the Wokwi steps to README.md and keep the tests green.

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
- Keep `python -m pytest -q` green; add a test for every behaviour change.
