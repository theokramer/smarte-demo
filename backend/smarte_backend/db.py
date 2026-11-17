"""Homes, appliances, push tokens and saved days (SQLite via SQLAlchemy 2).

Onboarding answers are stored here. The demo home is seeded from the engine's Germany config on first start.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from smarte.config import load_config

ROOT = Path(__file__).resolve().parents[2]
DEMO_HOME_ID = "demo"


def _id() -> str:
    return uuid.uuid4().hex[:12]


class Base(DeclarativeBase):
    pass


class Home(Base):
    __tablename__ = "homes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    name: Mapped[str] = mapped_column(String(120), default="My home")
    address: Mapped[str] = mapped_column(String(300), default="")
    lat: Mapped[float] = mapped_column(Float, default=0.0)
    lon: Mapped[float] = mapped_column(Float, default=0.0)
    country: Mapped[str] = mapped_column(String(2), default="DE")
    currency: Mapped[str] = mapped_column(String(4), default="€")
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Berlin")
    utility: Mapped[str] = mapped_column(String(120), default="")
    solar: Mapped[dict] = mapped_column(JSON, default=dict)          # panels, kw, direction, install_date, export
    tariff: Mapped[dict] = mapped_column(JSON, default=dict)         # price_type, import/export prices
    routine: Mapped[dict] = mapped_column(JSON, default=dict)        # mostly_home | mostly_away | changes + times
    notifications: Mapped[dict] = mapped_column(JSON, default=dict)  # morning_plan time, enabled kinds
    onboarding_step: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    appliances: Mapped[list["Appliance"]] = relationship(back_populates="home", cascade="all, delete-orphan")


class Appliance(Base):
    __tablename__ = "appliances"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    home_id: Mapped[str] = mapped_column(ForeignKey("homes.id"))
    kind: Mapped[str] = mapped_column(String(32))                  # washer | dryer | dishwasher | car | heat_pump | …
    name: Mapped[str] = mapped_column(String(80))
    start: Mapped[str] = mapped_column(String(16), default="manual")   # smart | timer | manual
    details: Mapped[dict] = mapped_column(JSON, default=dict)      # car: bidirectional, model; battery: model
    home: Mapped[Home] = relationship(back_populates="appliances")


class PushToken(Base):
    __tablename__ = "push_tokens"
    token: Mapped[str] = mapped_column(String(200), primary_key=True)
    home_id: Mapped[str] = mapped_column(ForeignKey("homes.id"))
    platform: Mapped[str] = mapped_column(String(16), default="ios")


class DailySavings(Base):
    __tablename__ = "daily_savings"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    home_id: Mapped[str] = mapped_column(ForeignKey("homes.id"))
    day: Mapped[date] = mapped_column(Date)
    scenario: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    saved: Mapped[float] = mapped_column(Float)
    baseline_cost: Mapped[float] = mapped_column(Float)
    smarte_cost: Mapped[float] = mapped_column(Float)


KINDS = {"Washer": "washer", "Dryer": "dryer", "Dishwasher": "dishwasher"}


def make_db(url: str = "sqlite:///smarte_backend.sqlite") -> sessionmaker:
    eng = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    Base.metadata.create_all(eng)
    maker = sessionmaker(eng, expire_on_commit=False)
    with maker() as db:
        seed_demo_home(db)
    return maker


def seed_demo_home(db: Session) -> Home:
    home = db.get(Home, DEMO_HOME_ID)
    if home:
        return home
    cfg = load_config(ROOT / "engine/config/germany.yaml")
    exp = cfg.prices["export"]
    home = Home(id=DEMO_HOME_ID, name=cfg.home.name, address="Potsdam, Germany", lat=cfg.home.latitude,
                lon=cfg.home.longitude, country=cfg.home.country, currency=cfg.home.currency,
                timezone=cfg.home.timezone, utility="E.ON",
                solar={"kw": cfg.solar.peak_kw, "panels": round(cfg.solar.peak_kw / 0.4), "direction": "south",
                       "install_date": "2023_or_later", "export": exp["mode"]},
                tariff={"price_type": cfg.prices["import"]["mode"], "export_rate": exp.get("eeg_rate"),
                        "fixed_import": cfg.prices["import"].get("fixed")},
                routine={"pattern": "changes", "weekdays": {"leave": "07:45", "back": "17:30"},
                         "quiet_hours": "22:00-07:00"},
                notifications={"morning_plan": "07:30", "enabled": ["morning_plan", "start_now"]},
                onboarding_step=11)
    for a in cfg.appliances:
        home.appliances.append(Appliance(kind=KINDS.get(a.name, a.name.lower()), name=a.name, start=a.start))
    if cfg.ev:
        home.appliances.append(Appliance(kind="car", name="Car", start="smart",
                                         details={"bidirectional": cfg.ev.bidirectional}))
    if cfg.climate:
        home.appliances.append(Appliance(kind="heat_pump", name="Heat pump", start="smart"))
    if cfg.water:
        home.appliances.append(Appliance(kind="water_heater", name="Water heater", start="smart"))
    db.add(home)
    db.commit()
    return home


def home_dict(h: Home) -> dict:
    return {"id": h.id, "name": h.name, "address": h.address, "lat": h.lat, "lon": h.lon, "country": h.country,
            "currency": h.currency, "timezone": h.timezone, "utility": h.utility, "solar": h.solar, "tariff": h.tariff,
            "routine": h.routine, "notifications": h.notifications, "onboarding_step": h.onboarding_step,
            "appliances": [{"id": a.id, "kind": a.kind, "name": a.name, "start": a.start, "details": a.details}
                           for a in h.appliances]}


def all_homes(db: Session) -> list[Home]:
    return list(db.scalars(select(Home)))
