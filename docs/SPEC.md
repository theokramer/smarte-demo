# SmartE — Complete Build Specification

> Hand this document to the coding agent together with the repository. It is the single source of truth.
> Read `CLAUDE.md` (project context) first, then this file top to bottom before writing code.
> When something here conflicts with your own idea, follow this document and note the disagreement in `docs/DECISIONS.md`.

---

## 0. TL;DR — what we are building

1. **The SmartE iOS app** — onboarding + daily use, pixel-faithful to our Figma designs.
2. **The SmartE backend** — stores homes, routines, appliances, tariffs; plans each day; sends notifications; streams live state.
3. **The demo house in Wokwi** — a simulated Arduino Uno circuit (LEDs = rooms/devices, photo sensor = the sun) driven by
   the same decision engine over a serial bridge. Later the real wooden house uses the identical protocol.
4. **Presenter mode ("the Director")** — one screen that runs a scripted day (default 1 day = 6 minutes) and makes
   **cause → effect** obvious: *"The sun is shining (4.2 kW) → the car is charging"*, with the matching Wokwi LEDs and the
   phone app changing at the same moment.

The decision logic already exists and is tested (`smarte/` package). **Reuse it — do not rewrite it.**

---

## 1. Product in one page

**Problem.** Homeowners with rooftop solar sell surplus power for very little (Germany ≈ 7.8 ct/kWh EEG feed-in, 0 ct in
negative-price hours; California ≈ 4 ¢ Net Billing) and later buy power for 30–52 ct. Using your own sunshine is worth
4–10× more than selling it — but nobody knows *when* to run what.

**Solution.** SmartE plans the household's day: when machines run, when the heat pump stores warmth, when the water
heater stores sunshine, when the car charges or powers the house — and tells the user in plain language.

**Markets.** Germany first (EUR, German + English UI), California second (USD, English).

**Design principle — "insanely easy".** No kW/kWh, tariff names or jargon in the user-facing app. Only money, sunshine and
times of day. One question per onboarding screen, mostly taps. Every automatic decision is explained in one plain sentence.

**Users.** Homeowner with solar, no energy knowledge. Optional: home battery, EV (possibly bidirectional), heat pump/AC,
electric water heater, washer, dryer, dishwasher (smart / delay timer / manual).

---

## 2. Repository layout (target)

Restructure the current repo into a monorepo. Keep git history (`git mv`).

```
smarte/                         # repo root
├── CLAUDE.md                   # project context (keep updated)
├── docs/SPEC.md                # this file
├── docs/DECISIONS.md           # running log of decisions/deviations
├── engine/                     # = today's `smarte/` Python package (planner, controller, house physics, prices, weather)
│   ├── smarte/ …               # moved as-is, then extended (§5)
│   ├── config/germany.yaml, california.yaml, wokwi.yaml
│   └── tests/
├── backend/                    # FastAPI service + worker, imports engine
│   ├── app/ (api/, models/, services/, notifications/, live/)
│   ├── migrations/ (Alembic)
│   └── tests/
├── demo/
│   ├── wokwi/ (diagram.json, wokwi.toml, build/)       # simulated house
│   ├── arduino/smarte_house/smarte_house.ino           # one sketch for Wokwi (Uno) and the real R4 WiFi
│   ├── scenarios/demo-day-de.yaml, demo-day-ca.yaml    # scripted days (§8.4)
│   └── director/ (static web app served by the backend) # presenter mode (§8)
└── ios/
    ├── SmartE.xcodeproj
    ├── SmartE/ (App, DesignSystem/, Onboarding/, Today/, Week/, Savings/, Settings/, Networking/, Live/)
    ├── SmartEWidget/            # WidgetKit + Live Activity
    └── SmartETests/, SmartEUITests/
```

One command must start everything for the demo: `make demo` (§10).

---

## 3. Architecture

```
          ┌──────────── iOS app (SwiftUI) ────────────┐      ┌──── Director (web, presenter) ────┐
          │ onboarding · Today · Week · Savings       │      │ story captions · cause→effect     │
          │ widget · Live Activity · push             │      │ timeline · controls · house view  │
          └───────────────┬───────────────────────────┘      └───────────────┬───────────────────┘
                REST + WebSocket /v1/…                               WebSocket /v1/demo/stream
                          │                                                  │
                ┌─────────▼──────────────────────────────────────────────────▼─────────┐
                │ backend (FastAPI)                                                     │
                │  api · auth · onboarding services · plan store · notifications        │
                │  live hub (pub/sub of engine ticks)                                   │
                │  engine runner per home (real time)  |  demo runner (scenario clock)  │
                └───────┬───────────────────────┬───────────────────────┬───────────────┘
                        │ SQLAlchemy            │ HTTP                  │ serial (pyserial)
                 SQLite (dev/demo)        Open-Meteo, aWATTar/ENTSO-E,  rfc2217://localhost:4000 → Wokwi Uno
                 Postgres (prod)          Google Solar API, OpenEI,     /dev/cu.usbmodem… → real UNO R4 WiFi
                                          Claude API (bill scan), APNs
```

