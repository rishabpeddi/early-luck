Read `PROJECT_BRIEF.md` first: it is the spec, and its hard rules (§2) and "ask the owner" list (§15) are binding.

Working notes (facts learned while building, not in the brief):
- The NBA.com CDN schedule file (`cdn.nba.com/.../scheduleLeagueV2.json`) returns 403 to plain clients; use `nba_api` endpoints instead.
- nflverse numbers the 2026-11-15 slate as **Week 10** (`2026_10_*`), not Week 11.
- Live NBA PBP: the first action of the next period can be stamped *before* its "period start" marker, so
  next_action = earliest timeActual in the next period. Q1 break observed at 2m49s; halftime 15.5 min.
- The Odds API keeps finished games on `/events` for a while; NFL end-of-game uses `/scores` `completed`.
- Laptop: Modern Standby (S0ix). Closing the lid on battery suspends the collector and network for hours
  (2026-11-23: lid closed 3:08pm, frozen until 9:39pm). Long asyncio sleeps don't track wall time across it.
- Phase 3 look-ahead guard: a "pregame" quote must have captured_at < scheduled start. Two 2026-11-23 raw files
  tagged `pregame` (nba 0022600292, nfl 2026_11_CIN_WAS) were captured after tip; their state is corrected to missed.
- Rules live only in `prereg/prereg.yaml`. Run `uv run pytest` and `uv run ruff check .` before committing.
