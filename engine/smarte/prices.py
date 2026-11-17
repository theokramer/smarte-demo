"""Buy and sell prices per time slot.

Germany:  exchange (day-ahead) prices from aWATTar (free, no key) or ENTSO-E (free token),
          turned into a household price with fees + VAT. Feed-in = fixed EEG rate or exchange price.
California: time-of-use schedules from the config file (no API needed).
"""
from __future__ import annotations

import logging
import math
import os
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import requests

from .config import Config, Window
from .series import Step, StepSeries
from .weather import sun_elevation_deg

log = logging.getLogger(__name__)

AWATTAR_URL = "https://api.awattar.de/v1/marketdata"
ENTSOE_URL = "https://web-api.tp.entsoe.eu/api"
DE_LU_AREA = "10Y1001A1001A82H"   # bidding zone Germany–Luxembourg


# ---------- aWATTar ----------

def fetch_awattar(start: datetime, end: datetime, timeout: float = 15) -> dict:
    params = {"start": int(start.timestamp() * 1000), "end": int(end.timestamp() * 1000)}
    r = requests.get(AWATTAR_URL, params=params, timeout=timeout)
    r.raise_for_status()
    return r.json()


def parse_awattar(data: dict) -> StepSeries:
    """aWATTar returns Eur/MWh per interval (hourly or 15 min). We store €/kWh."""
    steps = []
    for row in data.get("data", []):
        s = datetime.fromtimestamp(row["start_timestamp"] / 1000, tz=timezone.utc)
        e = datetime.fromtimestamp(row["end_timestamp"] / 1000, tz=timezone.utc)
        steps.append(Step(s, e, row["marketprice"] / 1000.0))
    return StepSeries(steps)


# ---------- ENTSO-E ----------

def fetch_entsoe(start: datetime, end: datetime, token: str, timeout: float = 20) -> str:
    fmt = "%Y%m%d%H%M"
    params = {
        "securityToken": token, "documentType": "A44",
        "in_Domain": DE_LU_AREA, "out_Domain": DE_LU_AREA,
        "periodStart": start.astimezone(timezone.utc).strftime(fmt),
        "periodEnd": end.astimezone(timezone.utc).strftime(fmt),
    }
    r = requests.get(ENTSOE_URL, params=params, timeout=timeout)
    r.raise_for_status()
    return r.text


