"""Six weeks of a recall campaign at one store, run two ways on the same cars and the same owners.

agent:    ranks cars by NHTSA risk, offers each owner a specific slot only when the bay hours and the part are
          both there, holds it for 3 days, reads replies, answers questions, and sends a safety notice (no
          booking) when NHTSA lists no fix yet.
baseline: the usual blast. Every owner with an open recall gets "please call us to schedule" on day one and
          a reminder a week later; whoever calls gets the first day with bay hours, with no check on parts.

Owners behave the same under both (owners.py). Code decides every slot; Claude only writes and reads text."""

from __future__ import annotations

import statistics
import re
import zlib
from collections import defaultdict

from . import checks, llm as L, owners as O
from .store import SLOTS, Store

FOLLOWUP = 3  # days before an unanswered offer gets one follow-up
WINDOW = 7  # how far ahead the agent offers slots, except for tier 1 cars
REPLY_RATE = 0.55  # share of offers the agent expects to turn into bookings, used to pace outreach
STORE_NAME = "Harbor Toyota"
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


LOANER = re.compile(r"loaner|rental|courtesy|pr[eé]stamo|cortes[ií]a|reemplazo", re.I)


def first_name(owner: str) -> str:
    return owner.split()[0]


class Calendar:
    def __init__(self, store: Store, days: int):
        self.left = [store.hours] * days
        self.days = days
        self.store = store
        self.res: dict = defaultdict(list)  # campaign -> days reserved (agent only)
        self.shelf = dict(store.parts)  # physical units (baseline)

    def cap(self, c: str, day: int) -> tuple[int, int]:
        """(units usable before the restock day, units in total)."""
        p0 = self.store.parts.get(c, 0)
        rs = self.store.restock.get(c)
        return p0, p0 + (rs[1] if rs else 0)

    def reservable(self, c: str, day: int) -> bool:
        p0, total = self.cap(c, day)
        rs = self.store.restock.get(c)
        days = self.res[c]
        if len(days) + 1 > total:
            return False
        if rs and day < rs[0]:
            return sum(d < rs[0] for d in days) + 1 <= p0
        if not rs:
            return len(days) + 1 <= p0
        return True

    def find(self, cars_c: list, hours: float, start: int, end: int, weekday: int = -1, after: int = 0,
             parts: bool = True):
        for d in range(max(0, start), min(self.days, end)):
            if weekday >= 0 and self.store.day(d).weekday() != weekday:
                continue
            if self.left[d] + 1e-9 < hours:
                continue
            if parts and not all(self.reservable(c, d) for c in cars_c):
                continue
            slot = next((i for i, s in enumerate(SLOTS) if _hour(s) >= after), None)
            if slot is None:
                continue
            return d, slot
        return None

    def hold(self, cs, hours, d):
        self.left[d] -= hours
        for c in cs:
            self.res[c].append(d)

    def release(self, cs, hours, d):
        self.left[d] += hours
        for c in cs:
            self.res[c].remove(d)


def _hour(s: str) -> float:
    t, ap = s.split()
    h, m = map(int, t.split(":"))
    if ap == "PM" and h != 12:
        h += 12
    return h + m / 60


