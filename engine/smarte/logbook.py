"""SQLite log of every decision (so we can explain and chart the day afterwards)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .controller import Decision

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions_v2 (
  run_id TEXT, time TEXT, solar_kw REAL, house_kw REAL, machines_kw REAL, climate_kw REAL, water_kw REAL,
  indoor_c REAL, tank_c REAL, t_out REAL, home INTEGER,
  ev_charge_kw REAL, ev_discharge_kw REAL, grid_import_kw REAL, grid_export_kw REAL,
  curtailed_kw REAL, buy REAL, sell REAL, ev_soc REAL, money REAL, reason TEXT
);
CREATE TABLE IF NOT EXISTS plans (run_id TEXT, time TEXT, notes TEXT);
"""


class Logbook:
    def __init__(self, path: str | Path, run_id: str):
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)
        self.run_id = run_id

    def decision(self, d: Decision, money: float) -> None:
        self.db.execute(
            "INSERT INTO decisions_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.run_id, d.time.isoformat(), d.solar_kw, d.house_kw, d.machines_kw, d.climate_kw, d.water_kw,
             d.indoor_c, d.tank_c, d.t_out, int(d.home), d.ev_charge_kw,
             d.ev_discharge_kw, d.grid_import_kw, d.grid_export_kw, d.curtailed_kw, d.buy, d.sell,
             d.ev_soc, money, d.reason))

    def plan(self, time, notes: list[str]) -> None:
        self.db.execute("INSERT INTO plans VALUES (?,?,?)", (self.run_id, time.isoformat(), " | ".join(notes)))

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.commit()
        self.db.close()
