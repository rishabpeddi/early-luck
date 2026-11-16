"""NFL game task: pregame snapshot, then poll props on a fixed cadence for the whole game.

No live game-state feed: halftime boundaries are reconstructed afterwards from nflverse play-by-play.
The game is treated as over once the provider marks it completed (/scores) or it drops off /events.
"""

from __future__ import annotations

import datetime as dt

from earlyluck.collector.common import game_state, poll_odds, pregame
from earlyluck.collector.context import Ctx, PlannedGame


async def run_nfl_game(ctx: Ctx, g: PlannedGame) -> None:
    ncfg = ctx.cfg["collector"]["nfl"]
    st = game_state(ctx, g)
    if st.finished("final"):
        return
    await pregame(ctx, st, g, ncfg["pregame_markets"])
    if not ncfg["inplay_markets"]:  # free tier: pregame snapshot only
        st.mark("inplay", "skipped", reason="inplay_markets empty in prereg.yaml")
        st.mark("final", "done", at=ctx.now())
        return
    await ctx.sleep_until(g.start_utc)

    polls = int(st.steps.get("inplay", {}).get("polls", 0))
    attempts = int(st.steps.get("inplay", {}).get("attempts", polls))
    last = st.steps.get("inplay", {}).get("last_poll_utc")
    if st.status("inplay") == "in_progress" and last:
        ctx.log("inplay_resumed", level="warn", sport=g.sport, game=g.league_game_id, prior_polls=polls,
                last_poll_utc=last)
        # keep the cadence across a restart instead of spending an extra credit immediately
        last_dt = dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
        await ctx.sleep_until(last_dt + dt.timedelta(seconds=ncfg["poll_seconds"]))
    ctx.health.active.add(g.key)
    try:
        deadline = g.start_utc + dt.timedelta(hours=ncfg["window_max_hours"])
        while ctx.now() < deadline:
            listed = ctx.listed_events.get(g.sport)
            ended = g.odds_event_id in ctx.completed_events or (listed is not None and g.odds_event_id not in listed)
            if ended:
                why = "event_completed" if g.odds_event_id in ctx.completed_events else "event_delisted"
                st.mark("inplay", "done", polls=polls, stopped=why)
                st.mark("final", "done", at=ctx.now())
                ctx.log("game_final", sport=g.sport, game=g.league_game_id, polls=polls)
                return
            tick = ctx.now()
            ok = await poll_odds(ctx, g, ncfg["inplay_markets"], f"inplay_{attempts:04d}")
            attempts += 1
            polls += ok
            st.mark("inplay", "in_progress", polls=polls, attempts=attempts, last_poll_utc=tick)
            await ctx.sleep_until(tick + dt.timedelta(seconds=ncfg["poll_seconds"]))
        st.mark("inplay", "done", polls=polls, stopped="window_deadline")
        st.mark("final", "done", at=ctx.now(), note="window deadline")
        ctx.log("window_deadline", level="warn", sport=g.sport, game=g.league_game_id, polls=polls)
    finally:
        ctx.health.active.discard(g.key)
