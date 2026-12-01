"""Where the live house is: the place the demo is running in, not a fixed town.

1. The location this computer's browser gave (a button on `/inputs`, kept in .cache/place.json, rounded to about 1 km).
2. Otherwise the computer's time zone picks the home: the German one or the Californian one.
Nothing is sent to a location service. Open-Meteo gets the coordinates, as it needs them for the weather.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
SAVED = ROOT / ".cache/place.json"
GERMANY, CALIFORNIA = ROOT / "engine/config/germany.yaml", ROOT / "engine/config/california.yaml"


@dataclass
class Place:
    config: Path
    how: str                                  # plain words for the page
    overrides: dict = field(default_factory=dict)
    prices_fit: bool = True                   # False: we have no prices for here, the nearest home's stand in
    exact: bool = False


def system_zone() -> Optional[str]:
    """The computer's time zone, e.g. America/Los_Angeles."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name:
        path = os.path.realpath("/etc/localtime")
        name = path.split("zoneinfo/", 1)[1] if "zoneinfo/" in path else ""
    try:
        ZoneInfo(name)
        return name or None
    except Exception:
        return None


def _home(zone: str) -> tuple[Path, bool]:
    """(the home to use, do its prices belong here)"""
    if zone in ("Europe/Berlin", "Europe/Busingen"):
        return GERMANY, True
    if zone == "America/Los_Angeles":
        return CALIFORNIA, True
    return (CALIFORNIA if zone.startswith(("America/", "US/", "Pacific/")) else GERMANY), False


def check(lat: float, lon: float, zone: str) -> dict:
    """A location from outside, checked and rounded. Raises ValueError."""
    lat, lon = float(lat), float(lon)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("not a place on earth")
    try:
        ZoneInfo(zone)
    except Exception:
        raise ValueError("unknown time zone")
    return {"lat": round(lat, 2), "lon": round(lon, 2), "timezone": zone}


def save(where: dict, path: Path = SAVED) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(where))


def _same_clock(a: str, b: str) -> bool:
    now = datetime.now()
    return ZoneInfo(a).utcoffset(now) == ZoneInfo(b).utcoffset(now)


def find(saved: Path = SAVED, zone: Optional[str] = None) -> Place:
    zone = zone or system_zone()
    try:
        raw = json.loads(saved.read_text())
        w = check(raw["lat"], raw["lon"], raw["timezone"])
        if zone and not _same_clock(zone, w["timezone"]):     # the computer has travelled since
            w = None
    except (OSError, ValueError, KeyError, TypeError):
        w = None
    if w:
        cfg, fits = _home(w["timezone"])
        return Place(cfg, "this computer's location", {"home": {"name": "Live house", "latitude": w["lat"],
                     "longitude": w["lon"], "timezone": w["timezone"]}}, fits, True)
    if not zone:
        return Place(GERMANY, "default home, the computer's time zone is unknown")
    cfg, fits = _home(zone)
    return Place(cfg, f"default home for the computer's time zone, {zone}",
                 {} if fits else {"home": {"timezone": zone}}, fits)
