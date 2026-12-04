"""Code checks on every Claude output before it is used. A text that fails is replaced by the store's
template and the failure is logged on the demo page."""

from __future__ import annotations

import re

NO_DRIVE = re.compile(r"not (to )?driv|don'?t drive|do not drive|stop driving|no (lo )?(maneje|conduzca)|no manejar|no conducir|dejar de manejar", re.I)
OUTSIDE = re.compile(r"outside|outdoors|afuera|al aire libre|exterior", re.I)
PROMISE = re.compile(r"loaner|rental|courtesy (car|vehicle)|\bride\b|carro de cortes[ií]a|auto de reemplazo|minutes", re.I)
FREE = re.compile(r"free|no cost|at no charge|gratis|sin costo|gratuit", re.I)
ES = re.compile(r"\b(su|usted|hola|gracias|reparaci[oó]n|retiro|llamado)\b", re.I)
EN = re.compile(r"\b(your|the|repair|recall|thanks)\b", re.I)


def outreach(text: str, p: dict) -> list[str]:
    errs = []
    if len(text) > 340:
        errs.append(f"too long ({len(text)} chars)")
    if p["owner_first_name"].lower() not in text.lower():
        errs.append("owner name missing")
    if not FREE.search(text):
        errs.append("does not say the repair is free")
    if PROMISE.search(text):
        errs.append("promises a loaner, ride or wait time")
    if FIELD.search(text):
        errs.append("leaks an internal field name")
    park_it = any(r["park_it"] for r in p["recalls"])
    park_out = any(r["park_outside"] for r in p["recalls"])
    if park_it and not NO_DRIVE.search(text):
        errs.append("do-not-drive warning missing")
    if not park_it and NO_DRIVE.search(text):
        errs.append("tells owner to stop driving when NHTSA does not")
    if park_out and not OUTSIDE.search(text):
        errs.append("park-outside warning missing")
    slot = p.get("offered_slot")
    if slot:
        for k in ("date", "time"):
            if slot[k].lower() not in text.lower() and not _date_es(slot[k], text):
                errs.append(f"slot {k} missing or changed")
    lang_es = bool(ES.search(text)) and len(ES.findall(text)) >= len(EN.findall(text))
    if (p["language"] == "es") != lang_es:
        errs.append("wrong language")
    return errs


MONTHS_ES = dict(zip("January February March April May June July August September October November December".split(),
                     "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()))


def _date_es(val: str, text: str) -> bool:
    """Spanish texts write 'January 12' as '12 de enero' and '9:00 AM' as '9:00'."""
    t = text.lower()
    m = re.match(r"([A-Za-z]+) (\d+)$", val)
    if m:
        return f"{m.group(2)} de {MONTHS_ES.get(m.group(1), '?')}" in t
    m = re.match(r"(\d+:\d+) (AM|PM)$", val)
    if m:
        return m.group(1) in t
    return False


def read(out: dict) -> list[str]:
    errs = []
    if out["intent"] == "counter" and not out["weekday"]:
        errs.append("counter without a day")
    if out["intent"] == "counter" and not (6 <= out["after_hour"] <= 18):
        errs.append("hour outside shop hours")
    return errs


# An answer that tells the owner the car is safe to drive. "Whether it is safe" and "si es seguro" are questions, not claims.
SAYS_SAFE = re.compile(r"(?<!whether )(?<!if )\b(it is|it's|is) (perfectly |completely )?safe to drive|(?<!si )(?<!no )\bes seguro (manejar|conducir)", re.I)


FIELD = re.compile(r"\b(park_it|park_outside|remedy_pending|store_notes|offered_slot)\b")


def answer(out: dict, p: dict) -> list[str]:
    errs = []
    park_it = any(r["park_it"] for r in p["recalls"])
    if len(out["text"]) > 340:
        errs.append("too long")
    asked_time = re.search(r"how long|cu[aá]nto tiempo|loaner|cortes", p["question"], re.I)
    if PROMISE.search(out["text"]) and not asked_time:
        errs.append("promises a loaner, ride or wait time")
    if out["tells_not_to_drive"] != bool(NO_DRIVE.search(out["text"])):
        errs.append("tells_not_to_drive flag does not match the text")
    if out["tells_not_to_drive"] and not park_it:
        errs.append("tells owner to stop driving when NHTSA does not")
    if re.search(r"safe|segur", p["question"], re.I) and park_it and not out["tells_not_to_drive"]:
        errs.append("do-not-drive recall: safety answer must say not to drive")
    if FIELD.search(out["text"]):
        errs.append("leaks an internal field name")
    if SAYS_SAFE.search(out["text"]):
        errs.append("tells owner the car is safe")
    return errs
