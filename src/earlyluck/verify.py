"""Phase 1: is live player-prop data real?

Checks, per provider x sport:
  (a) props are returned while the game is live (not only pregame)
  (b) each book's source timestamp changes during live play (stale-quote rules depend on it)
  (c) both over and under prices exist for each line
and logs the credit cost of every call.
"""

from __future__ import annotations

import datetime as dt
import json
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from earlyluck.collector.storage import iso, utcnow
from earlyluck.config import REPO_ROOT, REPORTS_DIR, Config, api_key
from earlyluck.sources import odds_sportsgameodds as sgo
from earlyluck.sources import odds_theoddsapi as toa
from earlyluck.sources.odds_base import OddsEvent, PropQuote

VERIFY_DIR = REPORTS_DIR / "verification"


def _rel(p: Path) -> str:
    """Repo-relative path (reports are published; absolute paths would leak the local username)."""
    try:
        return p.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return p.name


@dataclass
class Snapshot:
    event_id: str
    label: str
    commence_utc: dt.datetime | None
    live: bool
    captured_at: dt.datetime
    quotes: list[PropQuote]
    cost: str | None = None
    raw_file: str | None = None


@dataclass
class EventSummary:
    event_id: str
    label: str
    live: bool
    n_snapshots: int
    n_snapshots_with_props: int
    books: list[str]
    players_latest: int
    book_markets_multi_snapshot: int
    book_markets_ts_moved: int
    book_markets_ts_after_start: int
    lines_total: int
    lines_two_sided: int
    staleness_s_median_by_book: dict[str, float]
    distinct_ts_by_book: dict[str, int]
    missing_source_ts: int
    costs: list[str | None] = field(default_factory=list)


def summarize_event(snaps: list[Snapshot]) -> EventSummary:
    snaps = sorted(snaps, key=lambda s: s.captured_at)
    first = snaps[0]
    ts_by_bm: dict[tuple[str, str], set[dt.datetime]] = defaultdict(set)
    seen_in: dict[tuple[str, str], set[int]] = defaultdict(set)
    sides: dict[tuple[int, str, str, str, float | None], set[str]] = defaultdict(set)
    stale: dict[str, list[float]] = defaultdict(list)
    missing_ts = 0
    for i, s in enumerate(snaps):
        for q in s.quotes:
            bm = (q.book, q.market)
            seen_in[bm].add(i)
            if q.source_ts_utc is None:
                missing_ts += 1
            else:
                ts_by_bm[bm].add(q.source_ts_utc)
                stale[q.book].append((q.captured_at_utc - q.source_ts_utc).total_seconds())
            if q.price_american is not None:
                sides[(i, q.book, q.market, q.player, q.line)].add(q.side)
    multi = [bm for bm, idx in seen_in.items() if len(idx) >= 2]
    moved = [bm for bm in multi if len(ts_by_bm[bm]) >= 2]
    after_start = [bm for bm, tss in ts_by_bm.items()
                   if first.commence_utc is not None and any(t > first.commence_utc for t in tss)]
    latest = snaps[-1]
    distinct_by_book: dict[str, set[dt.datetime]] = defaultdict(set)
    for (book, _), tss in ts_by_bm.items():
        distinct_by_book[book] |= tss
    return EventSummary(
        event_id=first.event_id, label=first.label, live=first.live,
        n_snapshots=len(snaps), n_snapshots_with_props=sum(1 for s in snaps if s.quotes),
        books=sorted({q.book for s in snaps for q in s.quotes}),
        players_latest=len({q.player for q in latest.quotes}),
        book_markets_multi_snapshot=len(multi), book_markets_ts_moved=len(moved),
        book_markets_ts_after_start=len(after_start),
        lines_total=len(sides), lines_two_sided=sum(1 for v in sides.values() if {"over", "under"} <= v),
        staleness_s_median_by_book={b: round(statistics.median(v), 1) for b, v in sorted(stale.items())},
        distinct_ts_by_book={b: len(v) for b, v in sorted(distinct_by_book.items())},
        missing_source_ts=missing_ts,
        costs=[s.cost for s in snaps],
    )


