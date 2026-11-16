# PROJECT BRIEF — "Early Luck": Do Live Player-Prop Markets Overreact?

> **How to use this file:** paste it as the opening prompt for your coding agent, or save it as `CLAUDE.md` / `PROJECT_BRIEF.md` at the repo root so every session reads it.

---

## 0. Your role

You are a senior software + data engineer building a **reproducible, pre-registered market-efficiency study**. Correctness, auditability, and honest measurement matter more than speed or cleverness. When a rule in this brief is ambiguous, **stop and ask** — do not pick an interpretation that silently changes the study.

---

## 1. Objective (one sentence)

Test whether **live NBA and NFL player-prop betting markets overreact to early-game performance**, using self-collected, timestamp-validated live quotes, a frozen projection model, and a pre-registered statistical test whose conclusion is reportable whether the answer is "overreaction," "efficient," or "inconclusive."

### Primary and secondary questions
| ID | Sport | Checkpoint | Prop | Hypothesis |
|---|---|---|---|---|
| **H1-NBA (primary)** | NBA | End of Q1 | Points | Market overreacts to Q1 **shooting-efficiency** surprise (negative coefficient c₃) |
| H2-NBA | NBA | End of Q1 | Points | Market misprices **minutes** surprise (foul trouble, blowouts) |
| H3-NBA (exploratory) | NBA | End of Q1 | Points | Overreaction differs by sportsbook |
| **H1-NFL (replication)** | NFL | Halftime | Receiving yards | Market overreacts to first-half yards from **explosive plays** (≥ 25 yd) |
| Secondary | NBA | Halftime | Points | Same as H1-NBA at halftime, analyzed separately (never pooled) |
| Secondary | NFL | Halftime | Rushing / passing yards | Same as H1-NFL |

**NFL timing:** the current NFL season is a **pilot + feasibility run**. The confirmatory NFL test is the **2027 season**, pre-registered before Week 1.

---

## 2. Non-goals and hard rules

- **No real-money betting, no bet placement, no sportsbook account automation.** This is a research and paper-trading project only. The owner is under 21; betting is 21+ in Illinois.
- **No scraping sportsbooks directly.** Use licensed odds APIs only, within their terms and rate limits.
- **Do not redistribute raw odds** if the provider's terms forbid it. Publish code, hashes, schema, and derived aggregates instead.
- **Never modify raw data.** Raw API responses are append-only.
- **Never change a pre-registered rule after the tag** without a logged, justified changelog entry (see §10).
- **Never select quotes, books, timestamps, or players by hand.** All selection is rule-based SQL.
- **Never look at evaluation-window outcomes** before the one-time final run.
- Secrets (API keys) come from environment variables or a `.env` file that is gitignored. Never commit them.
- All timestamps stored in **UTC**. Machine clock synced via NTP.

---

## 3. Phases and acceptance criteria

Build in this order. **Do not start a phase until the previous one meets its acceptance criteria.** Phase 1 is time-critical: NBA and NFL games are happening now, and missed games are unrecoverable.

### Phase 1 — Data-source verification (Evening 1, highest priority)
- [ ] One-shot script `scripts/verify_live_props.py` that, during a live game, calls the odds API and saves raw responses for player props (NBA `player_points`; NFL `player_reception_yds`).
- [ ] Confirms: (a) props are returned **during** live play, not only pregame; (b) each bookmaker/market has a **source timestamp** (`last_update` / `lastUpdatedAt`) that changes during live play; (c) both over and under prices exist.
- [ ] Logs credits/request cost per call.
- [ ] Event-ID mapping: NBA game IDs ↔ odds-API event IDs; NFL game IDs (nflverse `game_id`) ↔ odds-API event IDs. Mapping must be deterministic (teams + date + tip/kickoff time) with a manual-review report for any non-match.
- **Acceptance:** a short `reports/source_verification.md` stating pass/fail for (a)–(c) per provider. **If a provider fails, switch providers before building anything else.**
- Provider order to evaluate: **The Odds API** (primary candidate), **SportsGameOdds** (backup — verify refresh interval on the affordable tier; slower than ~60 s fails the gate).

