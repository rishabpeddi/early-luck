"""Team-name normalization: provider display names -> league abbreviations.

NBA abbreviations follow NBA.com tricodes; NFL abbreviations follow nflverse (`LA` = Rams).
Lookups are case/whitespace/punctuation-insensitive. Unknown names return None (never guessed).
"""

from __future__ import annotations

import re
import unicodedata

NBA = {
    "ATL": ["Atlanta Hawks"], "BOS": ["Boston Celtics"], "BKN": ["Brooklyn Nets"],
    "CHA": ["Charlotte Hornets"], "CHI": ["Chicago Bulls"], "CLE": ["Cleveland Cavaliers"],
    "DAL": ["Dallas Mavericks"], "DEN": ["Denver Nuggets"], "DET": ["Detroit Pistons"],
    "GSW": ["Golden State Warriors"], "HOU": ["Houston Rockets"], "IND": ["Indiana Pacers"],
    "LAC": ["Los Angeles Clippers", "LA Clippers"], "LAL": ["Los Angeles Lakers", "LA Lakers"],
    "MEM": ["Memphis Grizzlies"], "MIA": ["Miami Heat"], "MIL": ["Milwaukee Bucks"],
    "MIN": ["Minnesota Timberwolves"], "NOP": ["New Orleans Pelicans"], "NYK": ["New York Knicks"],
    "OKC": ["Oklahoma City Thunder"], "ORL": ["Orlando Magic"], "PHI": ["Philadelphia 76ers"],
    "PHX": ["Phoenix Suns"], "POR": ["Portland Trail Blazers"], "SAC": ["Sacramento Kings"],
    "SAS": ["San Antonio Spurs"], "TOR": ["Toronto Raptors"], "UTA": ["Utah Jazz"],
    "WAS": ["Washington Wizards"],
}

NFL = {
    "ARI": ["Arizona Cardinals"], "ATL": ["Atlanta Falcons"], "BAL": ["Baltimore Ravens"],
    "BUF": ["Buffalo Bills"], "CAR": ["Carolina Panthers"], "CHI": ["Chicago Bears"],
    "CIN": ["Cincinnati Bengals"], "CLE": ["Cleveland Browns"], "DAL": ["Dallas Cowboys"],
    "DEN": ["Denver Broncos"], "DET": ["Detroit Lions"], "GB": ["Green Bay Packers"],
    "HOU": ["Houston Texans"], "IND": ["Indianapolis Colts"], "JAX": ["Jacksonville Jaguars"],
    "KC": ["Kansas City Chiefs"], "LA": ["Los Angeles Rams", "LA Rams"],
    "LAC": ["Los Angeles Chargers", "LA Chargers"], "LV": ["Las Vegas Raiders"],
    "MIA": ["Miami Dolphins"], "MIN": ["Minnesota Vikings"], "NE": ["New England Patriots"],
    "NO": ["New Orleans Saints"], "NYG": ["New York Giants"], "NYJ": ["New York Jets"],
    "PHI": ["Philadelphia Eagles"], "PIT": ["Pittsburgh Steelers"], "SEA": ["Seattle Seahawks"],
    "SF": ["San Francisco 49ers"], "TB": ["Tampa Bay Buccaneers"], "TEN": ["Tennessee Titans"],
    "WAS": ["Washington Commanders"],
}

TABLES = {"nba": NBA, "nfl": NFL}


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_INDEX = {sport: {norm(n): abbr for abbr, names in t.items() for n in names} for sport, t in TABLES.items()}


def to_abbr(sport: str, display_name: str) -> str | None:
    return _INDEX[sport].get(norm(display_name))