def verdict(summaries: list[EventSummary], rules: dict[str, Any]) -> dict[str, Any]:
    live = [s for s in summaries if s.live]
    a_n = sum(s.n_snapshots_with_props for s in live)
    multi = sum(s.book_markets_multi_snapshot for s in live)
    moved = sum(s.book_markets_ts_moved for s in live)
    lines = sum(s.lines_total for s in live)
    two = sum(s.lines_two_sided for s in live)

    def share(n: int, d: int) -> float | None:
        return round(n / d, 3) if d else None

    b_share, c_share = share(moved, multi), share(two, lines)
    a_pass = a_n >= rules["min_live_snapshots_with_props"]
    b_pass = b_share is not None and b_share >= rules["min_share_book_markets_ts_moved"]
    c_pass = c_share is not None and c_share >= rules["min_share_lines_two_sided"]
    return {
        "live_events": len(live),
        "a_live_snapshots_with_props": a_n, "a_pass": a_pass,
        "b_share_ts_moved": b_share, "b_pass": b_pass,
        "c_share_two_sided": c_share, "c_pass": c_pass,
        "overall": "PASS" if (live and a_pass and b_pass and c_pass) else ("NO LIVE GAMES" if not live else "FAIL"),
    }


# ---------------------------------------------------------------- runners


def _choose(events: list[OddsEvent], live_ids: set[str], n: int, allow_pregame: bool, now: dt.datetime):
    live = [e for e in events if e.event_id in live_ids]
    chosen = [(e, True) for e in sorted(live, key=lambda e: e.commence_time_utc)[:n]]
    if not chosen and allow_pregame:
        upcoming = sorted((e for e in events if e.commence_time_utc > now), key=lambda e: e.commence_time_utc)
        chosen = [(e, False) for e in upcoming[:n]]
    return chosen


def run_theoddsapi(cfg: Config, sport: str, *, polls: int, interval: float, max_events: int,
                   allow_pregame: bool, all_markets: bool, log=print) -> list[Snapshot]:
    sc = cfg.sport(sport)
    markets = [sc["primary_market"], *(sc["secondary_markets"] if all_markets else [])]
    with httpx.Client() as client:
        api = toa.TheOddsApi(cfg, client, api_key(toa.KEY_ENV))
        events, _ = api.events(sport)
        scores, res = api.scores(sport)
        now = utcnow()
        live_ids = toa.live_event_ids(scores, now)
        log(f"[{sport}] {len(events)} events listed, {len(live_ids)} live (scores cost: {res.headers.get('x-requests-last')})")
        chosen = _choose(events, live_ids, max_events, allow_pregame, now)
        if not chosen:
            log(f"[{sport}] no live games right now — nothing polled.")
            return []
        snaps: list[Snapshot] = []
        for i in range(polls):
            for ev, is_live in chosen:
                label = f"{ev.away_team} @ {ev.home_team}"
                quotes, r = api.event_odds(sport, ev.event_id, markets)
                snaps.append(Snapshot(ev.event_id, label, ev.commence_time_utc, is_live, r.captured_at, quotes,
                                      r.headers.get("x-requests-last"), _rel(r.raw.body_path) if r.raw else None))
                log(f"[{sport}] poll {i + 1}/{polls} {label}: {len(quotes)} prop quotes, "
                    f"cost={r.headers.get('x-requests-last')} remaining={r.headers.get('x-requests-remaining')}")
            if i < polls - 1:
                time.sleep(interval)
        return snaps


def run_sportsgameodds(cfg: Config, sport: str, *, polls: int, interval: float, max_events: int,
                       allow_pregame: bool, all_markets: bool, log=print) -> list[Snapshot]:
    stat_id = cfg.sport(sport)["sportsgameodds_stat_id"]
    snaps: list[Snapshot] = []
    with httpx.Client() as client:
        api = sgo.SportsGameOdds(cfg, client, api_key(sgo.KEY_ENV))
        keep: list[str] | None = None
        for i in range(polls):
            payload, r = api.live_events(sport)
            events = {e.event_id: e for e in sgo.parse_events(payload, sport)}
            by_event = sgo.parse_events_odds(payload, stat_id, r.captured_at)
            if keep is None:
                keep = sorted(events, key=lambda k: events[k].commence_time_utc or r.captured_at)[:max_events]
                log(f"[{sport}] {len(events)} live events from SportsGameOdds; tracking {len(keep)}")
                if not keep:
                    return []
            for eid in keep:
                ev = events.get(eid)
                label = f"{ev.away_team} @ {ev.home_team}" if ev else eid
                quotes = by_event.get(eid, [])
                snaps.append(Snapshot(eid, label, ev.commence_time_utc if ev else None, True, r.captured_at, quotes,
                                      None, _rel(r.raw.body_path) if r.raw else None))
                log(f"[{sport}] poll {i + 1}/{polls} {label}: {len(quotes)} prop quotes")
            if i < polls - 1:
                time.sleep(interval)
    return snaps