- **Engine** stays a pure Python library: `Planner.plan(now, state)` and `Controller.tick(...)` → `Decision`.
- **Backend** owns persistence, users, scheduling and fan-out. It runs one engine loop per active home
  (real time) and one **demo runner** (scenario clock) for presenter mode.
- **Live state** is published as `LiveFrame` messages (§6.4) to the app, the Director and the Arduino link.
- **Demo mode needs no internet**: scenario files contain weather and prices; APIs are optional.

**Tech choices (fixed):**
| Part | Choice |
|---|---|
| iOS | Swift 5.10+, SwiftUI, iOS 17+, Observation (`@Observable`), Swift Charts, WidgetKit, ActivityKit, URLSession WebSocket |
| Fonts | **Inter** (bundled, OFL) — the Figma designs use Inter |
| Backend | Python 3.11, FastAPI, Uvicorn, SQLAlchemy 2 + Alembic, Pydantic v2, APScheduler, httpx |
| DB | SQLite for dev/demo, Postgres for prod (same models) |
| Push | APNs (token auth) in prod; **`xcrun simctl push`** for the iOS Simulator in demo |
| Director | Static HTML/CSS/JS (no build step) served at `/director`, or Vite + vanilla TS if needed |
| Demo house | Wokwi for VS Code (Arduino Uno), RFC2217 serial forwarding on port 4000 |

---

## 4. UI — build it exactly like Figma

