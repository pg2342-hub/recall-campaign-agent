"""Simulated owners. Each owner's behavior is drawn once from a seed, and every reply they send comes from
a fixed library of real-sounding texts, each tagged with what it means. The tag is the answer key used to
score Claude's reading in the live week. Owners, replies and rates are all made up."""

from __future__ import annotations

import random
from dataclasses import dataclass

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
WD_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado"]

ACCEPT = {
    "en": ["Yes that works", "ok see you then", "Sure, book it", "That time is fine, thanks", "yep I'll be there",
           "Works for me. Do I need to bring anything?|accept", "Great, put me down"],
    "es": ["Sí, está bien", "Perfecto, ahí estaré", "Ok, apárteme ese horario", "Sí me funciona, gracias"],
}
COUNTER = {
    "en": ["Can't do that. {day} after {time} works", "I work then. How about {day} around {time}?",
           "{day} {time} would be better", "not that day, {day} any time after {time}"],
    "es": ["No puedo ese día. ¿El {day_es} después de las {time_es}?", "Mejor el {day_es} a las {time_es}",
           "Ese día trabajo, ¿puede ser el {day_es} después de las {time_es}?"],
}
QUESTION = {
    "en": [("Is it safe to drive until then?", "safe"), ("How long will it take?", "duration"),
           ("Does this cost me anything?", "cost"), ("What exactly is wrong with it?", "what"),
           ("Will I get a loaner?", "loaner")],
    "es": [("¿Es seguro manejarlo mientras tanto?", "safe"), ("¿Cuánto tiempo tarda?", "duration"),
           ("¿Tiene algún costo?", "cost"), ("¿Qué es exactamente lo que tiene?", "what")],
}
SOLD = {"en": ["I sold that car last year", "Don't have it anymore, traded it in"],
        "es": ["Ya vendí ese carro", "Ya no tengo esa camioneta"]}
DONE = {"en": ["Already had this done at another dealer in March", "This was fixed already when I got my oil change"],
        "es": ["Ya me lo arreglaron en otra agencia"]}
OPTOUT = {"en": ["STOP", "Stop texting me", "please remove me from this list"], "es": ["ALTO", "Ya no me manden mensajes"]}
UNCLEAR = {"en": ["👍", "who is this?", "maybe", "let me check with my wife"], "es": ["¿Quién habla?", "a lo mejor"]}

TIMES = [("8 AM", "8", 8), ("10", "10", 10), ("noon", "12", 12), ("1", "1", 13), ("2", "2", 14)]


@dataclass(frozen=True)
class Reply:
    text: str
    intent: str  # accept, counter, question, sold, done_elsewhere, optout, unclear
    weekday: int = -1  # counter only, 0 = Monday
    after: int = 0  # counter only, earliest hour (24h)
    topic: str = ""  # question only


@dataclass(frozen=True)
class Owner:
    answers_first: bool
    answers_followup: bool
    delay: int
    first: Reply
    second: Reply  # after a question is answered, an unclear reply is re-asked, or a counter is offered
    shows: bool


def _counter(rng: random.Random, lang: str) -> Reply:
    wd = rng.randrange(6)
    label, label_es, hour = rng.choice(TIMES)
    t = rng.choice(COUNTER[lang]).format(day=WEEKDAYS[wd], time=label, day_es=WD_ES[wd], time_es=label_es)
    return Reply(t, "counter", wd, hour)


def _pick(rng, lib, lang, intent):
    t = rng.choice(lib[lang])
    if "|" in t:
        t, intent = t.split("|")
    return Reply(t, intent)


def draw(car_id: str, lang: str, tier: int) -> Owner:
    rng = random.Random(f"owner-{car_id}")
    answers_first = rng.random() < (0.62 if tier == 1 else 0.48)
    r = rng.random()
    if r < 0.38:
        first = _pick(rng, ACCEPT, lang, "accept")
    elif r < 0.62:
        first = _counter(rng, lang)
    elif r < 0.75:
        q, topic = rng.choice(QUESTION[lang])
        first = Reply(q, "question", topic=topic)
    elif r < 0.81:
        first = _pick(rng, SOLD, lang, "sold")
    elif r < 0.86:
        first = _pick(rng, DONE, lang, "done_elsewhere")
    elif r < 0.91:
        first = _pick(rng, OPTOUT, lang, "optout")
    else:
        first = _pick(rng, UNCLEAR, lang, "unclear")
    second = _pick(rng, ACCEPT, lang, "accept") if rng.random() < 0.7 else _counter(rng, lang)
    if first.intent == "counter":
        second = _pick(rng, ACCEPT, lang, "accept")
    return Owner(answers_first, rng.random() < 0.3, rng.choice([0, 0, 1, 1, 2]), first, second, rng.random() < 0.9)