def parse_entsoe(xml_text: str) -> StepSeries:
    """Day-ahead price document (A44). Positions that repeat the previous price may be omitted."""
    root = ET.fromstring(xml_text)
    ns = {"n": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
    q = (lambda p: "n:" + p) if ns else (lambda p: p)
    steps = []
    for period in root.iter(("{%s}Period" % ns["n"]) if ns else "Period"):
        start = datetime.strptime(period.find(f"{q('timeInterval')}/{q('start')}", ns).text, "%Y-%m-%dT%H:%MZ")
        end = datetime.strptime(period.find(f"{q('timeInterval')}/{q('end')}", ns).text, "%Y-%m-%dT%H:%MZ")
        start, end = start.replace(tzinfo=timezone.utc), end.replace(tzinfo=timezone.utc)
        res = period.find(q("resolution"), ns).text  # PT15M or PT60M
        minutes = int(res[2:-1]) * (60 if res.endswith("H") else 1)
        step = timedelta(minutes=minutes)
        points = {int(p.find(q("position"), ns).text): float(p.find(q("price.amount"), ns).text)
                  for p in period.findall(q("Point"), ns)}
        n = int((end - start) / step)
        last = None
        for pos in range(1, n + 1):
            last = points.get(pos, last)
            if last is None:
                continue
            s = start + (pos - 1) * step
            steps.append(Step(s, s + step, last / 1000.0))  # €/MWh -> €/kWh
    return StepSeries(steps)


# ---------- offline exchange-price curve ----------

def synthetic_spot(cfg: Config, start: datetime, hours: int = 48) -> StepSeries:
    """Typical German day: cheap (even negative) at sunny midday, expensive in the evening."""
    tz = cfg.home.tz
    base = start.astimezone(tz).replace(minute=0, second=0, microsecond=0)
    steps = []
    for i in range(hours * 4):
        s = base + timedelta(minutes=15 * i)
        hour = s.hour + s.minute / 60
        sun = max(0.0, math.sin(math.radians(sun_elevation_deg(s, cfg.home.latitude, cfg.home.longitude))))
        evening = math.exp(-((hour - 19) ** 2) / 4)
        morning = math.exp(-((hour - 8) ** 2) / 3)
        price = 0.085 + 0.07 * evening + 0.03 * morning - 0.16 * sun
        steps.append(Step(s, s + timedelta(minutes=15), round(price, 4)))
    return StepSeries(steps)


# ---------- schedule (time-of-use) ----------

class Schedule:
    def __init__(self, spec: dict):
        self.rules = [(Window.parse(r["hours"]), float(r["price"])) for r in spec.get("schedule", [])]
        self.default = float(spec.get("default", 0.0))

    def at(self, t: datetime) -> float:
        for w, p in self.rules:
            if w.contains(t):
                return p
        return self.default


# ---------- the price book used by planner and controller ----------

class PriceBook:
    local = False               # True: refresh() downloads nothing (scripted prices)

    def __init__(self, cfg: Config, offline: bool = False, replay_day: Optional[date] = None):
        self.cfg = cfg
        self.offline = offline
        self.replay_day = replay_day      # a real past day: the exchange prices of that day
        self.imp = cfg.prices["import"]
        self.exp = cfg.prices["export"]
        self.spot: StepSeries = StepSeries([])
        self.spot_source = "none"
        self._imp_sched = Schedule(self.imp) if self.imp["mode"] == "schedule" else None
        self._exp_sched = Schedule(self.exp) if self.exp["mode"] == "schedule" else None
        # admin panel: "the price is X right now". Only near-term hours change, so the planner can
        # still tell expensive hours from cheap ones. The runner keeps moving override_until forward.
        self.buy_override: float | None = None
        self.sell_override: float | None = None
        self.override_until: datetime | None = None

    def _overridden(self, value: float | None, t: datetime) -> bool:
        return value is not None and self.override_until is not None and t <= self.override_until

    @property
    def needs_spot(self) -> bool:
        return (self.imp["mode"] == "dynamic" or self.exp["mode"] == "spot"
                or (self.exp["mode"] == "eeg_fixed" and self.exp.get("zero_when_spot_negative", False)))

    def refresh(self, now: datetime) -> None:
        if not self.needs_spot:
            return
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=2)
        if self.replay_day:
            if self.spot_source.startswith("history"):
                return                                # the past doesn't change
            start = datetime.combine(self.replay_day - timedelta(days=1), time(0), tzinfo=self.cfg.home.tz)
            end = start + timedelta(days=3)
        if not self.offline:
            try:
                if self.imp.get("source", "awattar") == "entsoe":
                    token = os.environ.get(self.imp.get("entsoe_token_env", "ENTSOE_TOKEN"), "")
                    if not token:
                        raise RuntimeError("ENTSO-E token missing (set the ENTSOE_TOKEN environment variable)")
                    self.spot = parse_entsoe(fetch_entsoe(start, end, token))
                    self.spot_source = "ENTSO-E day-ahead"
                else:
                    self.spot = parse_awattar(fetch_awattar(start, end))
                    self.spot_source = "aWATTar day-ahead"
                if len(self.spot):
                    if self.replay_day:
                        self.spot_source = f"history: {self.spot_source} {self.replay_day.isoformat()}"
                    return
            except Exception as e:
                log.warning("Exchange prices failed (%s), using offline curve", e)
        self.spot = synthetic_spot(self.cfg, start, hours=int((end - start).total_seconds() // 3600) + 24)
        self.spot_source = "offline price curve"

    def spot_at(self, t: datetime) -> float | None:
        return self.spot.at(t) if len(self.spot) else None

    def buy(self, t: datetime) -> float:
        if self._overridden(self.buy_override, t):
            return self.buy_override
        mode = self.imp["mode"]
        if mode == "fixed":
            return float(self.imp["fixed"])
        if mode == "schedule":
            return self._imp_sched.at(t)
        if mode == "dynamic":
            spot = self.spot_at(t)
            if spot is None:
                return float(self.imp.get("fixed", 0.35))
            return round((spot + float(self.imp.get("fees_per_kwh", 0.17))) * (1 + float(self.imp.get("vat", 0.19))), 4)
        raise ValueError(f"unknown import mode {mode}")

    def sell(self, t: datetime) -> float:
        if self._overridden(self.sell_override, t):
            return self.sell_override
        mode = self.exp["mode"]
        if mode == "none":
            return 0.0
        if mode == "schedule":
            return self._exp_sched.at(t)
        spot = self.spot_at(t)
        if mode == "eeg_fixed":
            if self.exp.get("zero_when_spot_negative") and spot is not None and spot < 0:
                return 0.0
            return float(self.exp["eeg_rate"])
        if mode == "spot":
            if spot is None:
                return 0.0
            return round(spot - float(self.exp.get("spot_fee_per_kwh", 0.0)), 4)  # can be negative!
        raise ValueError(f"unknown export mode {mode}")

    def export_allowed(self, t: datetime) -> bool:
        """Feeding in is forbidden when it costs money. With `grid_friendly_curtailment` the panels also hold back
        at a negative exchange price when the tariff still pays 0, to help the grid (it is allowed under EEG)."""
        if self.sell(t) < 0:
            return False
        if not self.exp.get("grid_friendly_curtailment", False) or self._overridden(self.sell_override, t):
            return True
        spot = self.spot_at(t)
        return spot is None or spot >= 0

    def describe(self) -> str:
        return f"buy: {self.imp['mode']}, sell: {self.exp['mode']}, exchange data: {self.spot_source}"
