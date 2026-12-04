"""Read the saved NHTSA records and turn them into campaigns the store can act on.

Everything here is code on public NHTSA fields: the park-it and park-outside flags, the component,
the consequence text and the remedy text. No model call."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "recalls.json"

# Tier 1: NHTSA tells owners not to drive or not to park inside. Tier 2: the consequence text names a fire,
# a loss of drive power, steering, braking or control, an air bag rupture, or an occupant not being
# restrained. Tier 3: everything else (cameras, lights, labels; NHTSA still calls these safety recalls).
T2_WORDS = re.compile(r"fire|loss of (vehicle )?(drive|motive|steer|brak|power|stability|control)|stall|rupture|"
                      r"unexpectedly opens|reduced braking|brake|restrain", re.I)
PENDING = re.compile(r"interim (letter|notification|notice)s?|(remedy|repair|parts?) (is|are) (not yet|currently not|not currently) available|interim notification|"
                     r"remedy (is )?under development|has not yet (developed|determined)|not yet available", re.I)
OTA = re.compile(r"over[- ]the[- ]air", re.I)

# Labor hours by kind of fix. These are assumptions for the simulation, not Toyota labor times.
HOURS = [
    (re.compile(r"software|reprogram|update|recalibrat", re.I), 0.6),
    (re.compile(r"air ?bag|seat ?belt", re.I), 1.5),
    (re.compile(r"fuel pump|engine|transmission|axle|drive ?shaft|crankshaft", re.I), 3.0),
    (re.compile(r"brake|steering|suspension", re.I), 2.0),
    (re.compile(r"label|manual|owner'?s guide", re.I), 0.3),
]


@dataclass(frozen=True)
class Campaign:
    number: str
    component: str
    summary: str
    consequence: str
    remedy: str
    park_it: bool
    park_outside: bool
    ota: bool
    pending: bool
    reported: str
    tier: int
    hours: float
    vehicles: tuple  # ((model, year), ...)

    @property
    def short(self) -> str:
        c = self.component.split(":")[-1].split(",")[0].strip().lower()
        return c or "vehicle"


def _hours(text: str) -> float:
    for rx, h in HOURS:
        if rx.search(text):
            return h
    return 1.0


def tier_of(park_it: bool, park_outside: bool, consequence: str, component: str) -> int:
    if park_it or park_outside:
        return 1
    if re.search(r"label|manual", component, re.I):
        return 3
    if T2_WORDS.search(consequence) or re.search(r"air ?bag|seat ?belt", component, re.I):
        return 2
    return 3


def load(path: Path = DATA) -> dict[str, Campaign]:
    raw = json.loads(path.read_text())
    by: dict[str, dict] = {}
    for v in raw["vehicles"]:
        for r in v["results"]:
            num = r.get("NHTSACampaignNumber") or r.get("NHTSAActionNumber")
            # Toyota's own campaigns only; regional distributors (other states) and equipment makers are left out
            if not num or not (r.get("Manufacturer") or "").startswith("Toyota Motor"):
                continue
            e = by.setdefault(num, {"r": r, "veh": set()})
            e["veh"].add((v["model"], v["year"]))
    out = {}
    for num, e in by.items():
        r = e["r"]
        comp = r.get("Component", "") or ""
        cons = r.get("Consequence", "") or ""
        rem = (r.get("Remedy", "") or "") + " " + (r.get("Notes", "") or "")
        pit, pout = bool(r.get("parkIt")), bool(r.get("parkOutSide"))
        out[num] = Campaign(
            number=num, component=comp, summary=(r.get("Summary") or "").strip(), consequence=cons.strip(),
            remedy=(r.get("Remedy") or "").strip(), park_it=pit, park_outside=pout,
            ota=bool(r.get("overTheAirUpdate")) or bool(OTA.search(rem)), pending=bool(PENDING.search(rem)),
            reported=r.get("ReportReceivedDate", ""), tier=tier_of(pit, pout, cons, comp),
            hours=_hours(comp + " " + rem), vehicles=tuple(sorted(e["veh"])),
        )
    return out
