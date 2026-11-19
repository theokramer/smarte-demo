"""Talking to the Arduino.

Protocol (one text line per message, 115200 baud):
  laptop -> Arduino
    L <led> <0|1>      LED channel on/off          e.g.  L 1 1   (rooms, heat pump, water heater, machines, home)
    M <0-255>          motor speed (washer)       e.g.  M 200
    EV <level> <C|D|I> EV battery bar + mode      e.g.  EV 2 C
    G <B|S|O>          grid LEDs: buying/selling/off
    PING               keep-alive (the Arduino turns the motor off after 5 s of silence)
  Arduino -> laptop
    HELLO smarte-house <version>
    S <raw>            photo sensor reading 0..1023, about 5x per second
    PONG / OK / ERR <text>
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
from datetime import datetime
from pathlib import Path

from .controller import Outputs

log = logging.getLogger(__name__)


LIGHT_NAMES = {"G": "green — we use our own energy and sell what's left", "R": "red — we buy from the grid",
               "O": "off"}


def find_arduino() -> str | None:
    """The first Arduino-looking USB serial port, or None."""
    from serial.tools import list_ports
    ports = list(list_ports.comports())
    for p in ports:
        if p.vid == 0x2341 or "arduino" in (p.description or "").lower() or "arduino" in (p.manufacturer or "").lower():
            return p.device
    for p in ports:
        if "usbmodem" in p.device or "usbserial" in p.device or "ttyACM" in p.device:
            return p.device
    return None


def encode(prev: Outputs | None, new: Outputs, force: bool = False, profile: str = "house") -> list[str]:
    """Only send what changed (or everything when force=True). profile: "house" (full demo house) or "light"
    (the three-LED traffic light board, demo/arduino/smarte_light)."""
    if profile == "light":                       # red/green light + the washer (servo)
        lines = []
        if force or prev is None or prev.light != new.light:
            lines.append(f"T {new.light}")
        if force or prev is None or prev.motor != new.motor:
            lines.append(f"M {new.motor}")
        return lines
    lines = []
    for led, on in sorted(new.leds.items()):
        if force or prev is None or prev.leds.get(led) != on:
            lines.append(f"L {led} {int(on)}")
    if force or prev is None or prev.motor != new.motor:
        lines.append(f"M {new.motor}")
    if force or prev is None or (prev.ev_level, prev.ev_mode) != (new.ev_level, new.ev_mode):
        lines.append(f"EV {new.ev_level} {new.ev_mode}")
    if force or prev is None or prev.grid != new.grid:
        lines.append(f"G {new.grid}")
    return lines


def sensor_to_kw(raw: float, dark: int, bright: int, peak_kw: float) -> float:
    """Map the photo sensor to 'how much the panels produce right now'."""
    if bright == dark:
        return 0.0                       # works both ways: some sensors read LOWER when brighter
    x = (raw - dark) / (bright - dark)
    return round(max(0.0, min(1.0, x)) * peak_kw, 3)


CALIBRATION = Path(".cache") / "sensor_calibration.json"    # written by `smarte hwtest`


def apply_calibration(cfg, path: Path | None = None) -> bool:
    """Use the photo sensor range measured by `smarte hwtest` (covered = dark, room light = bright) and, if a direct
    light was seen since, its reading (`sun_raw`). True if found."""
    try:
        c = json.loads((path or CALIBRATION).read_text())
        cfg.sensor.dark_raw, cfg.sensor.bright_raw = int(c["dark_raw"]), int(c["bright_raw"])
        cfg.sensor.sun_raw = int(c["sun_raw"]) if c.get("sun_raw") is not None else None
        return True
    except (OSError, KeyError, ValueError, TypeError):
        return False


def save_sun_raw(sun_raw: int, path: Path | None = None) -> None:
    """Keep the direct-light reading with the calibration, so the next run knows it too."""
    path = path or CALIBRATION
    try:
        c = json.loads(path.read_text())
    except (OSError, ValueError):
        return                              # no calibration file: nothing to add it to
    c["sun_raw"] = int(sun_raw)
    path.write_text(json.dumps(c))


def sun_top(sensor) -> int:
    """The reading that counts as full sun when the sensor is the sun: the direct light if one was seen, else room light."""
    return sensor.sun_raw if sensor.sun_raw is not None else sensor.bright_raw


ADC_MAX = 1023


def light_level(raw: float, higher_is_brighter: bool) -> float:
    """How much light falls on the photo resistor, in arbitrary units. The raw reading is a voltage divider, so it
    flattens out near the end of its range: on the real board a bright room reads 918, a phone light 985 and the top is
    1023. The resistor's conductance behind it keeps growing with the light, so that is what we compare."""
    raw = min(max(float(raw), 8.0), ADC_MAX - 8.0)        # the last few counts are noise, not light
    return raw / (ADC_MAX - raw) if higher_is_brighter else (ADC_MAX - raw) / raw


