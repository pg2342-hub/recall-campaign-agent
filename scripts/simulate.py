"""Six-week comparison with no model calls: the agent and the usual blast on the same store and owners.
Writes runs/sim.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recall import engine as E, recalls as R, store as S  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "runs" / "sim.json"


def main() -> None:
    cs = R.load()
    store = S.build(cs)
    open_cars = [c for c in store.cars if c.open]
    out = {"store": {"cars": len(store.cars), "cars_with_open_recall": len(open_cars),
                     "open_recalls": sum(len(c.open) for c in open_cars),
                     "campaigns": len({n for c in open_cars for n in c.open}),
                     "nhtsa_campaigns_loaded": len(cs),
                     "recall_hours_per_day": store.hours, "days": S.DAYS, "start": str(S.START),
                     "short_parts": sum(1 for v in store.restock.values() if v),
                     "pending_remedy": sorted({n for c in open_cars for n in c.open if cs[n].pending})}}
    for pol in ("agent", "baseline"):
        _, res = E.run(lambda: S.build(cs), pol)
        out[pol] = res
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps({p: out[p]["by_tier"] for p in ("agent", "baseline")}))


if __name__ == "__main__":
    main()
