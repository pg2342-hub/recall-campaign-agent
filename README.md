# Recall campaign agent

Demo page: https://pranavgudise.dev/recall-campaign-agent/

![ci](https://github.com/pg2342-hub/recall-campaign-agent/actions/workflows/ci.yml/badge.svg)

An outbound agent for a car dealer's service department. It finds every customer car with an open NHTSA recall, ranks the cars by what NHTSA says can go wrong, texts each owner in English or Spanish with a time the shop can actually keep, reads the replies, and books the visit. Recalls with no fix yet get a safety notice instead of an appointment.

## What is real and what is made up

- **Real:** 107 Toyota recall campaigns for model years 2016 to 2026 from the NHTSA recalls API (`scripts/fetch_recalls.py`, run in GitHub Actions), including the park-it, park-outside and over-the-air flags and the consequence and remedy text.
- **Made up:** the store, its 2,400 customer cars, which cars each recall covers, which owners already had the fix, recall bay hours (14 a day), labor hours by kind of fix, the parts shelf and shipments, and how owners reply (a fixed library of texts in `recall/owners.py`, each tagged with what it means).

## How it decides

| Step | Done by |
|---|---|
| Risk tier from the NHTSA record (do-not-drive or park-outside; fire, loss of drive power, steering, braking or control, air bag or restraint; the rest) | code |
| Which owners to text today, paced so expected bookings match free bay hours | code |
| Which time to offer (bay hours and a part on the shelf or on the next shipment for every open recall on the car) | code |
| Writing the text from the NHTSA record and the chosen slot | Claude, then code checks |
| Reading the reply (yes, another day and time, a question, sold, fixed elsewhere, stop, unclear) | Claude, then code checks |
| Answering a question from the recall record, or handing it to an advisor | Claude, then code checks |
| Booking, rebooking, and hand-offs to an advisor | code |

Every Claude output is checked in code (`recall/checks.py`): owner name, exact date and time, the word free, the do-not-drive or park-outside warning exactly when NHTSA gives one, no promised loaner or ride (a question about how long gets the shop's own labor estimate), no internal field names, the right language, and length. Any question about a loaner or rental goes to an advisor. A text that fails is replaced by the store's template.

## Results

`scripts/simulate.py` runs six weeks two ways on the same store and owners, with no model calls: the agent, and the usual blast (texts every owner on day 0 and day 5 with no other follow-up; books whoever answers into the first open time; like an advisor on the dealer system, books only recalls whose fix is released, but does not check parts). The agent sends more texts, and it books lower-risk recalls only after the high-risk ones, so by week 3 the blast has fixed more cars in total while the agent has fixed more brake, steering, fire and air bag recall cars. `runs/sim.json` has the numbers; the demo page shows them.

`scripts/record.py` runs week one live with Claude through the Message Batches API, plus a reading test on every distinct reply and an answer test on every owner question across three real recalls. Recorded calls are in `runs/claude/`, so the page, the tests and CI replay them with no API key.

## Run it

```
pip install -r requirements.txt
pytest -q
python scripts/simulate.py
python scripts/build_demo.py
```

Live run (needs `ANTHROPIC_API_KEY`): `python scripts/record.py`. After a code-only change, `python scripts/record.py --replay` rebuilds the outputs from the recorded calls.