### Phase 2 — Live collector (Evenings 2–4)
- [ ] Nightly scheduler (NBA) and Sunday/Monday/Thursday scheduler (NFL).
- [ ] NBA: per-game watcher polls the NBA live play-by-play feed (via `nba_api` live endpoints) every 10 s; detects **period end** actions; triggers quote bursts.
- [ ] NFL: **no live game-state feed required.** Poll props every 60–120 s for the whole game window. Halftime boundaries and player state are reconstructed after the game from nflverse play-by-play (`time_of_day` wall-clock field — verify it is populated for current-season games).
- [ ] Pregame snapshot at T-15 min before tip/kickoff for every game (needed for the prior).
- [ ] Parallel polling (NFL Sunday has ~10 concurrent games). Respect rate limits with token-bucket limiting + exponential backoff + jitter.
- [ ] Raw responses saved gzipped with SHA-256, `captured_at`, request params, and credit cost.
- [ ] Crash-safe and idempotent: on restart, resume and log the gap; never silently skip.
- [ ] Credit budget tracker with alert at 70% / 90% of monthly allowance.
- [ ] Health monitoring: heartbeat file + alert (email or push) if no successful poll in 5 min during a game window.
- [ ] Deployment: always-on machine (small VPS recommended over laptop), managed by `systemd` or equivalent with auto-restart.
- **Acceptance:** runs unattended for 3 consecutive game nights with ≥ 95% uptime during game windows, verified by `collector_log`.

### Phase 3 — Storage, selection, settlement (parallel with Phase 2 nights)
- [ ] DuckDB warehouse rebuilt entirely from raw files (`make build`).
- [ ] Quote-selection SQL with reason codes (§6).
- [ ] Postgame settlement job: NBA box scores via `nba_api`; NFL via nflverse.
- **Acceptance:** `make build` from an empty warehouse reproduces identical tables (row counts + checksums).

### Phase 4 — Feasibility gate (decision date: **2026-12-15** for NBA)
- [ ] `make gate` produces `reports/gate.md` with the metrics in §7.
- **Acceptance:** owner reviews and records PASS → proceed to Phase 5 or FAIL → fallback (§12).

### Phase 5 — Models (frozen before the evaluation window)
- [ ] Pregame expectation functions (§8.1), fit on historical seasons only.
- [ ] Surprise decomposition (§8.2).
- [ ] Bayesian in-game projection model (§8.3), validated on a held-out historical season.
- [ ] Freeze: serialize model + parameters, hash them, record hashes in `prereg.yaml`.

### Phase 6 — Pre-registration and lock
- [ ] `prereg/prereg.yaml` + `prereg/PREREG.md` complete (§10).
- [ ] Simulation size check passes (§9.5).
- [ ] Power / MDE computed and written into PREREG.md (§9.6).
- [ ] `prereg tag` → git tag `prereg-nba-v1`, pushed to a public remote for a verifiable timestamp.
- **Acceptance:** any evaluation run refuses to execute if the config hash ≠ tagged hash.

### Phase 7 — Evaluation window and final run
- NBA evaluation window: from the tag date to **2027-03-31** (exact dates written into prereg before tagging).
- One-time `run --final`; reruns require `--reason`, logged permanently.

### Phase 8 — Reporting
- [ ] Calibration plots, coefficient tables with CIs, specification curve, missingness report, paper-trading results.
- [ ] Streamlit dashboard + README (question → answer → evidence → limits, ≤ 1 page).

---

## 4. Tech stack

| Concern | Choice |
|---|---|
| Language | Python 3.11+ |
| Storage | DuckDB + Parquet; raw JSON gzipped on disk |
| Transforms | Plain SQL files in run order (dbt-duckdb optional) |
| HTTP | `httpx` (async) with retry/backoff |
| Scheduling | APScheduler or asyncio tasks inside a single long-running service |
| CLI | Typer |
| Stats | statsmodels (logit, clustered SEs), numpy/scipy, PyMC or a hand-rolled conjugate model for the Bayesian projection |
| Testing | pytest + fixtures; hypothesis for property tests |
| Lint/format | ruff |
| CI | GitHub Actions: lint + tests on every push |
| Dashboard | Streamlit |
| Env | `uv` with a lockfile |

Reuse the **pre-registration lock pattern** from the owner's `copy-the-insiders` project (config hashing with line-ending normalization, git tag, refuse-on-mismatch, one-time final run, logged reruns).

---

## 5. Repository layout

