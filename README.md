# SmartE demo house

The "brain" for the SmartE demo house. A Python program decides — from the **weather forecast** (sun + outdoor temperature), **electricity prices**, the household's **routine** (who is home when) and the **photo sensor** (= the sun) — what the house does with its solar power: run the washer, dryer and dishwasher, heat or cool the house, heat water, **store energy in the EV** or **sell it** — and tells the Arduino UNO R4 WiFi what to switch.

Germany is the primary market (`engine/config/germany.yaml`), California the secondary (`engine/config/california.yaml`).

## Test it in 2 minutes (no hardware needed)

1. Unzip the folder.
2. **Mac:** open **Terminal** and run (adjust the path if you unzipped elsewhere):
   ```
   cd ~/Downloads/smarte-demo && bash start_mac.command
   ```
   **Windows:** double-click `start_windows.bat`.
3. It installs everything into a local `.venv` folder, runs the tests and opens **http://localhost:8000**.
4. Watch the virtual house run through a day in 3 minutes. Use **Test situations** to play with it:
   - **Sun** slider = covering / lighting the photo sensor
   - **Outside temperature** slider = a cold snap or a heatwave (watch the heat pump pre-heat / pre-cool)
   - **Someone home?** Routine / Home / Away = somebody comes home early or leaves
5. Stop with **Ctrl+C** in Terminal.

More scenarios (run inside the folder after the first start, `source .venv/bin/activate` first):