### 4.1 Source of truth
- Figma file: **https://www.figma.com/design/UGwpwI24XSYrrIs6Hw86gR** — page **"SmartE · Simple (v3)"** (page id `76:2`).
- Use the **Figma MCP** (`claude mcp add --transport http figma https://mcp.figma.com/mcp`, then `/mcp`).
  For every screen: `get_design_context` + `get_screenshot` on the node id below, then implement in SwiftUI
  (Figma's `figma-swiftui` / `figma-design-to-code` skills apply). Treat generated code as reference; build clean
  SwiftUI using the design system in §4.3. **Compare your Simulator screenshot to the Figma screenshot for every screen.**
- Export image assets with `download_assets` (house cutaway illustration, roof photo, map).

### 4.2 Screen inventory (node ids on page `76:2` unless noted)

**Onboarding** (progress bar = 9 segments, back button, one question per screen, auto-advance on single-choice):

| # | Node | Screen | Notes |
|---|---|---|---|
| 1 | `77:15` | Welcome | house illustration, "Use your own sunshine. Pay less.", Get started, "Takes about 1 minute" |
| 2 | `77:39` | Where's your home? | address field (MapKit autocomplete), map, chip "Found your electricity company: PG&E/E.ON…" |
| 3 | `77:85` | We found your solar panels | roof image + "About 15 panels" chip, Yes / Not quite, link "Add more details" |
| 3b | `85:400` | Tell us more about your solar | panels stepper, system size, roof direction chips, "Connect your solar app" row, Save |
| 4 | `77:136` | When did you get your solar? | Before 2023 / 2023 or later / Not sure + "What this means for you" card + "I know my exact plan" |
| 5 | `77:190` | Is electricity more expensive at some hours? | 3 choices + "Your plan" card + "Scan your bill" row |
| 6 | `78:336` | Here's the trick | 4¢ coin vs 39¢ coin, takeaway, "How we got these numbers" expander |
| 7 | `78:385` | What do you have at home? | tappable house (chips per appliance), "7 selected" |
| 7b | `78:423` | Tapped the car (sheet) | Can your car power your home? Yes/No/Not sure; Which car? |
| — | page 1 `73:330` | Tapped the battery (sheet) | Which battery? Tesla Powerwall / Enphase / FranklinWH / Other |
| 8 | `78:509` | Which ones can you start from your phone? | appliance tiles, toggle smart, tip, None of them |
| 9 | `78:548` | Are you home during the day? | Mostly home / Mostly away / It changes + exact times card (leave, back, quiet hours) |
| 10 | `78:602` | One short message every morning | notification preview, time row, Turn on (requests push permission) |
| 11 | `78:661` | You're all set! | sun, tomorrow's best time, "Show me my day" |

Germany variants (page 1): feed-in screen EEG `68:84`, exchange-price variant `68:171`, electricity plan DE `68:2`.
Use them for the German flow: screen 4 asks about the feed-in (EEG fixed / direct marketing / none / not sure), screen 6
shows **"8 ct if you sell · 35 ct if you use it"**. All amounts come from the backend (`/v1/homes/{id}/value-of-sunshine`).

**Main app** (tab bar Today · Week · Savings; "living house" hero = house illustration with sky tint by time of day,
sun/moon position, floating status chips; content panel slides over the hero):

| Node | Screen | State |
|---|---|---|
| `86:408` | Today · Morning | "Sunny day ahead", day timeline (Now dot, Sunny & cheap, Pricey), "Before you leave" checklist, **Sounds good · save €3.80** |
| `86:494` | Today · Now | "Great time to run things", running items, Remind me button, saved so far |
| `86:594` | Today · Evening | "Pricey hours until 9 pm", car powering home, saved today, tomorrow |
| `88:324` | Week | "Saturday is laundry day", 7-day sun bars, Remind me Saturday morning |
| `88:467` | Savings | € saved this month, "Sunshine used at home 7 of 10", biggest win |
| `81:690` | Morning notification | push content |
| `81:707` | Home-screen widget | small widget |

Shared components (page `76:2`, frame "Components"): Status bar, Button/Primary, Button/Secondary, Choice/Default,
Choice/Selected, Tab bar/Today|Week|Savings. Build each once as a SwiftUI view and reuse.

**Additional states to design in code (not in Figma, follow the same style):**
Today · Cloudy ("Hold your laundry for Saturday"), Today · Running (Live Activity style card), empty/loading/error,
Settings (list inside the profile button: Home & solar, Electricity plan, Appliances, Routine, Notifications, Language).

### 4.3 Design system (tokens from Figma)

| Token | Hex | Use |
|---|---|---|
| `bg` | `#F5F5EF` | app background |
| `card` | `#FFFFFF` | cards |
| `ink` | `#20251F` | primary text |
| `muted` | `#747970` | secondary text |
| `line` | `#E2E5DB` | borders, tracks |
| `green` | `#527346` | primary, positive, "selling" |
| `greenLight` | `#DDE9D2` | selected backgrounds |
| `sun` | `#E6BA4B` | sun, "Sunny & cheap" |
| `sunLight` | `#F9F0CD` | sunny cards |
| `terra` | `#A56C59` | expensive, buying |
| `terraLight` | `#EEDDD5` / `#E0B09F` (timeline segment) | pricey |
| `cold` | `#6E9BC9` | cooling, water |

Typography: Inter — headline 28–34 Medium (line height 115%), body 15–17 Regular, captions 12–13, numbers tabular.
Radii: phone 36, hero panel top 32, cards 20–28, buttons 18, chips 100. Spacing: 22 pt screen padding, 12–20 pt gaps.

### 4.4 Copy & language
- All strings in `Localizable.xcstrings`, **German and English**. German is the default for DE homes.
- Money via `FormatStyle.Currency` with the home's currency. Times in the home's timezone.
- Never show kW/kWh in the app UI. (Allowed in Director and Settings › Advanced.)

---

## 5. Engine (Python) — reuse + extend

Existing modules (see `CLAUDE.md`): config, house (routine, physics, jobs, car), weather, prices, planner, controller,
runner, arduino link, dashboard. **Keep all existing tests green.** Extensions:

1. **Scenario clock & scripted inputs** (`engine/smarte/scenario.py`): load `demo/scenarios/*.yaml` (§8.4); provides
   solar curve, outdoor temperature, prices, routine overrides and scheduled events for a fixed date. Implements the same
   interfaces as `SolarForecast` and `PriceBook` so planner/controller don't change.
2. **Sun source modes:** `script` (scenario curve), `sensor` (photo sensor), `blend` (script × sensor brightness —
   the Wokwi light slider acts as a cloud dimmer). Default for the demo: `blend`.
3. **Baseline ("without SmartE")** (`engine/smarte/baseline.py`): run the same day with naive behaviour — machines
   start when loaded (washer 07:30, dishwasher 19:30, dryer right after washer), heat pump simple thermostat at comfort
   temperature, water heater thermostat 52 °C, car charges at full power on arrival, surplus always exported.
   Expose `savings_today = baseline_cost − smarte_cost` live (both integrated tick by tick), as a **fair count**: energy
   carried into tomorrow (fuller car, hot water) is valued at the price it replaces, and a postponed job counts as a cost
   tomorrow, not a saving today. If the car stays home all day, the baseline car charges at full power from the start of the
   day up to the level SmartE reaches.
4. **Story events** (`engine/smarte/story.py`): compare consecutive `Decision`s and emit `StoryEvent`s (§8.3) with
   `cause`, `effect`, `caption`, `detail`, `highlight` (which house parts / LEDs / app screen), `severity`.
   Debounce: an effect must persist ≥ 10 simulated minutes (or be a discrete event) before it becomes a story.
5. **Plan explanations for the app:** from a `Plan`, produce user-facing items (`TodayItem`): title, subtitle, icon,
   time, savings estimate, kind (`manual_task`, `auto`, `info`), deep link. Wording rules: §4.4.
6. **Money estimates:** per job "saves about X vs. running it at its usual time" (baseline comparison per job).
7. **Battery support** (home battery, optional): same logic as bidirectional EV but always home; LED channel spare.
8. **Year validation** (`make validate`): 365 continuous days for DE and CA (synthetic weather and prices, a decision every
   5 min). Checked every day: comfort whenever someone is home and awake, hot water never below minimum, car never leaves
   below its departure level, machines finish by their deadline, no noisy machine in quiet hours, no manual start with nobody
   home, no export when it costs money, exact energy balance. Prints a report (violations with dates, yearly savings). Any
   violation is fixed in the engine. A short version (4 representative weeks) is part of `make test`.
9. **Replay a real past day** (`run --replay 2026-06-20`): Open-Meteo historical weather + aWATTar historical prices for a
   given date, with the same offline fallback.

---

## 6. Backend

### 6.1 Data model (SQLAlchemy; extend the FigJam ERD)
```
User(id, apple_sub, email?, locale, created_at)
Home(id, user_id, name, address, lat, lon, country, timezone, currency, created_at)
SolarSystem(home_id, panels, kw, roof_direction, tilt, installed_on, source[estimate|user|inverter_api])
Tariff(home_id, import_mode[fixed|dynamic|schedule], import_params JSON,
       export_mode[eeg_fixed|spot|schedule|none], export_params JSON, utility_name, source[default|user|bill_scan])
Routine(home_id, weekday JSON{wake,leave,back,sleep}, weekend JSON, quiet_hours, meals JSON, morning_message_at)
Appliance(id, home_id, kind[washer|dryer|dishwasher|heat_pump|water_heater|ev|battery], smart, start_mode[smart|timer|manual],
          kw, minutes, ready, done_by, after_id?, noisy, params JSON, connected_integration?)
ClimateSettings(home_id, comfort_heat_to, comfort_cool_to, tolerance, sleep_min/max, away_min/max, building JSON)
WaterHeaterSettings(home_id, …)        EVSettings(home_id, capacity_kwh, bidirectional, model, trip_kwh, needed_soc, reserve_soc)
ForecastSlot(home_id, ts, solar_kw, t_out, buy, sell)          # 15 min, next 36 h
Plan(id, home_id, day, made_at, status[proposed|approved], est_savings, notes JSON)
PlanItem(id, plan_id, appliance_id?, kind, title, subtitle, start_at, end_at, mode, state[todo|done|auto|skipped], savings)
Decision(home_id, ts, …all Decision fields…, reason)            # time series (Timescale in prod)
DailySavings(home_id, day, smarte_cost, baseline_cost, sunshine_used_share)
PushToken(user_id, token, environment, platform)  Notification(id, user_id, kind, title, body, deep_link, sent_at, opened_at)
```
Store the engine's YAML-equivalent config per home; `HomeConfig.from_db(home)` builds the engine `Config`.

### 6.2 External services
| Service | Use | Notes |
|---|---|---|
| Open-Meteo | hourly GTI on tilted panels, temperature, clouds | no key; cache 30 min |
| aWATTar (DE) / ENTSO-E (DE, token) | day-ahead prices | refresh after 14:00 for tomorrow |
| OpenEI URDB (US) | utility + rate plan by location | free key |
| Google Solar API | roof segments → panel count, kWp, azimuth | check coverage; fallback: user input |
| Geocoding | MapKit on device sends lat/lon; backend fallback Nominatim | |
| Claude API | bill scan → structured tariff JSON (vision) | user confirms result |
| APNs | push | token-based; Simulator via `simctl push` in demo |
| Device integrations (later) | Home Connect, Tesla Fleet, Enphase, SolarEdge | adapters behind `DeviceAdapter` |

All external calls go through `services/` with timeouts, caching and offline fallbacks (engine already has fallbacks).

### 6.3 REST API (`/v1`, JSON, bearer token)
Auth: `POST /auth/apple` (identity token → JWT), `POST /auth/demo` (demo token, demo mode only).

Onboarding (each returns the next screen's data so the app stays thin):
- `POST /homes` {address, lat, lon} → home + detected utility
- `GET /homes/{id}/solar-estimate` → {panels, kw, direction, image_url?}; `PUT /homes/{id}/solar`
- `PUT /homes/{id}/solar/install-date` {before_2023|2023_or_later|unknown} → derived export type + "what this means" text
- `PUT /homes/{id}/tariff/price-type` {tou|flat|unknown|dynamic}; `POST /homes/{id}/tariff/bill-scan` (multipart image)
- `GET /homes/{id}/value-of-sunshine` → {sell_price, use_price, ratio, explanation}
- `PUT /homes/{id}/appliances` (from the house picker + sheets) ; `PATCH /appliances/{id}` (smart/timer/manual etc.)
- `PUT /homes/{id}/routine` ; `PUT /homes/{id}/notifications` ; `POST /push-tokens`
- `GET /homes/{id}/first-plan` → "You're all set" data

Daily use:
- `GET /homes/{id}/today` → hero state (sky phase, sun position 0–1, headline, sublines), day timeline segments,
  `TodayItem[]`, auto items, savings so far / expected
- `POST /plan-items/{id}/done | /remind` ; `POST /plans/{id}/approve`
- `GET /homes/{id}/week` → 7 days {sun_score 0–5, best window, big_laundry_day}
- `GET /homes/{id}/savings?period=month` → totals, per week, sunshine_used_share (x of 10), biggest win
- `GET/PUT /homes/{id}/settings/*`

Live: `WS /homes/{id}/live` → `LiveFrame` every simulated minute (throttled to ≤ 2/s) + `StoryEvent`s.

Demo (demo mode only): `POST /demo/control` {play|pause|speed|jump_to|inject{cloud|sun|someone_home|someone_leaves|heatwave|cold_snap|price_spike}|reset|scenario}, `GET /demo/state`, `WS /demo/stream`.

### 6.4 LiveFrame (shared by app, Director, logs)
```json
{ "t": "2026-06-20T11:30", "phase": "day", "sun_kw": 4.2, "sun_source": "blend", "t_out": 22.0, "t_in": 21.4,
  "tank_c": 63, "people": {"home": true, "awake": true}, "car": {"home": true, "soc": 0.61, "mode": "charging", "kw": 2.1},
  "flows": {"to_house": 1.9, "to_car": 2.1, "to_water": 0.0, "to_grid": 0.2, "from_grid": 0.0, "from_car": 0.0},
  "devices": {"Washer": "running, done 13:00", "Heat pump": "off — 21.4 °C is fine"},
  "prices": {"buy": 0.142, "sell": 0.0}, "money": {"today": 0.34, "baseline_today": -1.85, "saved_today": 2.19},
  "leds": {"1": false, "4": true}, "motor": 200, "ev_level": 3, "grid": "O", "reason": "spare 2.1 kW → car …" }
```

### 6.5 Notifications (catalog)
| Kind | When | Example (EN) | Deep link |
|---|---|---|---|
| `morning_plan` | user's time (default 07:30) | "Sunny today. Put the laundry in and set the timer to 4 hours. Saves about €0.85." | Today |
| `start_now` | manual job planned now & someone home | "Good time to start the dryer — the sun covers it." | Today item |
| `plan_changed` | a new forecast moves a machine by 30 min or more | "New forecast: the washer starts at 14:00 instead of 12:00." | Today item |
| `big_laundry_day` | evening before the sunniest day | "Saturday is the sunniest day. Save your laundry for it." | Week |
| `pricey_soon` (opt-in) | 30 min before expensive hours | "Pricey hours start at 4 pm. Your car will power the house." | Today |
| `weekly_savings` | Sunday 18:00 | "You saved €18.40 this week with your sunshine." | Savings |
Rules: max 3 per day besides `morning_plan`; respect quiet hours; German + English.
Demo: the backend calls `xcrun simctl push booted <bundle-id> payload.json` so pushes appear on the Simulator at story moments.

### 6.6 Background jobs
Forecast refresh 30 min · prices daily/14:00 · re-plan every 15 min and on any change · morning plan at user time ·
nightly DailySavings · token cleanup. Use APScheduler in the backend process (one worker is enough for now).

---

## 7. Demo house in Wokwi

Same protocol as the real house (see `CLAUDE.md`): `L <1-8> <0|1>`, `M <0-255>`, `EV <0-4> <C|D|I>`, `G <B|S|O>`, `PING`;
the board sends `S <0-1023>` 5×/s. One sketch for both boards (`#if defined(ARDUINO_UNOR4_WIFI)` for the LED matrix).

`demo/wokwi/diagram.json` — Arduino Uno + labelled parts laid out **like the house** (top: sun sensor; middle: rooms;
bottom: machines; right: garage with EV bar; far right: grid):
| Channel | Pin | Part (color) | Label |
|---|---|---|---|
| L1–L3 | D2, D3, D4 | LED yellow ×3 | Living room / Kitchen / Office |
| L4 | D10 | LED red | Heat pump |
| L5 | D13 | LED orange | Water heater |
| L6 | A1 | LED white | Dryer |
| L7 | A2 | LED white | Dishwasher |
| L8 | A3 | LED blue | Someone home |
| EV bar | D5–D8 | LED green ×4 | Car battery |
| Grid | D12 / D11 | LED red / green | Buying / Selling |
| Washer | D9 | LED (PWM brightness) or servo | Washer (Wokwi has no DC motor) |
| Sun | A0 | `wokwi-photoresistor-sensor` (AO) | The sun — reads lower when brighter (engine supports inverted calibration) |
All LEDs with 220 Ω resistors. `wokwi.toml`: firmware/elf from `arduino-cli compile --fqbn arduino:avr:uno`,
`rfc2217ServerPort = 4000`. The backend connects with `--port rfc2217://localhost:4000`.
**Acceptance:** moving the Wokwi light slider changes `sun_kw` within 1 s and, if it changes a decision, the matching LEDs.

---

## 8. Presenter mode — "the Director"  ⭐ most important for the demo

### 8.1 Goal
Anyone in the audience must understand **what happens and why** without technical explanation. The presenter should be
able to say *"Now the sun is shining, as you can see here — and that's why the car is charging, as you can see here"* and
point at two things that are obviously connected on screen.

### 8.2 Screen layout (1920×1080, also works on a laptop 1440×900)
```
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│  SAT 11:30  ━━━━━━━━━━━━●━━━━━━━━━━━━━━━━━  ☀ Sunny  ⏯ ×1 ×2 ×4  Chapters ▸   Saved today €2.19 │
├──────────────────────┬────────────────────────────────────────────┬──────────────────────────┤
│  CAUSES (left)       │                 THE HOUSE                  │  EFFECTS (right)         │
│  ☀ Sun     4.2 kW ●  │   animated house (same style as the app):  │  🚗 Car      charging  ● │
│  € Price  14 ct     │   sun, rooms, machines, heat pump, tank,    │  🧺 Washer   running    │
│  🏠 Who's home  yes  │   garage with car, grid pole; energy flows  │  🔥 Heat pump  off      │
│  🌡 Outside 22 °C   │   drawn as moving dots from source to sink  │  💧 Water     full 65°  │
│  ⏰ Time      day   │                                            │  ⚡ Grid      –          │
├──────────────────────┴────────────────────────────────────────────┴──────────────────────────┤
│  ┃ THE SUN IS SHINING  ──────────►  SO THE CAR IS CHARGING                                   │
│  ┃ 4.2 kW from the roof · house needs 1.9 kW · keeping 1 kWh in the car saves 31 ct tonight,  │
│  ┃ selling it now pays 0 ct (negative exchange price)                                         │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│  energy today (stacked area: sun → house / car / water / grid) · story event log              │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```
Rules that make it "trivially visible":
- **Cause → effect pairing:** when a story fires, the cause chip on the left and the effect chip on the right glow in the
  **same color**, a line animates from cause to effect, and the house element pulses. Colors: sun = `#E6BA4B`,
  price/buying = `#A56C59`, selling/positive = `#527346`, car = `#6E9BC9`, heat = `#D9775B`.
- **Big caption** (≥ 44 px): `CAUSE ──► SO EFFECT` in plain words; one detail line with the numbers.
- **Energy flows** as animated dots along paths (sun→house, sun→car, sun→water, sun→grid, grid→house, car→house);
  dot speed/thickness ∝ kW. This is the second way to "see" the cause.
- **Hold**: a new story stays ≥ 4 s real time; the clock auto-slows (×0.5) during a story so the presenter can talk.
- **Same moment, three places:** Director caption, Wokwi LEDs and the phone app change within 1 s of each other.
  The Director shows a small "Wokwi ✓ connected / Phone ✓ connected" status.
- **Presenter keys:** Space play/pause · ←/→ previous/next chapter · 1–4 speed · C cloud · S sun back · H someone comes
  home · A everyone leaves · T toggle heatwave/cold snap · R reset · B show "without SmartE" comparison overlay.

### 8.3 Story events (engine `story.py` → `StoryEvent`)
| Trigger (state change) | Caption (cause ► effect) | Highlights | Phone |
|---|---|---|---|
| sun up, spare ≥ 0.5 kW and water heater starts storing | THE SUN IS UP ► WATER IS HEATED FOR FREE | sun, tank, L5 | Today·Now |
| spare → car charging | THE SUN IS SHINING ► SO THE CAR IS CHARGING | sun, car, EV bar | Today·Now |
| sun drops > 40 % (cloud) | A CLOUD ► CHARGING PAUSES / WASHER WAITS | sun, car, washer | — |
| washer starts on sun | ENOUGH SUN ► THE WASHER STARTS | sun, washer (D9) | push `start_now` (dryer later) |
| export price ≤ 0 | SELLING PAYS NOTHING ► EVERYTHING GOES INTO THE CAR | price, car, grid | — |
| price ≥ expensive threshold & car discharging | EXPENSIVE HOURS ► THE CAR POWERS THE HOUSE | price, car, grid (off) | Today·Evening |
| heat pump preheat before peak / before coming home | PRICEY HOURS COMING ► WE WARM THE HOUSE NOW | price/time, heat pump L4 | — |
| heat pump resting in peak | EXPENSIVE HOUR ► HEAT PUMP RESTS (21 °C IS FINE) | price, heat pump | — |
| someone comes home | YOU'RE HOME ► LIGHTS ON, DRYER CAN START | who's home, rooms, L8, L6 | push `start_now` |
| buying from grid (unavoidable) | NO SUN, CAR AT TRIP LEVEL ► WE BUY THE CHEAPEST WE CAN | time/price, grid | — |
| morning plan time | 07:30 ► YOUR PLAN FOR TODAY | phone | push `morning_plan` |
| a new forecast moves a machine's planned start | NEW FORECAST: SUN ONLY FROM 14:00 ► THE WASHER WAITS UNTIL 14:00 | sun, washer | push `plan_changed` |
| end of day | TODAY YOU SAVED €X | money | Savings |

Each event: `{id, t, cause{kind,label,value}, effect{kind,label,value}, caption, detail, highlight[], severity, phone_screen?}`.

### 8.4 Scripted demo day (`demo/scenarios/demo-day-de.yaml`)
Deterministic so every rehearsal looks the same; live overrides (Wokwi slider, keys) still work.

**Rule: only the world is simulated.** Scenario files contain **inputs only**: routine (including outings), load times, start
temperatures, weather, prices. They never contain outcomes; a schema check rejects outcome fields. Chapter titles describe what
happens in the world ("11:00 a cloud passes"), not what the engine does. Every Director caption comes from a real engine
decision. The story is whatever really happens. The file below shows the shape; the real values are in the scenario file and
changes are logged in `docs/DECISIONS.md`.
```yaml
date: 2026-06-20          # a Saturday: family home, car home all day
market: DE
seconds_per_day: 360      # 1 day = 6 min (presenter can change speed)
start: "05:30"
sun: {curve: clear_sky, peak_kw: 6.0, clouds: [{at: "11:00", minutes: 30, factor: 0.25}]}
temperature: {min: 13, max: 26}
prices: {import: dynamic_typical_summer, negative_hours: ["12:00-15:00"], export: eeg_fixed}
routine: {weekend: {wake: "07:00", sleep: "23:00"}}
start_state: {ev_soc: 0.45, tank_c: 48, t_in: 20.5}
chapters:   # shown in the timeline; ←/→ jump here
  - {at: "05:30", title: "Night — the family is asleep"}
  - {at: "07:00", title: "The family wakes up"}
  - {at: "09:00", title: "The sun climbs"}
  - {at: "11:00", title: "A cloud passes"}
  - {at: "11:30", title: "The sun is back"}
  - {at: "12:00", title: "The exchange price goes negative"}
  - {at: "13:00", title: "The family goes out"}
  - {at: "16:00", title: "The family comes home"}
  - {at: "18:30", title: "Dinner, and power gets expensive"}
  - {at: "22:00", title: "The day ends"}
```
A cloud is a surprise unless the weather service sees it: `forecast: true` = all day, `forecast_from: "11:00"` = only from
then on (the forecast changes during the day and the plan has to follow; `demo-day-de-cloudy.yaml`).

A day can also come from measured data: `sun.actual` (the power the panels made), `sun.forecasts` (what the weather service
promised, each with `asked_at`), `temperature.actual`, `prices.exchange`. `python -m smarte import-day <sheet.xlsx>` writes such
a file from a filled day sheet (`demo/data/SmartE-day-data-template.xlsx`). Still inputs only: when a machine ran is not read.

Also `demo-day-ca.yaml` (Berkeley, USD, PG&E 4–9 pm peak, Net Billing export) and a winter variant
(`demo-day-de-winter.yaml`, heat pump story).

### 8.5 Run of show (what the presenter says) — put this text into the Director as speaker notes per chapter
1. "This is a normal Saturday in Potsdam. Here's the house, here's the Arduino house, here's the app."
2. "The sun comes up — look left: sun 3 kW. Look right: water heater on. Free hot water."
3. "Now the water is full. The sun keeps shining — and the car starts charging. Selling would pay 8 cents, keeping it
   saves 31 cents tonight."
4. *(cover the sensor / press C)* "A cloud. Charging pauses, the washer waits — it's not urgent."
5. "Sun's back — washer starts. The phone tells you: done at 1 pm."
6. "Midday the market price goes negative — selling pays nothing. Everything goes into the car."
7. "Evening: power costs 39 cents. The car powers the house — the grid LED is off."
8. "End of day: without SmartE this day cost €X. With SmartE it cost €Y. That's €Z saved — on one sunny day." (numbers come live from the engine; never hard-code them)

---

## 9. iOS app details

- **Architecture:** SwiftUI + `@Observable` stores per feature, `APIClient` (async/await), `LiveClient` (WebSocket,
  reconnect with backoff), `DemoMode` flag (base URL `http://localhost:8000`, demo token).
- **Onboarding flow** = `NavigationStack` with typed routes; state persisted after each step (`PUT` calls), resumable.
- **Tap-the-house picker:** illustration with tappable hotspots in relative coordinates (0–1) so it scales; selected
  = chip with check (no glow). Sheets for car and battery (node `78:423`, page 1 `73:330`).
- **Today screen:** hero (illustration + sky gradient by `phase` + sun/moon position from `sun_position`), chips for running
  devices, content panel with timeline (Now dot, sunny & cheap segment, pricey segment, labels under segments),
  items list, primary action. Updates live from `LiveFrame`.
- **Widget** (small/medium): best window today + next action. **Live Activity**: "Washer running on sunshine · done 13:00".
- **Push:** register on onboarding step 10; handle deep links.
- **Accessibility:** Dynamic Type, VoiceOver labels for the house hotspots and charts, contrast ≥ 4.5:1 for text.
- **Simulator demo:** iPhone 16 Pro; `make demo` boots it, installs the app in demo mode and opens Today.

---

## 10. Developer & demo experience

- `make setup` — Python venv, backend deps, arduino-cli core, Xcode check.
- `make test` — engine + backend tests (pytest), iOS unit tests (`xcodebuild test`).
- `make demo` — 1) start backend in demo mode (`SMARTE_MODE=demo`), 2) compile sketch, remind to start Wokwi
  (VS Code: F1 › Wokwi: Start Simulator — tab must stay visible), 3) connect to `rfc2217://localhost:4000` (retry until up),
  4) boot iOS Simulator with the app, 5) open `http://localhost:8000/director` in the browser.
  If Wokwi or the Simulator is not available, the Director still runs with its own house view (graceful degradation).
