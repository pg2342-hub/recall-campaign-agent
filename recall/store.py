"""A made-up Toyota store: its service customers, its recall bay hours and its parts shelf.

All of it is synthetic and seeded, so every run is the same. The recalls each car carries come from the
real NHTSA list for its model and year (recalls.py); which cars a campaign covers, and which owners have
already had the fix, are drawn here."""

from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass, field

from .recalls import Campaign

SEED = 11
START = dt.date(2027, 1, 11)  # a Monday
DAYS = 36  # six weeks, Monday to Saturday of week six
# Rough mix of a Toyota store's service drive. Assumption for the simulation.
MIX = {"RAV4": 18, "CAMRY": 16, "COROLLA": 13, "TACOMA": 10, "HIGHLANDER": 9, "PRIUS": 6, "TUNDRA": 5,
       "SIENNA": 5, "4RUNNER": 5, "COROLLA CROSS": 4, "GRAND HIGHLANDER": 2, "SEQUOIA": 2, "VENZA": 2,
       "BZ4X": 1, "C-HR": 2}
FIRST = ["Maria", "James", "Linh", "Carlos", "Priya", "David", "Ana", "Kevin", "Sofia", "Wei", "Jose", "Emily",
         "Rosa", "Michael", "Mei", "Luis", "Sarah", "Daniel", "Guadalupe", "Ryan", "Fatima", "Tom", "Elena", "Raj"]
LAST = ["Garcia", "Nguyen", "Chen", "Lopez", "Patel", "Kim", "Martinez", "Wong", "Smith", "Hernandez",
        "Lee", "Flores", "Johnson", "Tran", "Ramirez", "Singh", "Brown", "Torres", "Park", "Diaz"]
SPANISH_FIRST = {"Maria", "Carlos", "Ana", "Sofia", "Jose", "Rosa", "Luis", "Guadalupe", "Elena"}
RECALL_HOURS_PER_DAY = 14.0  # tech hours the shop sets aside for recall work, Monday to Saturday
SLOTS = ["7:30 AM", "9:00 AM", "10:30 AM", "12:00 PM", "1:30 PM", "3:00 PM"]


NAMES = {"RAV4": "RAV4", "4RUNNER": "4Runner", "BZ4X": "bZ4X", "C-HR": "C-HR"}


def model_name(m: str) -> str:
    return NAMES.get(m, m.title())


@dataclass
class Car:
    id: str
    owner: str
    lang: str
    model: str
    year: int
    open: list = field(default_factory=list)  # campaign numbers still open on this car


@dataclass
class Store:
    cars: list
    campaigns: dict
    parts: dict  # campaign -> units on the shelf on day 0
    restock: dict  # campaign -> (day the next shipment lands, units)
    hours: float = RECALL_HOURS_PER_DAY

    def day(self, i: int) -> dt.date:
        d, n = START, 0
        while True:
            if d.weekday() < 6:
                if n == i:
                    return d
                n += 1
            d += dt.timedelta(days=1)


def build(campaigns: dict[str, Campaign], n_cars: int = 2400, seed: int = SEED) -> Store:
    rng = random.Random(seed)
    by_mv: dict = {}
    for c in campaigns.values():
        for mv in c.vehicles:
            by_mv.setdefault(mv, []).append(c)
    years = range(2016, 2027)
    models = list(MIX)
    cars = []
    for i in range(n_cars):
        model = rng.choices(models, weights=[MIX[m] for m in models])[0]
        ys = [y for y in years if any(mv == (model, y) for mv in by_mv)] or [2022]
        # newer cars are more common in a franchise service drive
        year = rng.choices(ys, weights=[1 + (y - 2015) for y in ys])[0]
        first, last = rng.choice(FIRST), rng.choice(LAST)
        lang = "es" if first in SPANISH_FIRST and rng.random() < 0.55 else "en"
        car = Car(f"C{i + 1:04d}", f"{first} {last}", lang, model, year)
        for c in by_mv.get((model, year), []):
            if c.ota:
                continue  # fixed over the air; no visit
            if rng.random() > 0.45:
                continue  # campaign covers only some VINs of that model and year
            age = 2027 - int((c.reported or "01/01/2026")[-4:])
            if rng.random() < min(0.9, 0.35 + 0.12 * age):
                continue  # owner already had it fixed
            car.open.append(c.number)
        cars.append(car)
    open_ = {n for car in cars for n in car.open}
    parts, restock = {}, {}
    for n in sorted(open_):
        need = sum(n in car.open for car in cars)
        c = campaigns[n]
        if c.pending:
            parts[n], restock[n] = 0, None
            continue
        r = rng.random()
        if r < 0.25:  # short on parts: a shipment lands in week two or three
            parts[n], restock[n] = max(1, need // 6), (rng.choice([6, 9, 12]), need)
        else:
            parts[n], restock[n] = need, None
    return Store(cars, campaigns, parts, restock)