```
early-luck/
├── PROJECT_BRIEF.md
├── prereg/
│   ├── prereg.yaml          # every rule; the code reads rules ONLY from here
│   └── PREREG.md            # human-readable rules, rationale, changelog
├── data/                    # gitignored
│   ├── raw/{provider}/{sport}/{date}/...json.gz   # immutable + .sha256
│   └── warehouse.duckdb
├── src/earlyluck/
│   ├── config.py            # load + hash prereg.yaml
│   ├── lock.py              # tag / verify / final-run guard
│   ├── sources/
│   │   ├── odds_base.py     # provider interface
│   │   ├── odds_theoddsapi.py
│   │   ├── odds_sportsgameodds.py
│   │   ├── nba_live.py      # live PBP + scoreboard
│   │   ├── nba_hist.py      # historical PBP/box for model fitting
│   │   └── nfl_nflverse.py
│   ├── collector/
│   │   ├── scheduler.py
│   │   ├── nba_watcher.py
│   │   ├── nfl_poller.py
│   │   ├── storage.py       # raw writer + checksums
│   │   ├── budget.py        # credit tracking
│   │   └── health.py        # heartbeat + alerts
│   ├── sql/                 # numbered models
│   ├── models/
│   │   ├── pregame_expectation.py
│   │   ├── surprise.py
│   │   └── projection.py
│   ├── analysis/
│   │   ├── devig.py
│   │   ├── efficiency_regression.py
│   │   ├── clustering.py    # two-way cluster SEs + cluster bootstrap
│   │   ├── spec_curve.py
│   │   ├── missingness.py
│   │   ├── size_simulation.py
│   │   ├── power.py
│   │   └── paper_trading.py
│   ├── reports/             # gate, data quality, results generators
│   └── cli.py
├── tests/
├── app/streamlit_app.py
├── scripts/verify_live_props.py
├── Makefile                 # collect | build | gate | fit | prereg-tag | final | report | reproduce
└── README.md
```

---

## 6. Data model and selection rules

### 6.1 Tables
```sql
games(game_id PK, sport, league_game_id, odds_event_id, season, date_local,
      home, away, start_scheduled_utc, start_actual_utc, mapping_status)

checkpoints(game_id, checkpoint ENUM('pregame','q1_end','half'),
            official_end_utc,      -- NBA: PBP period-end timeActual; NFL: last Q2 play time_of_day
            next_action_utc,       -- first action of next period
            home_score, away_score,
            PRIMARY KEY (game_id, checkpoint))

player_state(game_id, checkpoint, player_id, sport,
             -- NBA
             minutes, pts, fga, fgm, fg3a, fg3m, fta, ftm, fouls, on_court,
             -- NFL
             snaps, snap_share, targets, receptions, rec_yds, carries, rush_yds,
             dropbacks, pass_yds, longest_play_yds, explosive_yds)

quotes_raw(quote_id PK, game_id, player_id, book, market, line,
           over_price_american, under_price_american,
           source_ts_utc, captured_at_utc, raw_file, raw_sha256)

quotes_primary(game_id, checkpoint, player_id, market, line,
               p_over_devig_consensus, n_books, books_list,
               source_ts_min, source_ts_max,
               reason_code ENUM('ok','stale','post_action','suspended','missing'))

settlements(game_id, player_id, market, line, final_value, result ENUM('over','under','push','void'))

collector_log(ts_utc, sport, game_id, level, event, detail)
credit_log(ts_utc, provider, endpoint, cost, remaining)
```

### 6.2 Player-name ↔ ID resolution
Odds APIs identify players by name. Resolve to league player IDs using team + game roster + normalized name (accents, suffixes, nicknames). Every quote is either resolved with a method/confidence or logged unresolved with a reason. Produce a 100-row hand-audit sample.

### 6.3 Primary-quote selection (pre-registered; implemented in SQL only)
For each (game, checkpoint, player, market):
1. A book's quote is **eligible** iff
   `source_ts ≥ official_end + buffer` (primary buffer = **30 s**) **AND** `source_ts < next_action` **AND** both over and under prices present.
2. Take each book's **first** eligible quote.
3. Determine the **modal line** among eligible books; keep books at that line.
4. De-vig each book (§9.1); primary probability = **median** across those books.
5. Every player who had a pregame prop in that market gets a row. Non-`ok` rows get exactly one reason code:
   - `stale` — only quotes with `source_ts` before the buffer
   - `post_action` — only quotes at/after `next_action`
   - `suspended` — market existed pregame but no live quote after checkpoint
   - `missing` — never offered live
6. **Score against the same live line** that produced the probability.

