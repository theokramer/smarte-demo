"""Solar forecast from Open-Meteo (free, no API key), with an offline clear-sky fallback.

We ask Open-Meteo directly for the irradiance on the tilted panel ("global_tilted_irradiance"),
so we don't need pvlib: solar_kw = irradiance / 1000 * peak_kw * performance_ratio * temperature_factor.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Optional

import requests

from .config import Config
from .series import Step, StepSeries

log = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# a past day: reanalysis (ERA5, ~5 days behind), else the archived forecasts for days it doesn't have yet
OPEN_METEO_HISTORY = ("https://archive-api.open-meteo.com/v1/archive",
                      "https://historical-forecast-api.open-meteo.com/v1/forecast")


def fetch_open_meteo(cfg: Config, days: int = 2, timeout: float = 15) -> dict:
    params = {
        "latitude": cfg.home.latitude,
        "longitude": cfg.home.longitude,
        "hourly": "global_tilted_irradiance,temperature_2m,cloud_cover",
        "tilt": cfg.solar.tilt,
        "azimuth": cfg.solar.azimuth,
        "forecast_days": days,
        "timezone": cfg.home.timezone,
    }
    r = requests.get(OPEN_METEO_URL, params=params, timeout=timeout)
    r.raise_for_status()
    return r.json()


def fetch_open_meteo_history(cfg: Config, first: date, last: date, timeout: float = 20) -> dict:
    """Hourly weather that really happened, first..last (inclusive)."""
    params = {
        "latitude": cfg.home.latitude, "longitude": cfg.home.longitude,
        "hourly": "global_tilted_irradiance,temperature_2m,cloud_cover",
        "tilt": cfg.solar.tilt, "azimuth": cfg.solar.azimuth, "timezone": cfg.home.timezone,
        "start_date": first.isoformat(), "end_date": last.isoformat(),
    }
    err: Exception = RuntimeError("no history source")
    for url in OPEN_METEO_HISTORY:
        try:
            r = requests.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            data = r.json()
            gti = data.get("hourly", {}).get("global_tilted_irradiance", [])
            if gti and sum(v is None for v in gti) <= len(gti) // 4:
                data["_source"] = url
                return data
            err = RuntimeError(f"{url}: no irradiance for these days yet")
        except Exception as e:      # try the next source
            err = e
    raise err


def _temperature_factor(temp_c: float | None) -> float:
    # Panels lose ~0.4 %/°C above 25 °C cell temperature; cells run ~20 °C above air in sun.
    if temp_c is None:
        return 1.0
    cell = temp_c + 20
    return max(0.75, 1 - 0.004 * max(0.0, cell - 25))


def parse_open_meteo(data: dict, cfg: Config) -> tuple[StepSeries, StepSeries, StepSeries]:
    """Returns (solar_kw, cloud_cover %, outdoor temperature °C) in 1-hour steps.

    Open-Meteo radiation values are the mean of the *preceding* hour,
    so the value stamped 13:00 belongs to 12:00–13:00.

    Stamps are local times, but with ONE fixed offset for the whole response (`utc_offset_seconds`, the
    offset in force when you ask). A June day requested in November comes back one hour off Berlin
    summer time, so the stamps must be read with that offset, not with the home's time zone.
    """
    tz = cfg.home.tz
    if "utc_offset_seconds" in data:
        tz = timezone(timedelta(seconds=data["utc_offset_seconds"]))
    h = data["hourly"]
    solar, clouds, temps = [], [], []
    for i, ts in enumerate(h["time"]):
        end = datetime.fromisoformat(ts).replace(tzinfo=tz)
        start = end - timedelta(hours=1)
        gti = h["global_tilted_irradiance"][i] or 0.0
        temp = h.get("temperature_2m", [None] * len(h["time"]))[i]
        kw = gti / 1000.0 * cfg.solar.peak_kw * cfg.solar.performance_ratio * _temperature_factor(temp)
        solar.append(Step(start, end, round(kw, 3)))
        cc = h.get("cloud_cover", [None] * len(h["time"]))[i]
        clouds.append(Step(start, end, float(cc) if cc is not None else 0.0))
        if temp is not None:  # temperature is instantaneous at the stamp -> centre it on the stamp
            temps.append(Step(end - timedelta(minutes=30), end + timedelta(minutes=30), float(temp)))
    return StepSeries(solar), StepSeries(clouds), StepSeries(temps)


# ---------- offline fallback ----------

def sun_elevation_deg(t: datetime, lat: float, lon: float) -> float:
    """Approximate solar elevation (NOAA formulas, accurate to ~1°)."""
    utc = t.astimezone(timezone.utc).timetuple()
    doy = utc.tm_yday
    hour = utc.tm_hour + utc.tm_min / 60
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    true_solar_min = hour * 60 + eqt + 4 * lon
    ha = math.radians(true_solar_min / 4 - 180)
    la = math.radians(lat)
    cos_zen = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return math.degrees(math.asin(max(-1.0, min(1.0, cos_zen))))


# typical monthly mean temperatures (°C): cool-continental (e.g. Potsdam) and mild coastal (e.g. Berkeley)
_MEAN_CONTINENTAL = [0.5, 1.5, 5, 10, 14.5, 18, 20, 19.5, 15, 10, 5, 1.5]
_MEAN_COASTAL = [10.5, 11.5, 12.5, 13.5, 15, 16.5, 17, 17.5, 18, 16.5, 13, 10.5]


def synthetic_temperature(cfg: Config, t: datetime) -> float:
    means = _MEAN_CONTINENTAL if abs(cfg.home.latitude) > 45 else _MEAN_COASTAL
    amp = 4.5 if abs(cfg.home.latitude) > 45 else 5.0
    lt = t.astimezone(cfg.home.tz)
    hour = lt.hour + lt.minute / 60
    return round(means[lt.month - 1] + amp * math.cos(2 * math.pi * (hour - 15) / 24), 1)


def synthetic_forecast(cfg: Config, start: datetime, hours: int = 48,
                       cloudiness: dict[int, float] | None = None) -> tuple[StepSeries, StepSeries, StepSeries]:
    """Clear-sky-ish solar curve from the sun's position. cloudiness: {day_offset: 0..1}."""
    tz = cfg.home.tz
    base = start.astimezone(tz).replace(minute=0, second=0, microsecond=0)
    cloudiness = cloudiness or {}
    solar, clouds, temps = [], [], []
    for i in range(hours * 4):
        s = base + timedelta(minutes=15 * i)
        mid = s + timedelta(minutes=7.5)
        elev = sun_elevation_deg(mid, cfg.home.latitude, cfg.home.longitude)
        clear = max(0.0, math.sin(math.radians(elev))) ** 1.15 * 1.05  # rough plane-of-array factor
        day = (s.date() - base.date()).days
        c = cloudiness.get(day, 0.15)
        kw = clear * cfg.solar.peak_kw * cfg.solar.performance_ratio * (1 - 0.75 * c)
        solar.append(Step(s, s + timedelta(minutes=15), round(kw, 3)))
        clouds.append(Step(s, s + timedelta(minutes=15), c * 100))
        temps.append(Step(s, s + timedelta(minutes=15), synthetic_temperature(cfg, mid)))
    return StepSeries(solar), StepSeries(clouds), StepSeries(temps)