| Scenario | Command |
|---|---|
| Freezing January workday | `python -m smarte run --demo --date 2026-01-14 --open` |
| Sunny June Saturday (prices go negative at noon) | `python -m smarte run --demo --date 2026-06-20 --open` |
| **The scripted demo day** (cloud at 11, outing 13–16, stories) | `python -m smarte run --scenario demo/scenarios/demo-day-de.yaml --open` |
| **The cloudy day** (sun forecast for 12, at 11 the forecast changes to 14: the washer moves) | `python -m smarte run --scenario demo/scenarios/demo-day-de-cloudy.yaml --open` |
| The demo day's story as text, instantly | `make rehearse` (cloudy day: `python -m smarte rehearse demo/scenarios/demo-day-de-cloudy.yaml --allow-missing`) |
| A real past day (its real weather and exchange prices) | `python -m smarte run --demo --replay 2026-06-20 --open` |
| California instead of Germany | add `--config engine/config/california.yaml` |
| Start the demo at a nice time | add `--start 16:00` |
| Whole day instantly, text only | `python -m smarte run --fast --date 2026-11-03 --no-dashboard` |
| What's the plan for today? | `python -m smarte plan` (or `--date 2026-01-14`) |
| Real time (normal use) | `python -m smarte run` |
| **The split screen for the demo video** (sky + sun + clouds, place for the house film, clock, the machines' times, one big caption) | `make video` (its own day: the cloudy day with a grey evening; or `make video DAY=cloudy SECONDS=240`), then record http://localhost:8000/video — see `docs/DECISIONS.md` |
| **Live: real time, real weather and prices, photo sensor = the sun** | `make live` (backend + Director; or pick "Live" in the Director or the app) |
| **A day from your own data** (Excel sheet → demo day) | `python -m smarte day-sheet demo/data/my-day.xlsx`, fill it, then `python -m smarte import-day demo/data/my-day.xlsx`; the day appears in the Director and the app |
| With the Arduino | `python -m smarte run --demo --port /dev/cu.usbmodem1101` (`python -m smarte ports` lists ports) |

Without internet everything still runs on built-in weather/price curves (you'll see a warning).
Requires Python 3.9+ (tested on 3.9 and 3.13).

## What the logic knows about the house

| Group | In the config | Rule |
|---|---|---|
| **Routine** | `routine:` wake / leave / back / sleep (weekdays vs weekend), quiet hours, meals | decides who is home, when lights and cooking happen, when the car is away |
| **Can't be moved** | `house:` fridge (`always_on_kw`), lights (on when someone is home, awake and it's dark), cooking at mealtimes | always served first |
| **Machines** | `appliances:` washer, dryer (`ready: after Washer`), dishwasher (`done_by: "+1 17:00"` = tomorrow) | cheapest start before the deadline. `start: smart` starts itself, `timer` = delay timer set when loaded, `manual` = someone must be home and awake. `noisy` machines never run in quiet hours |
| **Heat pump / AC** | `climate:` comfort / night / away temperature bands, house heat loss and heat capacity | never leaves its band. Starts warming (or cooling) early enough to be comfortable when people wake up / come home. Stores spare sun as warmth/coolness, rests through expensive hours |
| **Water heater** | `water_heater:` tank size, min/normal/max °C, showers (`draws`) | never below the minimum, ready for the next shower, stores spare sun up to 65 °C |
| **Car** | `ev:` battery, departure level, reserve, `trip_kwh` | leaves and returns with the commute (can't take midday sun on workdays!), comes back emptier, must have its departure level, powers the house in expensive hours (if bidirectional) |

### Order of decisions every tick (FigJam: "Demo v1 – Decision every second")
1. Things that can't wait (fridge, lights, cooking)
2. Machines at their planned time (if allowed: quiet hours, someone home)
3. Heat pump: stay in the comfort band → store spare sun as warmth/coolness → rest in expensive hours
4. Water heater: minimum → ready for showers → store spare sun
5. What's left: car (if home and keeping beats selling) → sell (or throttle if the price is negative). Shortfall: car powers the house in expensive hours → otherwise buy

### The planner (every 15 simulated minutes, 36 h ahead)
- **Machines:** cheapest start considering sun, prices, deadlines, who's home and quiet hours. The dryer is planned right after the washer.
- **Expensive / cheap hours:** top 30 % / bottom 30 % of the next 24 h — the heat pump rests in expensive hours, the boiler heats in cheap ones.
- **Value of a stored kWh in the car:** price of the next expensive hour (before the car leaves again) that the energy already in the car can't cover.
- **Grid charging:** only if the sun won't fill the car before its next trip (cheapest hours) or the price is negative.

## APIs

| API | Used for | Key? |
|---|---|---|
| [Open-Meteo](https://open-meteo.com/en/docs) | irradiance on the tilted panels, **outdoor temperature**, clouds | none (non-commercial) |
| [aWATTar](https://api.awattar.de/v1/marketdata) | German day-ahead exchange prices (default) | none |
| [ENTSO-E Transparency](https://transparency.entsoe.eu) | German day-ahead prices (alternative) | free token → `export ENTSOE_TOKEN=...`, set `source: entsoe` |
| config file | California time-of-use + Net Billing export prices (illustrative — use your plan's numbers) | — |

German household price = (exchange price + fees) × (1 + VAT). Feed-in: `eeg_fixed` (7.78 ct for new ≤10 kWp systems Feb–Jul 2026, 7.70 ct from Aug 2026; nothing in negative-price hours) or `spot` (direct marketing — can be negative, then the panels are throttled).

## Arduino (UNO R4 WiFi)

Open `demo/arduino/smarte_house/smarte_house.ino` in the Arduino IDE (board: *Arduino UNO R4 WiFi*), adjust the pin list at the top to your wiring, upload. Channels you don't build: set the pin to `255`.

| Part | Channel / pin | Note |
|---|---|---|
| Room lights: living, kitchen, office | `L 1–3` → D2, D3, D4 | ~220 Ω resistor each |
| Heat pump / AC | `L 4` → D10 | |
| Water heater | `L 5` → D13 | (also the on-board LED) |
| Dryer | `L 6` → A1 | |
| Dishwasher | `L 7` → A2 | |
| Someone is home | `L 8` → A3 | |
| EV battery bar (4 LEDs) | D5–D8 | charging = next LED blinks, powering the house = top LED blinks |
| Grid: buying (red) / selling (green) | D12 / D11 | |
| Washing machine motor | D9 (PWM) | **via a transistor/MOSFET or motor driver + flyback diode**, never directly |
| Photo resistor | A0 | voltage divider with ~10 kΩ |
| Built-in LED matrix | — | shows the EV battery |

Calibrate the sensor once it's mounted: `python -m smarte calibrate --port <port>` (make it dark first, then bright) → copy `dark_raw` / `bright_raw` into the config.
Protocol (115200 baud): `L 4 1`, `M 200`, `EV 2 C`, `G S`, `PING` → Arduino answers `S <0..1023>` 5×/s; 5 s without messages → motor off.

## Wokwi simulation (no hardware needed)

See a simulated Arduino circuit react to the real Python program. `demo/wokwi/diagram.json` is the circuit, `demo/wokwi/wokwi.toml` points to the compiled sketch and forwards its serial port to `localhost:4000`.

**Once:** install [VS Code](https://code.visualstudio.com) with the *Wokwi Simulator* extension, press `F1` → **Wokwi: Request a New License** and follow the browser steps. Then:
```
brew install arduino-cli
arduino-cli core update-index && arduino-cli core install arduino:avr
```

**Every time the sketch changes:**
```
make compile
```

**Run it:**
1. Open the `demo/wokwi` folder in VS Code, press `F1` → **Wokwi: Start Simulator**. Keep the simulator tab visible, otherwise the simulation pauses.
2. Calibrate (optional, `engine/config/wokwi.yaml` already holds calibrated values): run the command, click the sensor in the simulator, drag the light slider to **dark first, then bright**, and copy the printed values into `engine/config/wokwi.yaml`.
   ```
   python -m smarte calibrate --port rfc2217://localhost:4000 --seconds 30
   ```
3. Run the demo:
   ```
   python -m smarte run --demo --hours 720 --config engine/config/wokwi.yaml --port rfc2217://localhost:4000 --open
   ```
   `--hours 720` keeps it running; without it the demo stops after one simulated day.
   Put the browser **next to** VS Code, not on top of it. If the dashboard says `forecast (no sensor reading yet)`, the simulator has gone quiet: make its tab visible, and after changing `diagram.json` restart it (`F1` → **Wokwi: Restart Simulation**).
4. Open the **admin panel** at http://localhost:8000/admin to steer the outside world (below).

The circuit is a reduced house: **washer** (white, D9), **heat pump** (red, D10), **water heater** (orange, D13), **selling to the grid** (green, D11) and the light sensor on A0, which is the sun. The sketch still drives every channel; the rest just isn't wired in the simulator.

Differences from the physical house: the board is a classic Uno (no LED matrix), the washer is an LED (brighter = faster) because Wokwi has no DC motor, and the sensor module reads *lower* when brighter. That is why it has its own `engine/config/wokwi.yaml`, which extends `germany.yaml` and only changes the sensor values.

## Admin panel

http://localhost:8000/admin works with every run that has the dashboard, with or without Wokwi. **Auto** hands a factor back to the program; **Reset all to auto** does that for all of them.

| Control | What it does |
|---|---|
| Sun | replaces the photo sensor |
| Outside temp. | replaces the forecast temperature |
| Buying / selling price | the price now and for the next 3 hours, while later hours keep their real prices so the planner can still tell expensive from cheap. Below 0 the panels are throttled |
| Someone home? | Routine / Home / Away |
| Time (demo only) | pause, change the speed, or jump to morning / noon / evening / night. A jump skips ahead without ageing the house: temperatures and money stay as they were |

## Files

```
engine/smarte/config.py    config file -> objects        engine/smarte/house.py       routine, physics, machines, car
engine/smarte/weather.py   Open-Meteo + offline curves   engine/smarte/prices.py      aWATTar / ENTSO-E / schedules
engine/smarte/planner.py   36 h plan                     engine/smarte/controller.py  decision every tick
engine/smarte/runner.py    main loop                     engine/smarte/dashboard.*    browser dashboard
engine/smarte/arduino.py   serial protocol + simulator   engine/smarte/admin.html     admin panel (/admin)
engine/smarte/scenario.py  scripted days (inputs only)   engine/smarte/baseline.py    the house without SmartE
engine/smarte/story.py     cause ► effect stories        engine/smarte/today.py       Today items for the app
engine/smarte/rehearse.py  `make rehearse`               engine/smarte/validate.py    `make validate` (365 days)
engine/config/             Germany, California, Wokwi    engine/tests/                tests
demo/arduino/              Arduino sketch                demo/wokwi/                  Wokwi circuit + config
docs/SPEC.md               full specification            docs/DECISIONS.md            decisions and deviations
```
Every decision is logged to `smarte_log.sqlite` (table `decisions_v2`, column `reason`).