class Run:
    def __init__(self, store: Store, policy: str, model=None, days: int = 36, log_days: int = 0, stop: int | None = None):
        self.s = store
        self.policy = policy
        self.llm = model or L.Oracle()
        self.days = days
        self.stop = stop or days  # run only the first `stop` days; the calendar still covers all `days`
        self.cal = Calendar(store, days)
        self.log_days = log_days  # keep full transcripts for cars first contacted before this day
        self.st: dict = {}
        self.inbox: dict = defaultdict(list)  # day -> [(car_id, Reply, round)]
        self.msgs = 0
        self.events: list = []
        self.checks = {"outreach": [0, 0], "answer": [0, 0], "read": [0, 0]}  # [checked, failed]
        self.reads: list = []  # (truth, read) in the live week
        self.advisor: list = []
        self.visits = []  # (day, car, fixed, unfixed)
        self.transcripts: dict = defaultdict(list)

    # ----- helpers
    def camp(self, n):
        return self.s.campaigns[n]

    def fixable(self, car):
        return [n for n in car.open if not self.camp(n).pending]

    def tier(self, car):
        return min((self.camp(n).tier for n in car.open), default=9)

    def hours(self, cs):
        return round(sum(self.camp(n).hours for n in cs), 2)

    def log(self, car, day, who, text):
        if car.id in self.logged:
            self.transcripts[car.id].append({"day": day, "who": who, "text": text})

    def facts(self, car, cs):
        return [{"recall": self.camp(n).short, "summary": self.camp(n).summary[:600],
                 "consequence": self.camp(n).consequence[:400], "park_it": self.camp(n).park_it,
                 "park_outside": self.camp(n).park_outside, "remedy_pending": self.camp(n).pending} for n in cs]

    # ----- the agent's texts
    def send_offer(self, car, d, slot_day, slot, cs, kind="offer"):
        slot_txt = self.slot_words(slot_day, slot, car.lang)
        fallback_txt = (f"Hi {first_name(car.owner)}, your {car.year} {car.model.title()} has an open safety recall "
                        f"({', '.join(self.camp(n).short for n in cs)}). The repair is free. We have "
                        f"{slot_txt['day']}, {slot_txt['date']} at {slot_txt['time']} for you for 3 days. "
                        f"Reply YES or suggest another day and time. - Service, {STORE_NAME}")
        if any(self.camp(n).park_it for n in cs):
            fallback_txt = fallback_txt.replace("The repair is free.", "NHTSA advises not to drive it until it is fixed; we can arrange a tow. The repair is free.")
        if car.lang == "es":
            fallback_txt = (f"Hola {first_name(car.owner)}, su {car.model.title()} {car.year} tiene un llamado de seguridad abierto. "
                            + ("NHTSA indica no manejarlo hasta repararlo; podemos enviar una grúa. " if any(self.camp(n).park_it for n in cs) else "")
                            + f"La reparación es gratis. Tenemos el {slot_txt['day']} {slot_txt['date']} a las {slot_txt['time']}. "
                            f"Responda SÍ o díganos otro día. - Servicio, {STORE_NAME}")
        payload = {"prompt": L.OUTREACH_VERSION, "store": STORE_NAME, "kind": kind, "owner_first_name": first_name(car.owner), "language": car.lang,
                   "vehicle": f"{car.year} {car.model.title()}", "recalls": self.facts(car, cs), "offered_slot": slot_txt}
        out = self.llm.ask("outreach", payload, {"text": fallback_txt})
        text = out["text"]
        if self.llm.live:
            self.checks["outreach"][0] += 1
            errs = checks.outreach(text, payload)
            if errs:
                self.checks["outreach"][1] += 1
                self.events.append({"day": d, "car": car.id, "check": "outreach", "errors": errs, "text": text})
                text = fallback_txt
        self.msgs += 1
        self.log(car, d, "store", text)

    def send_notice(self, car, d, cs):
        fallback = (f"Hi {first_name(car.owner)}, your {car.year} {car.model.title()} has an open safety recall "
                    f"({', '.join(self.camp(n).short for n in cs)}). The fix is not available yet; we will text you "
                    f"as soon as parts arrive. The repair will be free. - Service, {STORE_NAME}")
        if car.lang == "es":
            fallback = (f"Hola {first_name(car.owner)}, su {car.model.title()} {car.year} tiene un llamado de seguridad abierto. "
                        f"La reparación aún no está disponible; le escribiremos cuando lleguen las piezas. Será gratis. - Servicio, {STORE_NAME}")
        payload = {"prompt": L.OUTREACH_VERSION, "store": STORE_NAME, "kind": "notice", "owner_first_name": first_name(car.owner), "language": car.lang,
                   "vehicle": f"{car.year} {car.model.title()}", "recalls": self.facts(car, cs), "offered_slot": None}
        out = self.llm.ask("outreach", payload, {"text": fallback})
        text = out["text"]
        if self.llm.live:
            self.checks["outreach"][0] += 1
            errs = checks.outreach(text, payload)
            if errs:
                self.checks["outreach"][1] += 1
                self.events.append({"day": d, "car": car.id, "check": "notice", "errors": errs, "text": text})
                text = fallback
        self.msgs += 1
        self.log(car, d, "store", text)

    def read(self, car, d, reply: O.Reply):
        truth = {"intent": reply.intent, "weekday": O.WEEKDAYS[reply.weekday] if reply.weekday >= 0 else "",
                 "after_hour": reply.after if reply.intent == "counter" else 0, "question": reply.text if reply.intent == "question" else ""}
        out = self.llm.ask("read", {"reply": reply.text, "language": car.lang}, truth)
        if self.llm.live:
            self.checks["read"][0] += 1
            errs = checks.read(out)
            if errs:
                self.checks["read"][1] += 1
                self.events.append({"day": d, "car": car.id, "check": "read", "errors": errs})
                out = {"intent": "unclear", "weekday": "", "after_hour": 0, "question": ""}
            self.reads.append({"car": car.id, "text": reply.text, "truth": truth, "read": out})
        return out

    def answer(self, car, d, question, cs, slot_txt):
        c = [self.camp(n) for n in cs]
        topic_fallback = {"text": f"Good question. A service advisor will call you today. Does the time we offered still work? - Service, {STORE_NAME}",
                          "handoff": True, "tells_not_to_drive": any(x.park_it for x in c)}
        notes = {"cost": "Recall repairs are free to the owner.", "duration": f"Shop estimate: about {self.hours(cs)} hours of work.",
                 "loaner": "Loaners are not guaranteed; an advisor confirms them by phone."}
        payload = {"store": STORE_NAME, "language": car.lang, "question": question, "vehicle": f"{car.year} {car.model.title()}",
                   "recalls": self.facts(car, cs), "store_notes": notes, "offered_slot": self.slot_words(self.st[car.id]["slot_day"], self.st[car.id]["slot"], car.lang)}
        out = self.llm.ask("answer", payload, topic_fallback)
        if self.llm.live:
            self.checks["answer"][0] += 1
            errs = checks.answer(out, payload)
            if errs:
                self.checks["answer"][1] += 1
                self.events.append({"day": d, "car": car.id, "check": "answer", "errors": errs, "text": out.get("text")})
                out = topic_fallback
        if LOANER.search(question):
            out = {**out, "handoff": True}  # loaners depend on the store and Toyota's rental authorization; a person confirms
        self.msgs += 1
        self.log(car, d, "store", out["text"])
        if out.get("handoff"):
            self.advisor.append({"day": d, "car": car.id, "why": "question: " + question})
        return out

    # ----- main loop
    def run(self) -> dict:
        self.owners = {c.id: O.draw(c.id, c.lang, self.tier(c)) for c in self.s.cars}
        self.logged = set()
        for car in self.s.cars:
            if car.open:
                self.st[car.id] = {"state": "new", "followed": False, "fixed_day": None, "fixed": []}
        cars = {c.id: c for c in self.s.cars}
        for d in range(self.stop):
            for cid, reply, rnd in sorted(self.inbox.pop(d, []), key=lambda x: x[0]):
                (self.on_reply if self.policy == "agent" else self.b_on_reply)(cars[cid], d, reply, rnd)
            (self.agent_day if self.policy == "agent" else self.base_day)(d, cars)
            self.visit_day(d, cars)
        return self.result(cars)

    # agent
    def agent_day(self, d, cars):
        for cid, s in self.st.items():
            if s["state"] == "offered" and s["sent"] + FOLLOWUP <= d and not s.get("talking"):
                if not s["followed"]:
                    s.update(state="new", followed=True)
                else:
                    s["state"] = "no_answer"
                    if self.tier(cars[cid]) == 1:
                        self.advisor.append({"day": d, "car": cid, "why": "do-not-drive recall, no answer to two texts: call"})
        free = sum(self.cal.left[d + 1:d + 1 + WINDOW])
        pending = sum(REPLY_RATE * s["h"] for s in self.st.values() if s["state"] == "offered")
        order = sorted((c for c in self.s.cars if c.id in self.st and self.st[c.id]["state"] == "new"),
                       key=lambda c: (self.tier(c), self.st[c.id]["followed"], -len(self.fixable(c)), c.id))
        for car in order:
            s = self.st[car.id]
            fx = self.fixable(car)
            if not fx:
                if d < self.log_days:
                    self.logged.add(car.id)
                self.send_notice(car, d, car.open)
                s["state"] = "notice"
                continue
            if self.tier(car) > 1 and pending >= free:
                continue
            h = self.hours(fx)
            end = self.days if self.tier(car) == 1 else d + 1 + WINDOW
            found = self.cal.find(fx, h, d + 1, end)
            if not found:
                continue
            if d < self.log_days:
                self.logged.add(car.id)
            sd, slot = found
            s.update(state="offered", cs=fx, h=h, slot_day=sd, slot=slot, sent=d)
            pending += REPLY_RATE * h
            self.send_offer(car, d, sd, slot, fx, "followup" if s["followed"] else "offer")
            ow = self.owners[car.id]
            if ow.answers_followup if s["followed"] else ow.answers_first:
                self.inbox[d + 1 + ow.delay].append((car.id, ow.first, 1))

    def slot_words(self, day, slot, lang):
        date = self.s.day(day)
        if lang == "es":
            return {"day": DIAS[date.weekday()], "date": f"{date.day} de {MESES[date.month - 1]}", "time": SLOTS[slot]}
        return {"day": date.strftime("%A"), "date": date.strftime("%B %-d"), "time": SLOTS[slot]}

    def slot_txt(self, s):
        date = self.s.day(s["slot_day"])
        return {"day": date.strftime("%A"), "date": date.strftime("%B %-d"), "time": SLOTS[s["slot"]]}

    def book(self, car, d, s, weekday=-1, after=0):
        """Book the offered slot if it is still open, else the nearest one that fits (and the asked-for day, if any)."""
        end = self.days
        if weekday < 0 and self.cal.left[s["slot_day"]] + 1e-9 >= s["h"] and all(self.cal.reservable(c, s["slot_day"]) for c in s["cs"]) and s["slot_day"] > d:
            found = (s["slot_day"], s["slot"])
        else:
            found = (self.cal.find(s["cs"], s["h"], d + 1, end, weekday=weekday, after=after)
                     or (self.cal.find(s["cs"], s["h"], d + 1, end, weekday=weekday) if weekday >= 0 else None)
                     or self.cal.find(s["cs"], s["h"], d + 1, end))
        if not found:
            self.advisor.append({"day": d, "car": car.id, "why": "no open hours left in the campaign window"})
            s["state"] = "advisor"
            return
        moved = found != (s["slot_day"], s["slot"])
        s["slot_day"], s["slot"] = found
        self.cal.hold(s["cs"], s["h"], s["slot_day"])
        s["state"] = "booked"
        t = self.slot_words(s["slot_day"], s["slot"], car.lang)
        self.msgs += 1
        if car.lang == "es":
            msg = (f"Listo, {first_name(car.owner)}: su cita es el {t['day']} {t['date']} a las {t['time']}." +
                   (" Era la hora libre más cercana." if moved and weekday < 0 else "") + f" Responda si necesita cambiarla. - Servicio, {STORE_NAME}")
        else:
            msg = (f"You're booked, {first_name(car.owner)}: {t['day']}, {t['date']} at {t['time']}." +
                   (" That was the closest open time." if moved and weekday < 0 else "") + f" Reply if you need to change it. - Service, {STORE_NAME}")
        self.log(car, d, "store", msg)

    def on_reply(self, car, d, reply, rnd):
        s = self.st[car.id]
        if s["state"] != "offered":
            return
        self.log(car, d, "owner", reply.text)
        s["talking"] = True
        r = self.read(car, d, reply)
        ow = self.owners[car.id]
        intent = r["intent"]
        if intent == "counter" and not r["weekday"]:
            intent = "unclear"
        if intent in ("question", "unclear") and rnd >= 3:
            self.advisor.append({"day": d, "car": car.id, "why": "three replies without a booking"})
            s["state"] = "advisor"
            return
        if intent == "accept":
            self.book(car, d, s)
        elif intent == "counter":
            self.book(car, d, s, O.WEEKDAYS.index(r["weekday"]), r["after_hour"])
        elif intent == "question":
            self.answer(car, d, r.get("question") or reply.text, s["cs"], self.slot_txt(s))
            self.inbox[d + 1].append((car.id, ow.second, rnd + 1))
        elif intent in ("sold", "done_elsewhere"):
            s["state"] = intent
            self.advisor.append({"day": d, "car": car.id, "why": f"{intent}: update the record"})
        elif intent == "optout":
            s["state"] = "optout"
            self.log(car, d, "system", "Opted out; no more texts")
        else:
            self.msgs += 1
            self.log(car, d, "store", f"Le escribe el servicio de {STORE_NAME} sobre un llamado de seguridad gratis para su {car.model.title()}. Responda SÍ para la hora ofrecida, o díganos un mejor día." if car.lang == "es"
                     else f"This is {STORE_NAME} service about a free safety recall on your {car.model.title()}. Reply YES to take the time we offered, or tell us a better day.")
            self.inbox[d + 1].append((car.id, ow.second, rnd + 1))

    # baseline
    def base_day(self, d, cars):
        for n, rs in self.s.restock.items():
            if rs and rs[0] == d:
                self.cal.shelf[n] += rs[1]
        if d in (0, 5):
            for cid, s in self.st.items():
                if s["state"] != "new":
                    continue
                self.msgs += 1
                ow = self.owners[cid]
                if ow.answers_first if d == 0 else ow.answers_followup:
                    self.inbox[d + 1 + ow.delay].append((cid, ow.first, 1))
                    s["state"] = "called"
        for cid, s in self.st.items():
            if s["state"] == "rebook" and s["rebook_day"] == d:
                self.b_book(cars[cid], d, -1, 0)

    def b_book(self, car, d, wd, after):
        cs = self.fixable(car)  # the dealer system shows which fixes are released; interim-notice recalls are not booked
        s = self.st[car.id]
        if not cs:
            s["state"] = "notice"
            return
        h = self.hours(cs)
        found = self.cal.find(cs, h, d + 1, self.days, weekday=wd, after=after, parts=False) if wd >= 0 else None
        found = found or self.cal.find(cs, h, d + 1, self.days, parts=False)
        if not found:
            s["state"] = "waiting"
            return
        s.update(state="booked", cs=cs, h=h, slot_day=found[0], slot=found[1])
        self.cal.left[found[0]] -= h

    def b_on_reply(self, car, d, reply, rnd):
        s = self.st[car.id]
        if reply.intent in ("sold", "done_elsewhere", "optout"):
            s["state"] = reply.intent
            return
        if reply.intent == "unclear" and rnd == 1:
            self.inbox[d + 1].append((car.id, self.owners[car.id].second, 2))
            return
        if reply.intent == "counter":
            self.b_book(car, d, reply.weekday, reply.after)
        else:
            self.b_book(car, d, -1, 0)

    # visits (both)
    def visit_day(self, d, cars):
        for cid, s in self.st.items():
            if s["state"] != "booked" or s["slot_day"] != d:
                continue
            car = cars[cid]
            ow = self.owners[cid]
            if not ow.shows:
                s["state"] = "no_show"
                if self.policy == "agent":
                    for n in s["cs"]:
                        self.cal.res[n].remove(d)
                continue
            fixed, unfixed = [], []
            for n in s["cs"]:
                c = self.camp(n)
                if self.policy == "agent":
                    fixed.append(n)
                elif c.pending or self.cal.shelf.get(n, 0) <= 0:
                    unfixed.append(n)
                else:
                    self.cal.shelf[n] -= 1
                    fixed.append(n)
            if self.policy == "baseline":
                self.cal.left[d] += sum(self.camp(n).hours for n in unfixed)  # no work done on those
            self.visits.append((d, cid, fixed, unfixed))
            s["fixed"] += fixed
            car_open = [n for n in car.open if n not in s["fixed"]]
            if fixed:
                s["fixed_day"] = d
            later = [n for n in unfixed if self.s.restock.get(n) and not self.camp(n).pending]
            if later and self.policy == "baseline" and zlib.crc32(cid.encode()) % 10 < 6:  # 6 in 10 come back
                s["state"] = "rebook"
                s["rebook_day"] = max(d + 1, self.s.restock[later[0]][0])
                car.open = car_open
            else:
                s["state"] = "visited"
                car.open = car_open

    # ----- results
    def result(self, cars) -> dict:
        per = {}
        for t in (1, 2, 3):
            ids = [cid for cid, s in self.st.items() if self.orig_tier(cid) == t and self.orig_fixable[cid]]
            done = [cid for cid in ids if set(self.orig_fixable[cid]) <= set(self.st[cid]["fixed"])]
            days = [self.st[cid]["fixed_day"] + 1 for cid in done]
            per[t] = {"cars": len(ids), "fixed": len(done), "median_day": statistics.median(days) if days else None,
                      "by_week": [sum(x <= 6 * (w + 1) for x in days) for w in range(self.days // 6)]}
        incomplete = [v for v in self.visits if v[3]]
        wasted = [v for v in self.visits if not v[2]]
        return {
            "policy": self.policy, "days": self.days, "by_tier": per,
            "repairs": sum(len(s["fixed"]) for s in self.st.values()),
            "visits": len(self.visits), "incomplete_visits": len(incomplete), "wasted_trips": len(wasted),
            "messages": self.msgs, "advisor_tasks": len(self.advisor),
            "hours_used": round(sum(self.s.hours - x for x in self.cal.left), 1), "hours_capacity": round(self.s.hours * self.days, 1),
            "states": dict(sorted(_count(s["state"] for s in self.st.values()).items())),
        }

    def orig_tier(self, cid):
        return self._tier0[cid]


def _count(it):
    out = defaultdict(int)
    for x in it:
        out[x] += 1
    return out


def run(store_builder, policy, model=None, days=36, log_days=0, stop=None):
    store = store_builder()
    r = Run(store, policy, model, days, log_days, stop)
    r.orig_fixable = {c.id: [n for n in c.open if not store.campaigns[n].pending] for c in store.cars if c.open}
    r._tier0 = {c.id: min((store.campaigns[n].tier for n in c.open), default=9) for c in store.cars if c.open}
    return r, r.run()