class SolarForecast:
    """Keeps the latest forecast; refreshes from Open-Meteo, falls back to synthetic data."""
    local = False               # True: refresh() downloads nothing (a scripted weather service)

    def __init__(self, cfg: Config, offline: bool = False, cache_dir: Path | None = None,
                 replay_day: Optional[date] = None):
        self.cfg = cfg
        self.offline = offline
        self.replay_day = replay_day      # a real past day: the weather that really happened (forecast = what came)
        self.cache_file = (cache_dir or Path(".cache")) / f"open_meteo_{cfg.home.country}.json"
        self.solar: StepSeries = StepSeries([])
        self.clouds: StepSeries = StepSeries([])
        self.temps: StepSeries = StepSeries([])
        self.source = "none"

    def refresh(self, now: datetime) -> None:
        if self.replay_day:
            return self._refresh_replay()
        if not self.offline:
            try:
                data = fetch_open_meteo(self.cfg)
                self.cache_file.parent.mkdir(parents=True, exist_ok=True)
                self.cache_file.write_text(json.dumps(data))
                self.solar, self.clouds, self.temps = parse_open_meteo(data, self.cfg)
                self.source = "Open-Meteo"
                return
            except Exception as e:  # network down, API change …
                log.warning("Open-Meteo failed (%s), trying cache / offline curve", e)
                if self.cache_file.exists():
                    self.solar, self.clouds, self.temps = parse_open_meteo(json.loads(self.cache_file.read_text()), self.cfg)
                    self.source = "Open-Meteo (cached)"
                    return
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self.solar, self.clouds, self.temps = synthetic_forecast(self.cfg, start)
        self.source = "offline clear-sky curve"

    def _refresh_replay(self) -> None:
        day = self.replay_day
        if self.source.startswith("Open-Meteo history"):
            return                                    # the past doesn't change
        cache = self.cache_file.with_name(f"open_meteo_{self.cfg.home.country}_{day.isoformat()}.json")
        data = None
        if cache.exists():
            data = json.loads(cache.read_text())
        elif not self.offline:
            try:
                data = fetch_open_meteo_history(self.cfg, day - timedelta(days=1), day + timedelta(days=2))
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(data))
            except Exception as e:
                log.warning("Open-Meteo history failed (%s), using the offline curve for %s", e, day)
        if data:
            self.solar, self.clouds, self.temps = parse_open_meteo(data, self.cfg)
            self.source = f"Open-Meteo history {day.isoformat()}"
            return
        start = datetime.combine(day - timedelta(days=1), time(0), tzinfo=self.cfg.home.tz)
        self.solar, self.clouds, self.temps = synthetic_forecast(self.cfg, start, hours=96)
        self.source = f"offline clear-sky curve ({day.isoformat()})"

    def solar_kw(self, t: datetime) -> float:
        v = self.solar.at(t)
        return v if v is not None else 0.0

    def actual_solar_kw(self, t: datetime) -> float:
        """What the sun really does. Equal to the forecast here; a scenario adds surprises."""
        return self.solar_kw(t)

    def actual_temperature(self, t: datetime) -> float:
        return self.temperature(t)

    def temperature(self, t: datetime) -> float:
        v = self.temps.at(t)
        return v if v is not None else synthetic_temperature(self.cfg, t)

    def cloud_cover(self, t: datetime) -> float:
        v = self.clouds.at(t)
        return v if v is not None else 0.0
