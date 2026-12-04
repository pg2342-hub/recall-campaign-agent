"""Build docs/index.html from the six-week comparison (runs/sim.json), the recorded live week
(runs/claude/week.json, replayed here with no API calls) and the reading and answer tests.

  python scripts/build_demo.py           write docs/index.html
  python scripts/build_demo.py --check   fail if docs/index.html is out of date
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from recall import engine as E, llm as L, recalls as R, store as S  # noqa: E402
from recall.store import model_name as S_model  # noqa: E402
from record import LIVE_DAYS, _same  # noqa: E402


def payload() -> dict:
    cs = R.load()
    sim = json.loads((ROOT / "runs/sim.json").read_text())
    week = json.loads((ROOT / "runs/claude/week.json").read_text())
    r, _ = E.run(lambda: S.build(cs), "agent", model=L.Recorded(), stop=LIVE_DAYS, log_days=LIVE_DAYS)
    adv = {}
    for x in r.advisor:
        adv.setdefault(x["car"], x["why"])
    store = S.build(cs)
    owners = []
    for car in store.cars:
        if car.id not in r.transcripts:
            continue
        stt = r.st[car.id]
        camps = [cs[n] for n in car.open]
        owners.append({
            "id": car.id, "name": car.owner, "lang": car.lang, "vehicle": f"{car.year} {S_model(car.model)}",
            "tier": min(c.tier for c in camps),
            "recalls": ", ".join(sorted({c.short for c in camps})),
            "campaigns": [{"number": c.number, "component": c.component.split(":")[0].title() + ": " + c.short,
                           "tier": c.tier, "park_it": c.park_it, "pending": c.pending} for c in camps],
            "booked": stt["state"] == "booked", "fixed": bool(stt["fixed"]), "notice": stt["state"] == "notice",
            "advisor": car.id in adv, "why": adv.get(car.id), "es": car.lang == "es"})
    owners.sort(key=lambda o: (o["tier"], o["id"]))
    reads = json.loads((ROOT / "runs/claude/reads.json").read_text())
    for x in reads:
        x["ok"] = _same(x["truth"], x["read"])
    answers = json.loads((ROOT / "runs/claude/answers.json").read_text())
    fetched = json.loads((ROOT / "data/recalls.json").read_text())["fetched"]
    return {"sim": sim, "week": {**{k: week[k] for k in ("messages", "visits", "checks", "usage", "advisor")},
                                 "transcripts": r.transcripts},
            "owners": owners, "reads": reads, "answers": answers, "fetched": fetched,
            "model": week["usage"]["model"] or "Claude"}


def build() -> str:
    html = (ROOT / "docs/template.html").read_text()
    return html.replace("/*DATA*/null", json.dumps(payload(), ensure_ascii=False, separators=(",", ":"), default=list))


def main() -> None:
    html = build()
    out = ROOT / "docs/index.html"
    chrome = [sys.executable, str(ROOT / "scripts/demo_chrome.py")]
    if "--check" in sys.argv:
        tmp = ROOT / "docs/.check.html"
        tmp.write_text(html)
        subprocess.run(chrome + [str(tmp), "--repo", "recall-campaign-agent"], check=True, capture_output=True)
        same = tmp.read_text() == out.read_text()
        tmp.unlink()
        if not same:
            raise SystemExit("docs/index.html is out of date; run python scripts/build_demo.py")
        print("demo page up to date")
        return
    out.write_text(html)
    subprocess.run(chrome + [str(out), "--repo", "recall-campaign-agent"], check=True)
    print("wrote", out)


if __name__ == "__main__":
    main()
