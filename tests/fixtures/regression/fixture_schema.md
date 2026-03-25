# Fixture Schema

Each fixture directory contains:
- `fixture.yaml` — metadata, source paths, artifact paths, coverage flags
- `expected_metrics.json` — stable metric expectations
- `expected_links.json` — must-have refs/links where applicable
- `expected_reviews.json` — expected review types/bounds
- `expected_db_invariants.json` — single-run/rerun row invariants for DB tests when applicable
