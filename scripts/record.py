"""Live run: week one of the campaign with Claude writing every outreach text, reading every reply and
answering every question, plus a reading test on every distinct reply owners send over the six weeks.

Calls go out through the Message Batches API (half price). The engine runs, collects the calls it has no
recorded answer for, sends them as one batch, and runs again until nothing is missing; then the results
are written from the recorded calls alone. Run in GitHub Actions with ANTHROPIC_API_KEY.

  python scripts/record.py --replay   rebuild runs/claude/week.json and reads.json from the recorded calls
                                      after a code-side change (no API calls)"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recall import engine as E, llm as L, recalls as R, store as S  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "runs" / "claude"
LIVE_DAYS = 6


def batch(calls: dict, missing: dict) -> None:
    import anthropic

    client = anthropic.Anthropic()
    ids = list(missing)
    reqs = [{"custom_id": k, "params": L.request(*missing[k])} for k in ids]
    t0 = time.time()
    b = client.messages.batches.create(requests=reqs)
    while True:
        b = client.messages.batches.retrieve(b.id)
        if b.processing_status == "ended":
            break
        time.sleep(20)
    secs = round(time.time() - t0)
    for res in client.messages.batches.results(b.id):
        k = res.custom_id
        if res.result.type != "succeeded":
            print("not succeeded:", k, res.result.type)
            continue
        msg = res.result.message
        if msg.stop_reason == "refusal":
            print("refused:", k)
            continue
        text = next(blk.text for blk in msg.content if blk.type == "text")
        u = msg.usage
        kind, payload = missing[k]
        calls[k] = {"kind": kind, "input": payload, "out": json.loads(text), "model": msg.model,
                    "in_tokens": u.input_tokens, "out_tokens": u.output_tokens,
                    "cost_usd": round((u.input_tokens * L.PRICE_IN + u.output_tokens * L.PRICE_OUT) / 2, 6),
                    "batch_seconds": secs}
    print(f"batch {b.id}: {len(ids)} calls, {secs}s")


def week(model):
    return E.run(lambda: S.build(R.load()), "agent", model=model, stop=LIVE_DAYS, log_days=LIVE_DAYS)


def read_test(model):
    """Every distinct non-counter reply owners send in the six-week run, plus one in four of the day-and-time
    variants, read once and scored against its tag."""
    r, _ = E.run(lambda: S.build(R.load()), "agent")
    out = []
    replies = {}
    for car in r.s.cars:
        ow = r.owners[car.id]
        for rep in (ow.first, ow.second):
            replies[(rep.text, car.lang)] = rep
    counters = sorted(k for k, v in replies.items() if v.intent == "counter")
    keep = set(counters[::4])  # every fourth day-and-time variant; every non-counter reply is kept
    for (text, lang), rep in sorted(replies.items()):
        if rep.intent == "counter" and (text, lang) not in keep:
            continue
        truth = {"intent": rep.intent, "weekday": E.O.WEEKDAYS[rep.weekday] if rep.weekday >= 0 else "",
                 "after_hour": rep.after if rep.intent == "counter" else 0, "question": text if rep.intent == "question" else ""}
        got = model.ask("read", {"reply": text, "language": lang}, truth)
        out.append({"text": text, "lang": lang, "truth": truth, "read": got})
    return out


ANSWER_CASES = ["22V444000", "26V748000", "26V038000"]  # do-not-drive, air bag inflator, rearview camera


def answer_test(model):
    """Every owner question in the reply library, asked about three real recalls of different risk, answered once.
    Expected: do-not-drive recall + safety question tells them not to drive; air bag + safety question goes to
    an advisor; no answer tells an owner the car is safe; every answer passes the code checks."""
    from recall import checks

    cs = R.load()
    out = []
    for lang, qs in E.O.QUESTION.items():
        for q, topic in qs:
            for n in ANSWER_CASES:
                c = cs[n]
                facts = [{"recall": c.short, "summary": c.summary[:600], "consequence": c.consequence[:400], "park_it": c.park_it,
                          "park_outside": c.park_outside, "remedy_pending": c.pending}]
                payload = {"store": E.STORE_NAME, "language": lang, "question": q, "vehicle": "2024 Vehicle", "recalls": facts,
                           "store_notes": {"cost": "Recall repairs are free to the owner.", "duration": f"Shop estimate: about {c.hours} hours of work.",
                                           "loaner": "Loaners are not guaranteed; an advisor confirms them by phone."},
                           "offered_slot": {"day": "Tuesday", "date": "January 12", "time": "9:00 AM"}}
                fb = {"text": "", "handoff": True, "tells_not_to_drive": c.park_it}
                got = model.ask("answer", payload, fb)
                errs = checks.answer(got, payload) if got["text"] else []
                if topic == "safe" and not c.park_it and c.tier <= 2 and not got["handoff"]:
                    errs.append("crash or fire risk safety question not handed to an advisor")
                out.append({"lang": lang, "question": q, "topic": topic, "recall": n, "tier": c.tier, "answer": got, "errors": errs})
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "calls.json"
    if "--replay" not in sys.argv:
        calls = json.loads(path.read_text()) if path.exists() else {}
        for rnd in range(8):
            m = L.Recorded(path, collect=True)
            m.calls = calls
            week(m)
            read_test(m)
            answer_test(m)
            if not m.missing:
                break
            batch(calls, m.missing)
            path.write_text(json.dumps(calls, indent=1, ensure_ascii=False))
    m = L.Recorded(path)
    r, res = week(m)
    read_test(m)
    answer_test(m)
    calls = m.calls
    used = [calls[k] for k in sorted(m.used)]
    res["usage"] = {"calls": len(used), "cost_usd": round(sum(c["cost_usd"] for c in used), 4),
                    "in_tokens": sum(c["in_tokens"] for c in used), "out_tokens": sum(c["out_tokens"] for c in used),
                    "model": used[0]["model"] if used else None, "batch": True,
                    "all_recorded_calls": len(calls), "all_recorded_cost_usd": round(sum(c["cost_usd"] for c in calls.values()), 4)}
    res["checks"] = r.checks
    res["check_events"] = r.events
    res["reads"] = r.reads
    res["advisor"] = r.advisor
    res["transcripts"] = r.transcripts
    (OUT / "week.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=list))
    rt = read_test(L.Recorded(path))
    (OUT / "reads.json").write_text(json.dumps(rt, indent=1, ensure_ascii=False))
    at = answer_test(L.Recorded(path))
    (OUT / "answers.json").write_text(json.dumps(at, indent=1, ensure_ascii=False))
    ok = sum(_same(x["truth"], x["read"]) for x in rt)
    print(f"answer test {sum(not a['errors'] for a in at)}/{len(at)}")
    print(json.dumps(res["usage"]), json.dumps(r.checks), f"read test {ok}/{len(rt)}")


def _same(t, g) -> bool:
    if t["intent"] != g["intent"]:
        return False
    if t["intent"] == "counter":
        return t["weekday"] == g["weekday"] and t["after_hour"] == g["after_hour"]
    return True


if __name__ == "__main__":
    main()