### 6.4 Settlement rules
- Push (final value exactly equals the line) → excluded from regression, counted in reports.
- Player inactive / did not return → `void`; counted in missingness report.
- Overtime counts toward totals (verify each provider's settlement convention; document it).

---

## 7. Feasibility gate report (`make gate`)

| Metric | NBA pass threshold | NFL pilot (report only) |
|---|---|---|
| Games with ≥ 1 eligible checkpoint quote within 60 s of checkpoint | ≥ 80% | report |
| Quotes with a real, moving `source_ts` during live play | ~100% | report |
| Mean players per game with an eligible primary quote | ≥ 5 | report |
| Mean books per primary quote | ≥ 2 | report |
| Collector uptime during game windows | ≥ 95% | ≥ 95% |
| Reason-code distribution | report | report |
| Per-book lag histogram (source_ts − official_end) | report | report |
| Credits used vs. projected season budget | report | report |

---

## 8. Models

### 8.1 Pregame expectation (uses ONLY pre-game information)
- Convert pregame line + over/under prices to an implied mean for the stat, using a distribution family chosen on **historical development seasons only**:
  - NBA points: negative binomial, player-level dispersion with shrinkage toward position/role.
  - NFL yards: distribution with a point mass at 0 plus a continuous right-skewed component (e.g., hurdle gamma); choose and freeze on dev data.
- Expected checkpoint share: player's historical share of production/minutes/snaps occurring before the checkpoint (season-to-date as of pregame, shrunk toward prior seasons).
- Output per player-game: expected checkpoint minutes/snaps, expected volume, expected efficiency, and their expected SDs.

### 8.2 Surprise decomposition (standardized z-scores)
| Component | NBA | NFL |
|---|---|---|
| Minutes / opportunity | Q1 minutes − expected | snap share; targets/carries/dropbacks − expected |
| Volume | (FGA + 0.44·FTA)/min − expected | per-opportunity usage − expected |
| Efficiency | points per shot attempt − expected | yards per target/carry/attempt − expected; split **explosive (≥ 25 yd)** vs. non-explosive yards |
| Game script | score margin at checkpoint | score margin at halftime |

### 8.3 Bayesian in-game projection (for paper trading and model-vs-market calibration)
- Remaining production ≈ remaining minutes/opportunities × rate; rate posterior updates from pregame prior toward observed rate; remaining-minutes model includes foul trouble, score margin (blowout risk).
- Challenger: gradient-boosted model on the same features.
- Validate on a **held-out historical season**: calibration curve, Brier score, log loss.
- **Freeze** (serialize + hash) before the evaluation window. No retraining during the window.

---

## 9. Statistical analysis

### 9.1 De-vig
- Primary: multiplicative normalization. With decimal odds d_o, d_u: `p_over = (1/d_o) / (1/d_o + 1/d_u)`.
- Sensitivity: Shin method.

### 9.2 Primary efficiency regression
```
logit P(over) = a + b·logit(p_market) + c₁·minutes_z + c₂·volume_z + c₃·efficiency_z  [+ c₄·margin]
```
- Efficient market: b = 1, all c = 0.
- **H1-NBA:** test c₃ (two-sided test, report direction; overreaction ⇔ c₃ < 0).
- NFL analog: c₃ split into explosive vs. non-explosive efficiency; H1-NFL ⇔ explosive coefficient < 0.
- Also report the improvement in calibration from adding surprise terms (likelihood-ratio test, Brier difference).

### 9.3 Dependence
- **Two-way cluster-robust SEs (game × player)** — primary.
- **Cluster bootstrap resampling games** — robustness.
- One primary quote per player per checkpoint (consensus). Per-book analysis is exploratory (H3).

### 9.4 Specification curve (pre-registered grid)
latency buffer {15, 30, 60 s} × de-vig {multiplicative, Shin} × quote source {consensus, single most-liquid book} × low-minute players {include, exclude (< 3 Q1 min)}. Plot c₃ with CI across every cell.

### 9.5 Size simulation (must pass before tagging)
Simulate 1,000 datasets where outcomes are drawn from the market's own probabilities, preserving real game/player clustering structure and covariates. Run the exact primary test. **Rejection rate must be ≈ 5% (acceptable range 3–7%).** If not, fix the inference before tagging.

### 9.6 Power
Compute MDE for c₃ from projected **independent games and distinct players** (not raw quote counts), using dev-period variance estimates. Write the MDE into PREREG.md before tagging.

### 9.7 Missingness / selection
- Suspension and missing rates by surprise decile.
- Compare players with vs. without usable quotes (pregame line, surprise).
- Bounds: how large an effect among missing quotes would reverse the conclusion.

### 9.8 Multiple testing
Holm correction across the two sport-level primary tests (H1-NBA, H1-NFL confirmatory 2027). Everything else labeled secondary or exploratory.

### 9.9 Paper-trading (practical, secondary)
- Rule: hypothetical $1 flat bet when frozen-model P differs from the **actual offered price's break-even probability** by ≥ 3 pp, using only quotes that satisfy §6.3.
- Report ROI with cluster-bootstrap CI, at single book and with line shopping across books; report count of opportunities lost to suspensions.

---

## 10. Pre-registration requirements

`prereg.yaml` must contain, at minimum: hypotheses, evaluation window dates, eligible markets, checkpoint definitions, quote-selection rule + buffer, de-vig method, regression specification, clustering method, decision rules, spec-curve grid, size-simulation result, MDE, paper-trading rule, frozen model hashes, multiple-testing method.

`PREREG.md` must contain: plain-language rules, rationale, known measurement issues, and a **Changelog** — every change after any data was seen, with date and a reason that does not reference outcome results.

**Decision rules (write before tagging):**
- Overreaction supported: c₃ < 0 and Holm-adjusted 95% CI excludes 0.
- Efficient (rules out meaningful overreaction): CI upper/lower bound within ± [pre-specified practical threshold].
- Otherwise: **inconclusive** — reported as such.

---

## 11. Testing requirements (write tests before the code they test where practical)

- Quote selection: fixtures with quotes before buffer, inside window, after next action, missing over/under, multiple lines → correct primary quote and reason codes.
- De-vig math against hand-computed cases.
- Settlement: over, under, push, void, overtime.
- Name resolution: accents, suffixes (Jr./III), duplicate names on different teams.
- Collector: simulated crash mid-burst → resumes, logs gap, no duplicate raw writes.
- Rate limiter and backoff behavior.
- Look-ahead guards: no model feature or quote may have a timestamp after the checkpoint's `next_action`.
- Lock: refuses evaluation on hash mismatch; one-time final run; logged reruns; line-ending-stable hashing.
- Reproducibility: `make build` from empty warehouse yields identical checksums.
- Size simulation runs in CI on a reduced replicate count.

---

## 12. Fallback if the NBA gate fails

1. Report the frozen in-game projection model with held-out calibration as a standalone result.
2. **Pregame prop efficiency test** using historical pregame odds: does the pregame market misprice recent-game surprise? Same regression framework with recent-games surprise in place of checkpoint surprise.
3. Report collected live data as a pilot with full coverage/missingness diagnostics.

---

## 13. Deliverables

- Public repo: code, schema, tests, CI, `make reproduce`.
- `reports/`: source verification, gate, data quality, name-resolution audit, missingness, size simulation, power, final results.
- Figures: calibration curves (market vs. model), coefficient table with CIs, specification curve, lag histograms, reason-code breakdown.
- Streamlit dashboard: results, coverage and missing/suspended quotes, spec curve, paper-trading results, "what this test can and can't establish" page.
- README ≤ 1 page: question → answer → evidence → limitations.

---

## 14. Coding standards

- Type hints everywhere; ruff clean; small pure functions for anything statistical.
- No rule constants in code — read from `prereg.yaml`.
- Every CLI command is idempotent and logs to `collector_log` or a run log.
- Every generated report states the git commit, config hash, and data snapshot hash it was produced from.
- Commit small, descriptive commits. Do not push or tag without the owner's go-ahead.

---

## 15. Ask the owner before deciding

- Which odds provider and plan to pay for (after Phase 1 verification).
- Hosting choice (VPS vs. laptop) and alert channel.
- Practical-significance threshold for the "efficient" decision rule.
- Exact evaluation-window dates.
- Whether to accept any provider data-use agreement.
- Any change to a rule in this brief.

---

## 16. Definition of done

- Gate decision recorded; prereg tagged and pushed before the evaluation window.
- Size simulation passed; MDE stated.
- One-time final run executed; results reported per decision rules, including inconclusive outcomes.
- `make reproduce` regenerates every table and figure from raw files.
- Dashboard and README published; raw-data redistribution complies with provider terms.

**Start now with Phase 1. Report back with `reports/source_verification.md` before building Phase 2.**
