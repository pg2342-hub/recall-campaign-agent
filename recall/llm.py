"""The three jobs Claude does, all on text. It never picks a slot and never books anything.

1. write the outreach text for one owner: what the recall is, how serious NHTSA says it is, and the held slot,
2. read the owner's reply (yes, a different day and time, a question, sold it, fixed elsewhere, stop, or unclear),
3. answer an owner's question from the recall facts, or hand it to a service advisor.

Every answer is checked in code before it is used (checks.py). Calls are keyed by their input and saved to
runs/claude/calls.json, so the demo and CI replay them with no API key. scripts/record.py fills the file
with the Message Batches API: the engine runs, collects the calls it has no answer for, sends them as one
batch, and runs again until nothing is missing."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

MODEL = os.environ.get("RECALL_MODEL", "claude-opus-5-5")
PRICE_IN, PRICE_OUT = 4.0 / 1e6, 20.0 / 1e6  # list price per token; batch calls are billed at half
RUNS = Path(__file__).resolve().parents[1] / "runs" / "claude"

OUTREACH_VERSION = 2  # v2: slot given in the owner's language; several recalls named in a few words each
OUTREACH_SYSTEM = """You write one text message from a Toyota dealership's service department to a vehicle owner about an open safety recall on their car. The facts come from the NHTSA recall record and the store's schedule.

Rules:
- Write in the language given (en = English, es = Spanish). Address the owner by first name.
- Name the car (year and model) and say in plain words what the recall is about. With more than one recall, name each in three to six words. Do not quote NHTSA text and do not use campaign numbers.
- If park_it is true, say NHTSA advises not to drive the car until it is fixed, and that the store can arrange a tow. If park_outside is true, say to park it outside and away from buildings until it is fixed. Otherwise do not tell them to stop driving.
- If there is an offered slot, give its day, date and time exactly as written, and ask them to reply YES to book it or suggest another day and time.
- If remedy_pending is true for every recall, there is no slot: say the fix is not available yet and the store will text when parts arrive.
- Say the repair is free. Do not promise a loaner, a ride, or a wait time.
- Under 320 characters, counting everything. No emoji. Keep the words YES and the signature as given. Sign it "- Service, {store}"."""

OUTREACH_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["text"],
                   "properties": {"text": {"type": "string"}}}

READ_SYSTEM = """You read an owner's reply to a dealership's recall text that offered a service slot. Classify it.

- accept: they agree to the offered slot.
- counter: they want a different day or time. Give weekday (Monday to Saturday, in English) and after_hour, the earliest hour they name as a 24-hour integer (8 for "8 AM", 14 for "after 2", 12 for "noon"; if they name no time, 7).
- question: they ask something before deciding. Put the question in English in question.
- sold: they no longer have the car.
- done_elsewhere: they say the recall was already fixed.
- optout: they ask to stop getting texts.
- unclear: anything else (a thumbs up alone, "who is this", "maybe", "let me check").
Leave weekday empty, after_hour 0 and question empty unless the intent needs them."""

READ_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["intent", "weekday", "after_hour", "question"],
               "properties": {"intent": {"type": "string", "enum": ["accept", "counter", "question", "sold", "done_elsewhere", "optout", "unclear"]},
                              "weekday": {"type": "string", "enum": ["", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]},
                              "after_hour": {"type": "integer"},
                              "question": {"type": "string"}}}

ANSWER_SYSTEM = """You answer an owner's question about a recall by text, for a Toyota dealership's service department, in the language given. Use only the facts given: the NHTSA recall record and the store's notes. Under 300 characters, no emoji.

- If park_it is true and they ask about driving, say NHTSA advises not to drive it and the store can arrange a tow. If park_outside is true, say to park outside away from buildings.
- If the facts do not answer the question, or they ask whether a car with a crash or fire risk is safe to drive and park_it is false, do not guess: say a service advisor will call them today, and set handoff to true.
- Set tells_not_to_drive to true only if your answer tells them not to drive the car.
- End by asking whether the offered time works for them."""

ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["text", "handoff", "tells_not_to_drive"],
                 "properties": {"text": {"type": "string"}, "handoff": {"type": "boolean"}, "tells_not_to_drive": {"type": "boolean"}}}

JOBS = {"outreach": (OUTREACH_SYSTEM, OUTREACH_SCHEMA), "read": (READ_SYSTEM, READ_SCHEMA), "answer": (ANSWER_SYSTEM, ANSWER_SCHEMA)}


def key(kind: str, payload: str) -> str:
    return hashlib.sha256(f"{kind}\n{payload}".encode()).hexdigest()[:16]


def dumps(d: dict) -> str:
    return json.dumps(d, sort_keys=True, ensure_ascii=False)


class Oracle:
    """No model: the engine uses its own template text and the answer key. Used for the six-week comparison."""
    live = False

    def ask(self, kind, payload, fallback):
        return fallback


class Recorded:
    """Serves recorded Claude answers. In collect mode, a missing call is noted and the fallback is used, so the
    record script can send every missing call of a pass in one batch."""
    live = True

    def __init__(self, path: Path = RUNS / "calls.json", collect: bool = False):
        self.path = path
        self.calls = json.loads(path.read_text()) if path.exists() else {}
        self.collect = collect
        self.missing: dict = {}
        self.used: set = set()

    def ask(self, kind, payload, fallback):
        p = dumps(payload)
        k = key(kind, p)
        if k in self.calls:
            self.used.add(k)
            return self.calls[k]["out"]
        if not self.collect:
            raise KeyError(f"no recorded {kind} call for this input; run scripts/record.py")
        self.missing[k] = (kind, p)
        return fallback


def request(kind: str, payload: str) -> dict:
    system, schema = JOBS[kind]
    store = json.loads(payload).get("store", "the dealership")
    return {"model": MODEL, "max_tokens": 4000,
            "system": [{"type": "text", "text": system.replace("{store}", store), "cache_control": {"type": "ephemeral"}}],
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            "messages": [{"role": "user", "content": payload}]}
