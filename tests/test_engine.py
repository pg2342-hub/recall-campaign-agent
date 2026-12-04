import json
from pathlib import Path

from recall import checks, engine as E, recalls as R, store as S

C = R.load()


def build():
    return S.build(C)


def test_tiers_from_nhtsa_fields():
    assert R.tier_of(True, False, "", "WHEELS") == 1
    assert R.tier_of(False, True, "", "ELECTRICAL") == 1
    assert R.tier_of(False, False, "A loss of drive power increases the risk of a crash.", "ENGINE") == 2
    assert R.tier_of(False, False, "may be overloaded, increasing the risk of a crash.", "EQUIPMENT:OTHER:LABELS") == 3


def test_agent_never_overbooks_or_books_without_parts():
    r, res = E.run(build, "agent")
    assert min(r.cal.left) >= -1e-9
    assert res["wasted_trips"] == 0 and res["incomplete_visits"] == 0
    for c, days in r.cal.res.items():
        p0, total = r.cal.cap(c, 0)
        assert len(days) <= total


def test_agent_reaches_crash_and_fire_cars_sooner():
    _, a = E.run(build, "agent")
    _, b = E.run(build, "baseline")
    assert a["by_tier"][2]["by_week"][2] > b["by_tier"][2]["by_week"][2]


def test_pending_remedy_gets_notice_not_booking():
    r, _ = E.run(build, "agent")
    for car in r.s.cars:
        st = r.st.get(car.id)
        if st and st["state"] == "booked":
            assert not any(C[n].pending for n in st["cs"])


def test_checks_catch_missing_do_not_drive():
    p = {"owner_first_name": "Ana", "language": "en", "recalls": [{"park_it": True, "park_outside": False}],
         "offered_slot": {"day": "Tuesday", "date": "January 12", "time": "9:00 AM"}}
    errs = checks.outreach("Hi Ana, free recall fix for your car on Tuesday, January 12 at 9:00 AM. - Service", p)
    assert "do-not-drive warning missing" in errs


def test_replay_matches_recording():
    week = Path(__file__).resolve().parents[1] / "runs" / "claude" / "week.json"
    if not week.exists():
        return
    from recall import llm as L
    r, res = E.run(build, "agent", model=L.Recorded(), stop=6, log_days=6)
    saved = json.loads(week.read_text())
    assert res["messages"] == saved["messages"] and res["visits"] == saved["visits"]
