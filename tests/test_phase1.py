import datetime as dt
import gzip
import json

import pytest

from earlyluck.collector.storage import read_raw, write_raw
from earlyluck.config import hash_bytes, load_config
from earlyluck.mapping import AMBIGUOUS, LEAGUE_ONLY, MATCHED, NO_CANDIDATE, UNKNOWN_TEAM, map_window
from earlyluck.sources import odds_sportsgameodds as sgo
from earlyluck.sources.league_schedule import LeagueGame, parse_nba_schedule, parse_nfl_schedule
from earlyluck.sources.odds_base import OddsEvent
from earlyluck.sources.odds_theoddsapi import live_event_ids, parse_event_odds
from earlyluck.sources.teams import to_abbr
from earlyluck.verify import Snapshot, summarize_event, verdict

UTC = dt.UTC
T0 = dt.datetime(2026, 11, 16, 1, 0, tzinfo=UTC)


def odds_payload(book_ts: str, market_ts: str, *, drop_under: bool = False) -> dict:
    outcomes = [
        {"name": "Over", "description": "Jalen Brunson", "price": -115, "point": 26.5},
        {"name": "Under", "description": "Jalen Brunson", "price": -105, "point": 26.5},
        {"name": "Over", "description": "Luka Dončić", "price": 100, "point": 30.5},
    ]
    if not drop_under:
        outcomes.append({"name": "Under", "description": "Luka Dončić", "price": -120, "point": 30.5})
    return {"id": "ev1", "commence_time": "2026-11-16T01:00:00Z", "bookmakers": [
        {"key": "draftkings", "last_update": book_ts,
         "markets": [{"key": "player_points", "last_update": market_ts, "outcomes": outcomes}]},
    ]}


# ------------------------------------------------------------------ config


def test_config_loads_and_hash_ignores_line_endings():
    cfg = load_config()
    assert cfg.sport("nba")["primary_market"] == "player_points"
    assert cfg.sport("nfl")["primary_market"] == "player_reception_yds"
    assert hash_bytes(b"a: 1\r\nb: 2\r\n") == hash_bytes(b"a: 1\nb: 2\n")
    with pytest.raises(ValueError):
        cfg.sport("mlb")


# ------------------------------------------------------------------ storage


def test_raw_storage_roundtrip_never_overwrites(tmp_path):
    kw = dict(provider="theoddsapi", sport="nba", endpoint="event_odds", captured_at=T0,
              url="https://x/y", params={"apiKey": "SECRET", "markets": "player_points"},
              status_code=200, headers={"x-requests-last": "1"}, tag="ev1")
    a = write_raw(tmp_path, body=b'{"a":1}', **kw)
    b = write_raw(tmp_path, body=b'{"a":2}', **kw)  # same timestamp -> new name, not overwrite
    assert a.body_path != b.body_path
    body, meta = read_raw(a.body_path)
    assert body == b'{"a":1}'
    assert meta["params"]["apiKey"] == "<redacted>"
    assert "SECRET" not in a.meta_path.read_text()
    # tampering is detected
    a.body_path.write_bytes(gzip.compress(b'{"a":9}'))
    with pytest.raises(ValueError):
        read_raw(a.body_path)


# ------------------------------------------------------------------ parsing


def test_parse_event_odds_prefers_market_timestamp():
    rows = parse_event_odds(odds_payload("2026-11-16T01:10:00Z", "2026-11-16T01:09:30Z"), T0)
    assert len(rows) == 4
    assert {r.side for r in rows} == {"over", "under"}
    assert rows[0].source_ts_utc == dt.datetime(2026, 11, 16, 1, 9, 30, tzinfo=UTC)
    assert rows[0].book_ts_utc == dt.datetime(2026, 11, 16, 1, 10, tzinfo=UTC)


def test_live_event_ids():
    scores = [
        {"id": "live", "commence_time": "2026-11-16T00:00:00Z", "completed": False, "scores": [{"name": "A"}]},
        {"id": "done", "commence_time": "2026-11-15T20:00:00Z", "completed": True, "scores": [{"name": "A"}]},
        {"id": "later", "commence_time": "2026-11-16T03:00:00Z", "completed": False, "scores": None},
        {"id": "tipping", "commence_time": "2026-11-16T00:59:00Z", "completed": False, "scores": None},
    ]
    assert live_event_ids(scores, T0) == {"live"}


def test_sportsgameodds_parse_player_ou_only():
    payload = {"data": [{"eventID": "E1", "players": {"P1": {"name": "Jalen Brunson"}}, "odds": {
        "a": {"statID": "points", "betTypeID": "ou", "periodID": "game", "statEntityID": "P1", "sideID": "over",
              "byBookmaker": {"fanduel": {"odds": "-110", "overUnder": "26.5", "lastUpdatedAt": "2026-11-16T01:05:00Z"}}},
        "b": {"statID": "points", "betTypeID": "ou", "periodID": "game", "statEntityID": "all", "sideID": "over",
              "byBookmaker": {"fanduel": {"odds": "-110", "overUnder": "220.5"}}},
        "c": {"statID": "points", "betTypeID": "ou", "periodID": "1q", "statEntityID": "P1", "sideID": "over",
              "byBookmaker": {"fanduel": {"odds": "-110", "overUnder": "6.5"}}},
    }}]}
    rows = sgo.parse_events_odds(payload, "points", T0)["E1"]
    assert len(rows) == 1 and rows[0].player == "Jalen Brunson" and rows[0].line == 26.5


# ------------------------------------------------------------------ teams + schedules + mapping


