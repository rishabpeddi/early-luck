# Source verification — interpretation (2026-11-15 run)

Companion to the auto-generated `source_verification.md`. Hand-written reading of the numbers.

**The Odds API: provisional PASS for NBA and NFL.** No switch to SportsGameOdds needed yet.

| Check | NBA | NFL | Notes |
|---|---|---|---|
| (a) Props during live play | 8/8 live polls had props | 4/4 | 2 NBA games (8–12 players), 1 NFL game (14 players) |
| (b) Source timestamp moves | 4/4 book-markets in the active game | 4/5 | See caveats |
| (c) Over + under both present | 100% | 100% | |
| Credit cost per event-odds call | 1 | 1 | 1 market × 1 region, as expected. `/scores` = 1; `/events` = 0 |

Credits used for the whole run: 14 (500 → 486).

## Caveats

1. **ATL @ MIL had frozen timestamps (0/2 moved), but the game ended during polling** (final 113–106).
   Books stop repricing at the end of a game, so this is expected, not a stale feed. The pooled NBA
   share of 0.667 understates the active-game rate. Future runs should record game status per poll.
2. **Freshness is tight relative to the 60 s gate.** Median (capture time − source timestamp) in active
   games was 21–60 s (DraftKings fastest, Bovada slowest). BetMGM and Bovada sat at ~390 s in the NFL game,
   which is probably a suspended or slow market. The Q1 burst polling (every 15 s) and the per-book lag
   histogram in the gate report will show whether ≥ 80% of games get an eligible quote within 60 s.
3. **Mid-quarter, not at a break.** This run did not test repricing right after the end of Q1 or halftime,
   which is the window the study depends on. That is the first thing Phase 2's burst polling measures.
4. **Small sample:** 3 games, about 6 minutes each. Repeat on another night before paying for a plan.

## Mapping finding

The Odds API `/events` drops games once they finish, so 7 NBA and 11 NFL games from earlier today had no
odds event. Every game still live or upcoming mapped cleanly (odds `commence_time` was 3–11 min later than
the scheduled start). **Phase 2 must run the mapping before tip-off** (at the pregame snapshot), not afterwards.
