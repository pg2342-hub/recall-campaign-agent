"""Fetch every NHTSA recall for the Toyota models a typical store services, model years 2016-2026.

Source: NHTSA recalls API (https://api.nhtsa.gov/recalls/recallsByVehicle), public, no key.
Writes data/recalls.json: one entry per (model, year) with the raw NHTSA records.
Runs in GitHub Actions (fetch.yml); the build reads only the saved file."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "recalls.json"
MODELS = {
    "CAMRY": range(2016, 2027), "COROLLA": range(2016, 2027), "RAV4": range(2016, 2027),
    "HIGHLANDER": range(2016, 2027), "TACOMA": range(2016, 2027), "TUNDRA": range(2016, 2027),
    "PRIUS": range(2016, 2027), "SIENNA": range(2016, 2027), "4RUNNER": range(2016, 2027),
    "COROLLA CROSS": range(2022, 2027), "VENZA": range(2021, 2025), "BZ4X": range(2023, 2027),
    "SEQUOIA": range(2016, 2027), "GRAND HIGHLANDER": range(2024, 2027), "C-HR": range(2018, 2023),
}
URL = "https://api.nhtsa.gov/recalls/recallsByVehicle?make=TOYOTA&model={m}&modelYear={y}"


def get(url: str) -> dict:
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "recall-campaign-agent (github.com/pg2342-hub)"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 400:  # NHTSA answers 400 when it has no such model-year
                print("no data:", url)
                return {"results": []}
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
        except Exception:  # noqa: BLE001
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(url)


def main() -> None:
    out = {"source": "https://api.nhtsa.gov/recalls/recallsByVehicle", "fetched": time.strftime("%Y-%m-%d"), "vehicles": []}
    for model, years in MODELS.items():
        for y in years:
            d = get(URL.format(m=urllib.parse.quote(model), y=y))
            out["vehicles"].append({"model": model, "year": y, "results": d.get("results", [])})
            time.sleep(0.3)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1))
    n = sum(len(v["results"]) for v in out["vehicles"])
    print(f"{len(out['vehicles'])} model-years, {n} recall records")


if __name__ == "__main__":
    main()