def test_team_names():
    assert to_abbr("nba", "Los Angeles Clippers") == "LAC"
    assert to_abbr("nba", "LA Clippers") == "LAC"
    assert to_abbr("nfl", "Los Angeles Rams") == "LA"
    assert to_abbr("nfl", "san francisco 49ers") == "SF"
    assert to_abbr("nfl", "Washington Football Team") is None


def test_parse_schedules():
    nba = {"leagueSchedule": {"gameDates": [{"games": [
        {"gameId": "0022600200", "gameDateTimeUTC": "2026-11-16T00:30:00Z",
         "homeTeam": {"teamTricode": "NYK"}, "awayTeam": {"teamTricode": "DAL"}}]}]}}
    g = parse_nba_schedule(nba)[0]
    assert (g.league_game_id, g.home, g.away) == ("0022600200", "NYK", "DAL")
    csv_text = ("game_id,season,gameday,gametime,away_team,home_team\n"
                "2026_11_KC_BUF,2026,2026-11-15,20:20,KC,BUF\n")
    n = parse_nfl_schedule(csv_text, "America/New_York")[0]
    assert n.start_utc == dt.datetime(2026, 11, 16, 1, 20, tzinfo=UTC)  # 8:20pm EST = 01:20Z


def test_mapping_statuses():
    ev = lambda i, h, a, t: OddsEvent("theoddsapi", i, "nfl", h, a, t)  # noqa: E731
    events = [
        ev("e1", "Buffalo Bills", "Kansas City Chiefs", T0 + dt.timedelta(minutes=20)),
        ev("e2", "Springfield Isotopes", "Kansas City Chiefs", T0),
        ev("e3", "Dallas Cowboys", "New York Giants", T0),
        ev("e4", "Green Bay Packers", "Chicago Bears", T0),
    ]
    games = [
        LeagueGame("nfl", "g1", "BUF", "KC", T0 + dt.timedelta(minutes=20)),
        LeagueGame("nfl", "g3", "DAL", "NYG", T0 - dt.timedelta(hours=5)),   # outside tolerance
        LeagueGame("nfl", "g4a", "GB", "CHI", T0),
        LeagueGame("nfl", "g4b", "GB", "CHI", T0 + dt.timedelta(hours=1)),
        LeagueGame("nfl", "g5", "SEA", "SF", T0),
    ]
    rows = map_window("nfl", events, games, 180, T0 - dt.timedelta(hours=12), T0 + dt.timedelta(hours=12))
    by = {(r.odds_event_id or r.league_game_id): r.status for r in rows}
    assert by["e1"] == MATCHED
    assert by["e2"] == UNKNOWN_TEAM
    assert by["e3"] == NO_CANDIDATE
    assert by["e4"] == AMBIGUOUS
    assert by["g5"] == LEAGUE_ONLY and by["g3"] == LEAGUE_ONLY


# ------------------------------------------------------------------ verification analysis


def snap(i: int, book_ts: str, market_ts: str, live: bool = True, drop_under: bool = False) -> Snapshot:
    cap = T0 + dt.timedelta(minutes=20, seconds=90 * i)
    return Snapshot("ev1", "DAL @ NYK", T0, live, cap,
                    parse_event_odds(odds_payload(book_ts, market_ts, drop_under=drop_under), cap), "1")


def test_verification_passes_when_timestamps_move():
    s = summarize_event([snap(0, "2026-11-16T01:19:00Z", "2026-11-16T01:19:00Z"),
                         snap(1, "2026-11-16T01:21:00Z", "2026-11-16T01:21:00Z")])
    assert s.book_markets_multi_snapshot == 1 and s.book_markets_ts_moved == 1
    assert s.book_markets_ts_after_start == 1
    assert s.lines_two_sided == s.lines_total == 4
    rules = load_config()["verification"]["pass_rules"]
    v = verdict([s], rules)
    assert v["overall"] == "PASS"
    json.dumps(s.__dict__, default=str)  # serializable


def test_verification_fails_on_frozen_timestamps_and_one_sided_lines():
    s = summarize_event([snap(0, "2026-11-16T00:30:00Z", "2026-11-16T00:30:00Z", drop_under=True),
                         snap(1, "2026-11-16T00:30:00Z", "2026-11-16T00:30:00Z", drop_under=True)])
    v = verdict([s], load_config()["verification"]["pass_rules"])
    assert not v["b_pass"] and not v["c_pass"] and v["overall"] == "FAIL"


def test_pregame_only_is_not_a_live_pass():
    s = summarize_event([snap(0, "2026-11-16T00:30:00Z", "2026-11-16T00:30:00Z", live=False)])
    assert verdict([s], load_config()["verification"]["pass_rules"])["overall"] == "NO LIVE GAMES"


def test_nba_season_label():
    from earlyluck.sources.league_schedule import nba_season
    assert nba_season(dt.date(2026, 11, 15)) == "2026-27"
    assert nba_season(dt.date(2027, 3, 31)) == "2026-27"


def test_parse_nba_scoreboard_fallback():
    from earlyluck.sources.league_schedule import parse_nba_scoreboard
    payload = {"scoreboard": {"games": [{"gameId": "0022600327", "gameTimeUTC": "2026-12-03T00:00:00Z",
                                         "homeTeam": {"teamTricode": "DET"}, "awayTeam": {"teamTricode": "BOS"}}]}}
    g = parse_nba_scoreboard(payload)[0]
    assert (g.league_game_id, g.home, g.away) == ("0022600327", "DET", "BOS")
    assert g.start_utc == dt.datetime(2026, 12, 3, 0, 0, tzinfo=UTC)