def sensor_light(raw: float, sensor, direct: bool = False) -> float:
    """How bright the sensor sees it, 0..1.
    direct=False (scripted days): against room light, straight from the reading. Room light = 1, covered = 0.
    direct=True (the sensor is the sun): against a direct light, by the light itself. A phone light = 1, covered = 0,
    and room light is whatever share of the phone's light the room has."""
    if not direct:
        return sensor_to_kw(raw, sensor.dark_raw, sensor.bright_raw, 1.0)
    if sensor.bright_raw == sensor.dark_raw:
        return 0.0
    up = sensor.bright_raw > sensor.dark_raw
    dark, top = light_level(sensor.dark_raw, up), light_level(sun_top(sensor), up)
    if top <= dark:
        return 0.0
    return round(max(0.0, min(1.0, (light_level(raw, up) - dark) / (top - dark))), 4)


class SunLearner:
    """Learns what "full sun" reads like on this sensor. Room light is all a calibration may know, and a lamp or a phone
    light held on the sensor is much more light than that. When such a light holds for a few readings in a row, it
    becomes the new top (a single spike doesn't count). Works for sensors that read higher and ones that read lower
    when it gets brighter."""
    HOLD = 4                    # readings in a row (about a second)

    def __init__(self):
        self.recent: list[tuple[float, float]] = []      # (light, raw)

    def see(self, raw: float, sensor) -> bool:
        """True when this reading moved the top (sensor.sun_raw)."""
        if sensor.bright_raw == sensor.dark_raw:
            return False
        up = sensor.bright_raw > sensor.dark_raw
        # clearly more light than anything so far: half as much again at first, then 15 % more than the best
        need = (1.5 if sensor.sun_raw is None else 1.15) * light_level(sun_top(sensor), up)
        self.recent = (self.recent + [(light_level(raw, up), raw)])[-self.HOLD:]
        if len(self.recent) < self.HOLD or min(self.recent)[0] < need:
            return False
        sensor.sun_raw = int(round(min(self.recent)[1]))             # the dimmest of them: nothing it didn't hold
        self.recent = []
        return True


