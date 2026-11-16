Read `PROJECT_BRIEF.md` first: it is the spec, and its hard rules (§2) and "ask the owner" list (§15) are binding.

Working notes (facts learned while building, not in the brief):
- The NBA.com CDN schedule file (`cdn.nba.com/.../scheduleLeagueV2.json`) returns 403 to plain clients; use `nba_api` endpoints instead.
- nflverse numbers the 2026-11-15 slate as **Week 10** (`2026_10_*`), not Week 11.
- Rules live only in `prereg/prereg.yaml`. Run `uv run pytest` and `uv run ruff check .` before committing.
