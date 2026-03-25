# Test Context

_Last updated: 2026-03-25_

## Role

Protect the MVP with a growing regression harness grounded in real repo data.

## Current harness state

### Real-data fixture harness exists
Fixtures:
- `aqa_phy_74081_jun22`
- `aqa_phy_74081_nov21`
- `edexcel_maths_1ma1_1f_2022`

### Current tests in place
- `tests/integration/test_regression_fixture_manifest.py`
- `tests/integration/test_regression_extraction_contracts.py`
- `tests/integration/test_regression_db_idempotency.py`
- `tests/test_markscheme_ingestion_agent.py`

## Current green checks
- manifest and fixture path resolution
- extraction artifact contract checks against real extracted outputs
- DB-backed exam/question/image/table idempotency checks
- placeholder creation helper behavior
- placeholder upgrade-in-place behavior at persistence layer

## Important rule
Use real artifacts already present in repo whenever possible.
Do not invent synthetic fixture data unless truly necessary.

## Current next testing priorities
1. add downstream placeholder exclusion checks
2. add answer/mark-scheme idempotency checks
3. extend placeholder-policy tests beyond helper level where practical
4. keep fixture expectations aligned with actual artifact shape, not guessed schema

## Constraints
- avoid giant brittle snapshots
- prefer stable contracts, counts, ranges, and invariants
- tests should expose real behavior, not just satisfy theory
