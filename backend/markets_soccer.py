"""
Rynki piłkarskie — docelowy katalog i filtrowanie odpowiedzi API.

Docelowo (etykiety PL): zwycięzca, podwójna szansa, BTTS, awans, sposób awansu,
liczba goli, goli drużyny, 1. połowa/mecz, wygrana min. jednej połowy, handicap,
bez remisu, przedział goli, rożne (+ drużyna), strzały / celne (+ drużyna),
faule, kartki, odbiory, spalone, propsy zawodnika — stopniowo w scraperach.
"""

import re

HTFT_OUTCOME_LABELS = {
    "htft_11": "1 / 1 (gosp.–gosp.)",
    "htft_1x": "1 / X",
    "htft_12": "1 / 2",
    "htft_x1": "X / 1",
    "htft_xx": "X / X",
    "htft_x2": "X / 2",
    "htft_21": "2 / 1",
    "htft_2x": "2 / X",
    "htft_22": "2 / 2 (gość–gość)",
}


def _hcp_label_from_key(mk: str) -> str:
    """hcp_m15 → -1.5; hcp_05 → 0.5"""
    raw = mk[4:].replace("m", "-")
    if re.fullmatch(r"-?\d+", raw):
        sign = -1 if raw.startswith("-") else 1
        body = raw.lstrip("-")
        if len(body) >= 2:
            return f"{sign * int(body[:-1])}.{body[-1]}"
        return raw
    return raw


# Klucze dokładne (bez progu)
SOCCER_MARKET_EXACT = frozenset({
    "1x2", "dc", "btts", "dnb", "ht_1x2", "qualify", "ht_ft", "goal_range",
})

# Prefiksy dynamicznych rynków (np. ou_25, corners_ou_95, team_ou_home_15)
SOCCER_MARKET_PREFIXES = (
    "team_ou_home_",
    "team_ou_away_",
    "corners_ou_",
    "team_corners_ou_home_",
    "team_corners_ou_away_",
    "cards_ou_",
    "team_cards_ou_home_",
    "team_cards_ou_away_",
    "shots_ou_",
    "team_shots_ou_home_",
    "team_shots_ou_away_",
    "shots_on_target_ou_",
    "team_shots_on_target_ou_home_",
    "team_shots_on_target_ou_away_",
    "fouls_ou_",
    "team_fouls_ou_home_",
    "team_fouls_ou_away_",
    "offsides_ou_",
    "team_offsides_ou_home_",
    "team_offsides_ou_away_",
    "tackles_ou_",
    "team_tackles_ou_home_",
    "team_tackles_ou_away_",
    "hcp_",
    "win_both_halves_",
    "win_either_half_",
)

_OU_SUFFIX_RE = re.compile(r"^ou_(\d+)$")
_DYNAMIC_OU_RE = re.compile(
    r"^(team_ou_(?:home|away)_|corners_ou_|team_corners_ou_(?:home|away)_|"
    r"cards_ou_|team_cards_ou_(?:home|away)_|shots_ou_|team_shots_ou_(?:home|away)_|"
    r"shots_on_target_ou_|team_shots_on_target_ou_(?:home|away)_|"
    r"fouls_ou_|team_fouls_ou_(?:home|away)_|offsides_ou_|team_offsides_ou_(?:home|away)_|"
    r"tackles_ou_|team_tackles_ou_(?:home|away)_)(\d+)$"
)

SOCCER_OU_PAIR_PREFIXES = (
    "team_ou_home_",
    "team_ou_away_",
    "corners_ou_",
    "team_corners_ou_home_",
    "team_corners_ou_away_",
    "cards_ou_",
    "team_cards_ou_home_",
    "team_cards_ou_away_",
    "shots_ou_",
    "team_shots_ou_home_",
    "team_shots_ou_away_",
    "shots_on_target_ou_",
    "team_shots_on_target_ou_home_",
    "team_shots_on_target_ou_away_",
    "fouls_ou_",
    "team_fouls_ou_home_",
    "team_fouls_ou_away_",
    "offsides_ou_",
    "team_offsides_ou_home_",
    "team_offsides_ou_away_",
    "tackles_ou_",
    "team_tackles_ou_home_",
    "team_tackles_ou_away_",
)


def is_soccer_ou_pair_market_key(mk: str) -> bool:
    if mk.startswith("ou_"):
        return bool(_OU_SUFFIX_RE.match(mk))
    m = _DYNAMIC_OU_RE.match(mk)
    return m is not None and len(m.group(2)) >= 2


def is_allowed_soccer_market_key(mk: str) -> bool:
    if not mk or not isinstance(mk, str):
        return False
    if mk in SOCCER_MARKET_EXACT:
        return True
    if mk.startswith("player_") and len(mk) > len("player_") + 2:
        return True
    if mk.startswith("qualify_") and len(mk) > len("qualify_") + 2:
        return True
    for p in SOCCER_MARKET_PREFIXES:
        if mk.startswith(p):
            return True
    if _OU_SUFFIX_RE.match(mk):
        return True
    if _DYNAMIC_OU_RE.match(mk):
        return True
    return False


