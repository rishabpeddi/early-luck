"""Steps shared by NBA and NFL game tasks."""

from __future__ import annotations

import datetime as dt

from earlyluck.collector.budget import BudgetExceeded
from earlyluck.collector.context import Ctx, PlannedGame
from earlyluck.collector.state import GameState, load_state
from earlyluck.collector.storage import iso

PREGAME_RETRY_SECONDS = 30


def game_state(ctx: Ctx, g: PlannedGame) -> GameState:
    return load_state(ctx.state_dir, g.sport, g.league_game_id, g.odds_event_id, iso(g.start_utc))


async def poll_odds(ctx: Ctx, g: PlannedGame, markets: list[str], tag: str) -> bool:
    """One odds snapshot. Never raises except for the budget hard stop; failures are logged."""
    try:
        quotes, res = await ctx.odds.event_odds(g.sport, g.odds_event_id, markets, tag)
    except BudgetExceeded:
        raise
    except Exception as e:  # noqa: BLE001 - one bad poll must not end the game task
        ctx.log("poll_fail", level="warn", sport=g.sport, game=g.league_game_id, tag=tag, error=repr(e)[:300])
        return False
    ctx.health.ok(g.key, ctx.now())
    ctx.log("poll_ok", sport=g.sport, game=g.league_game_id, tag=tag, n_quotes=len(quotes),
            n_books=len({q.book for q in quotes}), cost=getattr(res, "headers", {}).get("x-requests-last"))
    return True


async def pregame(ctx: Ctx, st: GameState, g: PlannedGame, markets: list[str]) -> None:
    if st.finished("pregame"):
        return
    offset = dt.timedelta(minutes=ctx.cfg["collector"]["pregame_offset_minutes"])
    await ctx.sleep_until(g.start_utc - offset)
    attempts = 0
    while True:
        # Checked before every poll: after a laptop sleep, "now" can jump past the start. A snapshot taken
        # after the start is NOT a pregame quote and must never be recorded as one.
        if ctx.now() >= g.start_utc:
            st.mark("pregame", "missed", attempts=attempts, reason="reached scheduled start before a pregame poll")
            ctx.log("missed_pregame", level="warn", sport=g.sport, game=g.league_game_id, attempts=attempts)
            return
        attempts += 1
        if await poll_odds(ctx, g, markets, "pregame"):
            st.mark("pregame", "done", attempts=attempts, at=ctx.now())
            return
        if ctx.now() + dt.timedelta(seconds=PREGAME_RETRY_SECONDS) >= g.start_utc:
            st.mark("pregame", "failed", attempts=attempts)
            ctx.log("pregame_failed", level="error", sport=g.sport, game=g.league_game_id, attempts=attempts)
            return
        await ctx.sleep(PREGAME_RETRY_SECONDS)
