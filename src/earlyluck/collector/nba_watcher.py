"""NBA game task: pregame snapshot, then watch live play-by-play and burst-poll odds at period breaks."""

from __future__ import annotations

import datetime as dt
from typing import Any

from earlyluck.collector.common import game_state, poll_odds, pregame
from earlyluck.collector.context import Ctx, PlannedGame
from earlyluck.collector.state import GameState
from earlyluck.sources.nba_live import actions_of, game_over, period_boundary


async def run_nba_game(ctx: Ctx, g: PlannedGame) -> None:
    ncfg = ctx.cfg["collector"]["nba"]
    st = game_state(ctx, g)
    if st.finished("final"):
        return
    await pregame(ctx, st, g, ncfg["pregame_markets"])
    await ctx.sleep_until(g.start_utc)

    ctx.health.active.add(g.key)
    try:
        deadline = g.start_utc + dt.timedelta(hours=ncfg["watch_max_hours"])
        checkpoints: dict[str, dict[str, Any]] = ncfg["checkpoints"]
        while ctx.now() < deadline:
            pbp = await _safe_pbp(ctx, g)
            acts = actions_of(pbp)
            for name, cp in checkpoints.items():
                if st.finished(name):
                    continue
                b = period_boundary(acts, cp["period"])
                if b.end_utc is None:
                    break  # this period hasn't ended, so later checkpoints can't have either
                if b.next_action_utc is not None:
                    # Break already over when we (re)saw it: record the gap honestly instead of polling late.
                    if st.status(name) == "in_progress":
                        st.mark(name, "done", next_action_utc=b.next_action_utc, stopped="break_ended_while_down")
                        ctx.log("burst_interrupted", level="warn", sport=g.sport, game=g.league_game_id,
                                checkpoint=name, polls=st.steps[name].get("polls", 0))
                    else:
                        st.mark(name, "missed", official_end_utc=b.end_utc, next_action_utc=b.next_action_utc,
                                seen_at=ctx.now())
                        ctx.log("missed_checkpoint", level="warn", sport=g.sport, game=g.league_game_id,
                                checkpoint=name)
                    ctx.save_pbp(g.sport, g.league_game_id, pbp, f"{name}_missed")
                    continue
                await _burst(ctx, st, g, name, cp, b.end_utc, pbp)
            if game_over(acts):
                ctx.save_pbp(g.sport, g.league_game_id, pbp, "final")
                st.mark("final", "done", at=ctx.now())
                ctx.log("game_final", sport=g.sport, game=g.league_game_id)
                return
            await ctx.sleep(ncfg["pbp_poll_seconds"])
        st.mark("final", "missed", reason="watch deadline reached without game-end action")
        ctx.log("watch_deadline", level="warn", sport=g.sport, game=g.league_game_id)
    finally:
        ctx.health.active.discard(g.key)


async def _safe_pbp(ctx: Ctx, g: PlannedGame):
    try:
        pbp = await ctx.pbp(g.league_game_id)
    except Exception as e:  # noqa: BLE001
        ctx.log("pbp_fail", level="warn", sport=g.sport, game=g.league_game_id, error=repr(e)[:300])
        return None
    if pbp is not None:
        ctx.health.ok(g.key, ctx.now())
    return pbp


async def _burst(ctx: Ctx, st: GameState, g: PlannedGame, name: str, cp: dict[str, Any],
                 official_end: dt.datetime, pbp) -> None:
    markets = ctx.cfg["collector"]["nba"]["burst_markets"]
    detected = ctx.now()
    resumed = st.status(name) == "in_progress"
    polls = int(st.steps.get(name, {}).get("polls", 0))        # successful polls
    attempts = int(st.steps.get(name, {}).get("attempts", 0))  # all polls; numbers the raw-file tags
    if resumed:
        ctx.log("burst_resumed", level="warn", sport=g.sport, game=g.league_game_id, checkpoint=name,
                prior_polls=polls)
    else:
        ctx.save_pbp(g.sport, g.league_game_id, pbp, f"{name}_end")
        ctx.log("checkpoint_detected", sport=g.sport, game=g.league_game_id, checkpoint=name,
                detection_lag_s=round((detected - official_end).total_seconds(), 1))
    st.mark(name, "in_progress", official_end_utc=official_end, detected_utc=st.steps.get(name, {}).get(
        "detected_utc", detected), polls=polls)

    for phase in cp["schedule"]:
        interval = phase["interval_seconds"]
        phase_end = ctx.now() + dt.timedelta(seconds=phase["duration_seconds"])
        while ctx.now() < phase_end:
            tick = ctx.now()
            ok = await poll_odds(ctx, g, markets, f"{name}_{attempts:03d}")
            attempts += 1
            polls += ok
            st.mark(name, "in_progress", polls=polls, attempts=attempts)
            nxt_pbp = await _safe_pbp(ctx, g)
            nb = period_boundary(actions_of(nxt_pbp), cp["period"])
            if nb.next_action_utc is not None:
                ctx.save_pbp(g.sport, g.league_game_id, nxt_pbp, f"{name}_next")
                st.mark(name, "done", polls=polls, next_action_utc=nb.next_action_utc, stopped="next_period_seen")
                ctx.log("burst_done", sport=g.sport, game=g.league_game_id, checkpoint=name, polls=polls)
                return
            await ctx.sleep_until(tick + dt.timedelta(seconds=interval))
    st.mark(name, "done", polls=polls, stopped="schedule_exhausted")
    ctx.log("burst_done", sport=g.sport, game=g.league_game_id, checkpoint=name, polls=polls,
            note="schedule exhausted before next period seen")