def soccer_keep_allowed_markets(odds: dict) -> dict:
    """Z API wychodzą tylko dozwolone pod kątem piłki klucze (reszta ignorowana)."""
    if not isinstance(odds, dict):
        return {}
    return {k: v for k, v in odds.items() if is_allowed_soccer_market_key(k)}


def _threshold_label(suffix_digits: str) -> str:
    """'25' -> '2.5', '105' -> '10.5'"""
    if len(suffix_digits) < 2:
        return suffix_digits
    return f"{suffix_digits[:-1]}.{suffix_digits[-1]}"


def soccer_market_title(mk: str) -> str:
    """Nagłówek rynku po polsku (dla UI i compare)."""
    if mk == "dnb":
        return "Zakład bez remisu"
    if mk == "qualify":
        return "Awans"
    if mk == "ht_ft":
        return "1. połowa / mecz"
    if mk == "ht_1x2":
        return "Wynik do przerwy (1X2)"
    if mk == "goal_range":
        return "Przedział liczby goli"
    if mk.startswith("ou_"):
        return f"Liczba goli (powyżej/poniżej {_threshold_label(mk[3:])})"
    if mk.startswith("team_ou_home_"):
        return f"Liczba goli gospodarza (powyżej/poniżej {_threshold_label(mk[13:])})"
    if mk.startswith("team_ou_away_"):
        return f"Liczba goli gościa (powyżej/poniżej {_threshold_label(mk[13:])})"
    if mk.startswith("corners_ou_"):
        return f"Liczba rzutów rożnych (powyżej/poniżej {_threshold_label(mk[11:])})"
    if mk.startswith("team_corners_ou_home_"):
        return f"Rzuty rożne gospodarza (powyżej/poniżej {_threshold_label(mk[23:])})"
    if mk.startswith("team_corners_ou_away_"):
        return f"Rzuty rożne gościa (powyżej/poniżej {_threshold_label(mk[23:])})"
    if mk.startswith("cards_ou_"):
        return f"Liczba kartek (powyżej/poniżej {_threshold_label(mk[9:])})"
    if mk.startswith("team_cards_ou_home_"):
        return f"Kartki gospodarza (powyżej/poniżej {_threshold_label(mk[21:])})"
    if mk.startswith("team_cards_ou_away_"):
        return f"Kartki gościa (powyżej/poniżej {_threshold_label(mk[21:])})"
    if mk.startswith("shots_ou_"):
        return f"Liczba strzałów (powyżej/poniżej {_threshold_label(mk[8:])})"
    if mk.startswith("team_shots_ou_home_"):
        return f"Strzały gospodarza (powyżej/poniżej {_threshold_label(mk[20:])})"
    if mk.startswith("team_shots_ou_away_"):
        return f"Strzały gościa (powyżej/poniżej {_threshold_label(mk[20:])})"
    if mk.startswith("shots_on_target_ou_"):
        return f"Strzały celne (powyżej/poniżej {_threshold_label(mk[19:])})"
    if mk.startswith("team_shots_on_target_ou_home_"):
        return f"Celne gospodarza (powyżej/poniżej {_threshold_label(mk[29:])})"
    if mk.startswith("team_shots_on_target_ou_away_"):
        return f"Celne gościa (powyżej/poniżej {_threshold_label(mk[29:])})"
    if mk.startswith("fouls_ou_"):
        return f"Liczba fauli (powyżej/poniżej {_threshold_label(mk[8:])})"
    if mk.startswith("team_fouls_ou_home_"):
        return f"Faule gospodarza (powyżej/poniżej {_threshold_label(mk[20:])})"
    if mk.startswith("team_fouls_ou_away_"):
        return f"Faule gościa (powyżej/poniżej {_threshold_label(mk[20:])})"
    if mk.startswith("offsides_ou_"):
        return f"Liczba spalonych (powyżej/poniżej {_threshold_label(mk[12:])})"
    if mk.startswith("team_offsides_ou_home_"):
        return f"Spalone gospodarza (powyżej/poniżej {_threshold_label(mk[24:])})"
    if mk.startswith("team_offsides_ou_away_"):
        return f"Spalone gościa (powyżej/poniżej {_threshold_label(mk[24:])})"
    if mk.startswith("tackles_ou_"):
        return f"Liczba odbiorów (powyżej/poniżej {_threshold_label(mk[11:])})"
    if mk.startswith("team_tackles_ou_home_"):
        return f"Odbiory gospodarza (powyżej/poniżej {_threshold_label(mk[23:])})"
    if mk.startswith("team_tackles_ou_away_"):
        return f"Odbiory gościa (powyżej/poniżej {_threshold_label(mk[23:])})"
    if mk.startswith("win_both_halves_"):
        return "Wygra obie połowy" + (" (gosp.)" if mk.endswith("home") else " (gość)" if mk.endswith("away") else "")
    if mk.startswith("win_either_half_"):
        return "Wygra min. jedną połowę" + (" (gosp.)" if mk.endswith("home") else " (gość)" if mk.endswith("away") else "")
    if mk.startswith("hcp_"):
        return f"Handicap ({_hcp_label_from_key(mk)})"
    if mk.startswith("player_"):
        return mk.replace("player_", "").replace("_", " ")
    return mk


def htft_outcome_label(ok: str) -> str:
    return HTFT_OUTCOME_LABELS.get(ok, ok)
