# SmartE demo house

The "brain" for the SmartE demo house. A Python program decides, based on the **weather forecast**, **electricity prices** and the **photo sensor** (= the sun), what the house does with its solar power: run the washer (motor), light the rooms (LEDs), **store it in the EV** or **sell it** — and tells the Arduino UNO R4 WiFi what to switch.

Germany is the primary market (`config/germany.yaml`), California the secondary (`config/california.yaml`).

```
Open-Meteo (weather) ─┐
aWATTar / ENTSO-E ────┼─► Planner (every 15 min) ─► Controller (every second) ─► Arduino ─► LEDs, motor, EV bar, grid LEDs
config prices (US) ───┘                                  ▲                              │
                                                         └──── photo sensor "S 734" ◄───┘
```
The diagrams "Demo v1 – System architecture" and "Demo v1 – Decision every second" in the FigJam board show the same thing.

## Test it in 2 minutes (no hardware needed)

1. Unzip the folder.
2. **Mac:** double-click `start_mac.command`. If macOS says it's from an unidentified developer: right-click → *Open* → *Open*. (Or in Terminal: `bash start_mac.command`.)
   **Windows:** double-click `start_windows.bat`.
3. It installs everything into a local `.venv` folder, runs the 15 tests and opens **http://localhost:8000** in your browser.
4. Watch the virtual house run through a day in 3 minutes. **Drag the sun slider** to play cloud/sun (it replaces the photo sensor) and read *"What it does right now"*. Click **Auto** to go back to the forecast.
5. Stop with **Ctrl+C** in the terminal window.

Things to try:
- Sunny summer day (Germany: midday prices go negative → the car soaks up the sun):
  `source .venv/bin/activate && python -m smarte run --demo --date 2026-06-21 --open`
- California instead of Germany: add `--config config/california.yaml`
- With the Arduino plugged in: the Mac script finds `/dev/cu.usbmodem…` by itself (or pass the port: `bash start_mac.command /dev/cu.usbmodem1101`, Windows: `start_windows.bat COM3`). The slider still overrides the photo sensor until you click *Auto*.
- No internet? Everything still runs on built-in weather/price curves (you'll see a warning).

Requires Python 3.9+ (tested on 3.9 and 3.13). Get it from python.org if `python3 --version` shows nothing.

## Setup (laptop)

```bash
python3 -m venv .venv && source .venv/bin/activate      # Python 3.10+
pip install -r requirements.txt
python -m pytest -q                                      # 15 tests, no hardware or internet needed
```

## Run

| What | Command |
|---|---|
| Real time, simulated Arduino (no hardware) | `python -m smarte run --config config/germany.yaml` |
| Real time with the Arduino | `python -m smarte run --config config/germany.yaml --port /dev/cu.usbmodem1101` |
| **Demo: 1 day = 3 minutes** | `python -m smarte run --config config/germany.yaml --port <port> --demo` |
| Demo starting at a nice time | `... --demo --start 09:00` |
| Demo of a sunny June day (built-in curves) | `... --demo --date 2026-06-21` |
| Whole day instantly (test the logic) | `python -m smarte run --fast --date 2026-06-21` |
| Today's plan | `python -m smarte plan --config config/germany.yaml` |
| Find the Arduino port | `python -m smarte ports` |
| Calibrate the photo sensor | `python -m smarte calibrate --port <port>` |
| No internet | add `--offline` |

Every decision is written to `smarte_log.sqlite` (table `decisions`, column `reason`) so you can chart the day afterwards.

## How it decides

**Planner (every 15 simulated minutes, looks 36 h ahead):**
- **Washer:** picks the start time where it costs least (sun used for the washer = the sell price you give up; grid = buy price).
- **Value of a stored kWh:** the price of the next expensive hour that the energy *already* in the car can't cover (× efficiency − battery wear). If the car already has enough for tonight, storing more is worth nothing → sell.
- **When the car powers the house:** only in the most expensive hours that the stored energy can cover.
- **Grid charging:** only if the sun won't fill the car before departure (cheapest hours), or when the price is negative.
- **Weather effect:** a cloudy tomorrow means bigger deficits ahead → higher car target → less selling today.

**Controller (every second):** reads the photo sensor → solar kW, computes surplus = solar − rooms − washer, then follows the flowchart: washer → car (if keeping beats selling) → sell (or throttle the panels if the exchange price is negative) / in a deficit: car powers the house (if the price is high enough and the car is above its departure level) → otherwise buy.

## APIs

| API | Used for | Key? |
|---|---|---|
| [Open-Meteo](https://open-meteo.com/en/docs) | irradiance on the tilted panels, temperature, clouds | none (non-commercial) |
| [aWATTar](https://api.awattar.de/v1/marketdata) | German day-ahead exchange prices (default) | none |
| [ENTSO-E Transparency](https://transparency.entsoe.eu) | German day-ahead prices (alternative) | free token → `export ENTSOE_TOKEN=...`, set `source: entsoe` |
| config file | California time-of-use + Net Billing export prices | — |

If an API is unreachable the program uses the last cached forecast or built-in curves, so the demo never stops.

**German prices in the config:** household price = (exchange price + fees) × (1 + VAT). Feed-in: `eeg_fixed` (7.78 ct for new ≤10 kWp systems Feb–Jul 2026, 7.70 ct from Aug 2026; nothing during negative-price hours for new systems) or `spot` (direct marketing — can be negative, then the panels are throttled).
**California prices** are illustrative PG&E-style numbers — replace them with your plan's real ones.

## Arduino (UNO R4 WiFi)

Open `arduino/smarte_house/smarte_house.ino` in the Arduino IDE (board: *Arduino UNO R4 WiFi*), adjust the pin list at the top to your wiring, upload.

| Part | Default pin | Note |
|---|---|---|
| Room LEDs 1–3 | D2, D3, D4 | each with ~220 Ω resistor; add rooms in the config + pin list |
| EV battery bar (4 LEDs) | D5–D8 | bottom → top; charging = next LED blinks |
| Grid: buying (red) / selling (green) | D12 / D11 | |
| Motor (washer) | D9 (PWM) | **via a transistor/MOSFET or motor driver + flyback diode**, never directly |
| Photo resistor | A0 | voltage divider with ~10 kΩ to GND |
| Built-in 12×8 LED matrix | — | shows the EV battery (set `USE_MATRIX = false` to disable) |

Serial protocol (115200 baud): `L 1 1`, `M 200`, `EV 2 C`, `G S`, `PING` → Arduino answers `S <0..1023>` 5×/s. If the laptop goes quiet for 5 s, the Arduino stops the motor.

The R4's WiFi isn't used yet: USB is the most reliable on demo day. Switching to WiFi/MQTT later only means adding a new link class next to `SerialLink` — the logic doesn't change.