RUNNERS = {"theoddsapi": run_theoddsapi, "sportsgameodds": run_sportsgameodds}


def summarize_run(provider: str, sport: str, snaps: list[Snapshot], rules: dict[str, Any],
                  started: dt.datetime, cfg_sha: str) -> dict[str, Any]:
    by_event: dict[str, list[Snapshot]] = defaultdict(list)
    for s in snaps:
        by_event[s.event_id].append(s)
    events = [summarize_event(v) for v in by_event.values()]
    return {
        "provider": provider, "sport": sport, "run_started_utc": iso(started), "config_sha256": cfg_sha,
        "verdict": verdict(events, rules),
        "events": [e.__dict__ for e in events],
        "raw_files": [s.raw_file for s in snaps if s.raw_file],
    }


# ---------------------------------------------------------------- report


def write_summary(summary: dict[str, Any], out_dir: Path = VERIFY_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = summary["run_started_utc"].replace(":", "").replace("-", "")
    path = out_dir / f"{stamp}_{summary['provider']}_{summary['sport']}.json"
    path.write_text(json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return path


def _yn(v: bool) -> str:
    return "PASS" if v else "FAIL"


def render_report(summaries: list[dict[str, Any]], rules: dict[str, Any]) -> str:
    lines = [
        "# Source verification (Phase 1)", "",
        "Generated by `earlyluck verify` from `reports/verification/*.json`. Do not edit by hand.", "",
        "Checks: **(a)** props returned during live play · **(b)** source timestamp changes across polls "
        "· **(c)** both over and under prices present.", "",
        f"Provisional pass rules (prereg.yaml `verification.pass_rules`): (a) ≥ {rules['min_live_snapshots_with_props']} "
        f"live snapshot with props; (b) ≥ {rules['min_share_book_markets_ts_moved']:.0%} of (book, market) pairs "
        f"seen in ≥ 2 polls show a changed timestamp; (c) ≥ {rules['min_share_lines_two_sided']:.0%} of lines two-sided. "
        "The owner makes the final call.", "",
        "## Runs", "",
        "| run (UTC) | provider | sport | live events | (a) | (b) share moved | (c) share two-sided | overall |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in sorted(summaries, key=lambda s: s["run_started_utc"]):
        v = s["verdict"]
        lines.append(
            f"| {s['run_started_utc']} | {s['provider']} | {s['sport']} | {v['live_events']} | "
            f"{_yn(v['a_pass'])} ({v['a_live_snapshots_with_props']}) | {_yn(v['b_pass'])} ({v['b_share_ts_moved']}) | "
            f"{_yn(v['c_pass'])} ({v['c_share_two_sided']}) | **{v['overall']}** |")
    lines += ["", "## Per-event detail", ""]
    for s in sorted(summaries, key=lambda s: s["run_started_utc"]):
        for e in s["events"]:
            lines += [
                f"### {s['provider']} · {s['sport']} · {e['label']} ({'live' if e['live'] else 'pregame'})", "",
                f"- snapshots: {e['n_snapshots']} ({e['n_snapshots_with_props']} with props); "
                f"players in latest: {e['players_latest']}; books: {', '.join(e['books']) or '—'}",
                f"- (book, market) pairs in ≥ 2 polls: {e['book_markets_multi_snapshot']}, timestamp moved: "
                f"{e['book_markets_ts_moved']}, timestamp after start: {e['book_markets_ts_after_start']}",
                f"- lines two-sided: {e['lines_two_sided']}/{e['lines_total']}; quotes missing a source timestamp: "
                f"{e['missing_source_ts']}",
                f"- distinct source timestamps by book: {e['distinct_ts_by_book']}",
                f"- median staleness (captured − source, s) by book: {e['staleness_s_median_by_book']}",
                f"- credit cost per call: {e['costs']}", "",
            ]
    return "\n".join(lines)


def rebuild_report(cfg: Config, verify_dir: Path = VERIFY_DIR, out: Path | None = None) -> Path:
    out = out or (REPORTS_DIR / "source_verification.md")
    summaries = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(verify_dir.glob("*.json"))]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_report(summaries, cfg["verification"]["pass_rules"]), encoding="utf-8")
    return out