- `make validate` — run 365 days for DE and CA and print the violations and yearly savings (§5.8).
- `make rehearse` — run the scenario at ×20 headless and print the story events in order (sanity check before presenting).

---

## 11. Build order (milestones) & acceptance criteria

| M | Deliverable | Done when |
|---|---|---|
| 0 | Monorepo restructure, `make test` green | existing engine tests pass from `engine/` |
| 1 | Engine: scenario clock with inputs-only schema check, sun source modes, baseline with fair count, story events, today-items, year validation, replay | new unit tests; `make rehearse` prints all §8.3 events for demo-day-de; `make validate` reports no violations for DE and CA |
| 2 | Wokwi house | diagram matches §7 table; LEDs follow the engine; slider changes sun within 1 s |
| 3 | Backend: models, migrations, onboarding + daily APIs, live WS, demo control | API tests; OpenAPI docs at `/docs` |
| 4 | Director | layout §8.2, cause→effect highlighting, flows, captions, keys, chapters, speaker notes |
| 5 | iOS onboarding (11 screens + sheets + DE variants) | side-by-side screenshots vs Figma for every screen in `docs/screens/` |
| 6 | iOS main app (Today 3 states, Week, Savings, Settings) live from WS | Today changes within 1 s of a Director/Wokwi change |
| 7 | Notifications, widget, Live Activity | `simctl push` shows morning plan + start_now at the right story moments |
| 8 | Rehearsal polish | full 6-minute run with no manual fixes; README "How to run the demo" |

**Global acceptance:** the whole demo starts with one command; every visible change has a visible cause; no jargon in the app;
German + English; tests green.

---

## 12. Out of scope (for now)
Real device integrations beyond adapters' interfaces, payments, multi-home accounts, Android, production APNs certificates,
VPP/grid-operator features. Keep interfaces ready, don't build them.

## 13. Facts & numbers used (keep in config, not in code)
- DE: EEG feed-in new ≤10 kWp systems 7.78 ct (Feb–Jul 2026), 7.70 ct (from Aug 2026); no payment during negative
  exchange prices for new systems (Solarspitzengesetz); household price ≈ 35 ct fixed or dynamic (spot + fees + VAT).
- CA: PG&E average export ≈ 3.9 ¢ (Net Billing), average residential import ≈ 39 ¢, peak 4–9 pm (illustrative schedules).
- Defaults: 6 kWp south-facing, 60 kWh EV (bidirectional), 200 l water tank, heat pump 2.5 kW el., washer 2 kW/90 min,
  dryer 2.5 kW/75 min, dishwasher 1.8 kW/120 min. DE heat pump has a 3 kW electric backup heater (below about −9 °C the heat pump alone can't hold 20 °C).
