# Early Luck

Do live NBA/NFL player-prop markets overreact to early-game performance? A pre-registered,
paper-trading-only market-efficiency study. Full spec: [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

**Status: Phase 1 passed (The Odds API, 2026-11-15). Phase 2 collector running on a free Google Cloud e2-micro since 2026-12-02.**

## Setup

```bash
uv sync
cp .env.example .env    # then add THE_ODDS_API_KEY
```

## Phase 1 commands

Run **during live games**:

```bash
uv run python scripts/verify_live_props.py            # NBA + NFL on The Odds API
uv run earlyluck verify -s nfl --polls 6              # one sport, more polls
uv run earlyluck verify --provider sportsgameodds     # backup provider (parser unverified)
```

Writes raw responses to `data/raw/` (gzipped, SHA-256 in a sidecar `.meta.json`), credit usage to
`data/logs/credit_log.jsonl`, a run summary to `reports/verification/`, and rebuilds
`reports/source_verification.md`.

Event mapping for a game night (the odds `/events` call is free):

```bash
uv run earlyluck map --date 2026-11-15
```

Writes `reports/mapping/{sport}_{date}.md` (with a manual-review list) and `data/derived/mapping_*.csv`.

## Phase 2: live collector

```bash
uv run earlyluck plan       # dry run: which games would be tracked now (no credits)
uv run earlyluck collect    # run the service; safe to stop and restart at any time
uv run earlyluck status     # heartbeat, credits, per-game progress
```

**Currently on the free tier (500 credits/month) until the Dec 15 gate:** 2 NBA games per night, picked
outcome-blind by lowest sha256(game ID); Q1 burst only, every 30 s; NFL pregame receiving-yards snapshot only.
That's ~7 credits per NBA game, ~41 games by Dec 15. Paid-plan values are in comments in `prereg/prereg.yaml`.

Paid-plan behaviour:

- **NBA:** pregame snapshot at T-15 min; live play-by-play every 10 s; odds every 15 s from the end of Q1
  until the first Q2 action (cap 3 min); at halftime, 15 s for 3 min then 60 s until the first Q3 action.
- **NFL:** pregame snapshot (receiving, rushing, passing yards); then receiving yards every 90 s until the
  provider marks the game completed. Halftime is reconstructed afterwards from nflverse.
- **Restarts:** per-game state lives in `data/state/games/`. A restart resumes, never repeats a step, and
  logs every gap (`missed_pregame`, `missed_checkpoint`, `burst_interrupted`, `inplay_resumed`).
- **Logs:** `data/logs/collector_log.jsonl` (events) and `credit_log.jsonl` (every call's cost).
- **Alerts:** always logged. Set `NTFY_TOPIC` in `.env` to also get phone pushes via ntfy.sh.
- **Budget:** alerts at 70% / 90% of the plan's credits; refuses odds calls above 98%.
- **Deploy (Windows laptop, retired 2026-12-02):** `deploy\install_autostart.ps1` registers a Task Scheduler task that
  starts the collector hidden at every login and restarts it after crashes (`deploy\start_collector.ps1`,
  output in `data\logs\service_out.log`). Undo with `deploy\uninstall_autostart.ps1`. Only one collector can
  run at a time (lock file), and it asks Windows not to idle-sleep while running. Closing the lid still sleeps.
- **Deploy (Linux server, current):** on a fresh Ubuntu VM run
  `bash <(curl -fsSL https://raw.githubusercontent.com/rishabpeddi/early-luck/main/deploy/setup_server.sh)`.
  It installs uv, clones the repo, asks for the API key, runs the tests and installs a systemd service.

## Credit cost of one default `verify` run (The Odds API)

1 `/scores` call per sport + 4 polls × up to 2 live events × 1 market, so about **18 credits** for
NBA + NFL. The free tier has 500 credits. The real cost of every call is logged from `x-requests-last`.

## Tests

```bash
uv run pytest
uv run ruff check .
```