def three_point_calibration(room: list, covered: list, lit: list) -> dict:
    """Calibration from three steps done on purpose: left alone, covered, a phone light on it. Which way the sensor
    reads comes from the covered step, never from a guess. Raises ValueError with what went wrong."""
    mid = lambda v: sorted(v)[len(v) // 2]
    if not room or not covered:
        raise ValueError("no readings")
    r = mid(room)
    c = min(covered, key=lambda v: -abs(v - r))                     # the reading farthest from room light
    if abs(c - r) < 30:
        raise ValueError(f"covering it barely changed the reading ({r:.0f} → {c:.0f}). Check the wiring "
                         "(5 V – photo resistor – A0 – 10 kΩ – GND) and cover it completely.")
    out = {"dark_raw": int(c), "bright_raw": int(r)}
    if lit:
        up = r > c
        best = max(lit) if up else min(lit)
        if (best - r) * (1 if up else -1) >= 15:                     # the light really is brighter than the room
            near = [v for v in lit if abs(v - best) <= 0.25 * abs(best - r)]
            out["sun_raw"] = int(mid(near))
    return out


def calibration_range(readings: list[float]) -> tuple[int, int]:
    """(dark_raw, bright_raw) from readings taken while going dark first, then bright.

    Some sensors read LOWER when brighter, so the extreme that was reached first is the dark one.
    """
    lo, hi = min(readings), max(readings)
    dark_first_is_low = readings.index(lo) <= readings.index(hi)
    return (int(lo), int(hi)) if dark_first_is_low else (int(hi), int(lo))


class SerialLink:
    """USB serial connection to the Arduino UNO R4 WiFi (works for any Arduino)."""
    sensor_name = "Arduino photo sensor"

    def __init__(self, port: str, baud: int = 115200):
        import serial  # pyserial, imported here so the simulator works without it

        if "://" in port:   # e.g. rfc2217://localhost:4000 = Wokwi simulator's forwarded serial port
            self.ser = serial.serial_for_url(port, baudrate=baud, timeout=0.1)
            time.sleep(0.5)
        else:
            self.ser = serial.Serial(port, baud, timeout=0.1)
            time.sleep(2.0)  # a real board resets when the port opens
        self.raw: float | None = None
        self.raw_pins: list[int] = []   # all analog pins (the light board sends them once a second)
        self.hello: str | None = None
        self.profile = "house"
        self._prev: Outputs | None = None
        self._last_full = 0.0
        self._stop = False
        self._lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()
        self._send(["HELLO?"])            # the R4 doesn't reset when the port opens, so ask who's there
        end = time.monotonic() + 3.0
        while self.hello is None and time.monotonic() < end:
            time.sleep(0.05)

    def _reader(self) -> None:
        buf = b""
        while not self._stop:
            try:
                buf += self.ser.read(256)
            except Exception as e:  # cable pulled …
                if self._stop:
                    return            # we closed the port ourselves
                log.error("serial read failed: %s", e)
                time.sleep(0.5)
                continue
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._handle(line.decode(errors="ignore").strip())

    def _handle(self, line: str) -> None:
        if line.startswith("S "):
            try:
                self.raw = float(line[2:])
            except ValueError:
                pass
        elif line.startswith("RAW "):
            try:
                self.raw_pins = [int(x) for x in line[4:].split()]
            except ValueError:
                pass
        elif line.startswith("HELLO"):
            self.hello = line
            self.profile = "light" if "smarte-light" in line else "house"
            self._prev = None  # board restarted -> resend everything
        elif line.startswith("ERR"):
            log.warning("Arduino: %s", line)

    def _send(self, lines: list[str]) -> None:
        with self._lock:
            for l in lines:
                self.ser.write((l + "\n").encode())

    def read_sensor(self, now: datetime) -> float | None:
        return self.raw

    def apply(self, out: Outputs) -> None:
        force = time.monotonic() - self._last_full > 10
        lines = encode(self._prev, out, force=force, profile=self.profile)
        if force:
            self._last_full = time.monotonic()
        self._send(lines + ["PING"])
        self._prev = out

    def close(self) -> None:
        self._stop = True
        self._send(["T O", "M 0"] if self.profile == "light" else ["M 0", "G O"])
        self.ser.close()


class SimulatedLink:
    """Pretends to be the Arduino: the 'photo sensor' follows the solar forecast (+ passing clouds)."""
    sensor_name = "simulated sensor (follows the forecast)"
    follows_forecast = True

    def __init__(self, forecast, dark: int, bright: int, peak_kw: float, clouds: bool = True, seed: int = 1):
        self.forecast, self.dark, self.bright, self.peak_kw = forecast, dark, bright, peak_kw
        self.clouds = clouds
        self.rng = random.Random(seed)
        self.state: Outputs | None = None
        self.sent: list[str] = []
        self._cloud_until: datetime | None = None

    def read_sensor(self, now: datetime) -> float:
        kw = self.forecast.solar_kw(now)
        if self.clouds:
            if self._cloud_until and now < self._cloud_until:
                kw *= 0.35
            elif kw > 1 and self.rng.random() < 0.004:  # occasionally a cloud for ~20 min
                from datetime import timedelta
                self._cloud_until = now + timedelta(minutes=20)
        frac = kw / self.peak_kw if self.peak_kw else 0
        raw = self.dark + frac * (self.bright - self.dark) + self.rng.uniform(-6, 6)
        return max(0.0, min(1023.0, raw))

    def apply(self, out: Outputs) -> None:
        self.sent.extend(encode(self.state, out))
        self.state = out

    def close(self) -> None:
        pass
