"""
utils.py — funkcje pomocnicze: normalizacja, parsowanie, identyfikatory
"""

import re
import json
import unicodedata
from datetime import datetime, date, timedelta
from difflib import SequenceMatcher

from config import ALLOWED_MARKETS, FILTER_SOCCER_DISCOVERY
from markets_soccer import is_soccer_ou_pair_market_key

# ── Piłka nożna: kanoniczny zestaw 8 rynków (1x2, DC, BTTS, O/U 0.5–4.5) ─────
SOCCER_STANDARD_EIGHT_KEYS = (
    "1x2", "dc", "btts",
    "ou_05", "ou_15", "ou_25", "ou_35", "ou_45",
)


def soccer_standard_eight_complete(odds: dict) -> bool:
    if not isinstance(odds, dict):
        return False
    return all(k in odds for k in SOCCER_STANDARD_EIGHT_KEYS)


def soccer_keep_only_standard_eight(odds: dict) -> dict:
    """Zostawia wyłącznie 8 standardowych rynków (np. bez ht_1x2, rzutów rożnych)."""
    if not isinstance(odds, dict):
        return {}
    return {k: odds[k] for k in SOCCER_STANDARD_EIGHT_KEYS if k in odds}


# ── Filtr lig przy discovery (piłka) ───────────────────────────────────────────

_SOCCER_DISCOVERY_BAD = (
    "kobiety", "women", "u21", "u20", "u19", "u18", "u17", "mlodziez", "junior",
    "towarzysk", "friendly", "mecze towarzysk",
    "liga narodow", "nations league", "ligue des nations",
    "europa league", "conference league",
    "esoccer", "srl", "virtual", " efootball",
    "fiba", "fivb", "cricket", "futsal", "koszykowka", "siatkowka",
    "esport", "counter strike", "dota", "valorant",
)

_SOCCER_SEASONAL_BAD = (
    "zakl sezon", "zak sezon", "zaklady sezonowe", "zaklady dlugoterminowe",
    "dlugoterminow", "outright", "winner", "krol strzelc",
)


def _contains_any(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


def soccer_discovery_league_allowed(league: str) -> bool:
    """
    Twardy whitelist: tylko Liga Mistrzów + Top5 lig (ENG/ESP/GER/FRA/ITA).
    Odcina rozgrywki sezonowe/outright oraz ligi o tej samej nazwie z innych krajów.
    """
    if not FILTER_SOCCER_DISCOVERY:
        return True
    raw = str(league or "").strip()
    if not raw:
        return False
    n = norm(raw)
    if _contains_any(n, _SOCCER_DISCOVERY_BAD):
        return False
    if _contains_any(n, _SOCCER_SEASONAL_BAD):
        return False

    # Liga Mistrzów
    if (
        "liga mistrzow" in n
        or "liga mistrz" in n
        or "champions league" in n
        or ("uefa" in n and "champions" in n)
    ):
        return True

    # Premier League (angielska)
    if "premier league" in n:
        if any(x in n for x in (
            "scottish", "szkoc", "irlandia polnoc", "northern ireland",
            "egypt", "egipt", "israel", "izrael", "ukrain", "russia", "rosj",
            "syria", "belarus", "bialorus", "australia", "npl ", "nrfl",
            "saudi", "arabia", "wybrzeze", "ivory", "south africa",
            # Karaiby / inne „Premier League” — nie angielska PL
            "jamaica", "jamaj", "barbados", "trinidad", "belize", "guyana",
            "bermuda", "bahamas", "aruba", "curacao", "grenada", "antigua",
            "haiti", "cayman", "dominica", "martinique", "montserrat",
        )):
            return False
        return True

    # Bundesliga (niemiecka)
    if "bundesliga" in n:
        if any(x in n for x in ("austria", "szwajc", "swiss")):
            return False
        if (
            "2." in raw.lower()
            or "2 bundes" in n
            or "druga" in n
            or "zweite" in n
            or "women" in n
            or "kobiet" in n
        ):
            return False
        return ("niemc" in n or "germany" in n or n.strip() == "bundesliga")

    # La Liga (hiszpańska)
    if "la liga" in n or "laliga" in n:
        if "segunda" in n or "women" in n or "kobiet" in n:
            return False
        return True
    if "primera" in n and "division" in n:
        if "segunda" in n or "women" in n or "rfef" in n or "catal" in n:
            return False
        if "spain" in n or "hiszpan" in n or "primera division" in n:
            return True

    # Serie A (włoska)
    if "serie a" in n:
        if "serie b" in n or "serie c" in n or "kobiet" in n or "women" in n:
            return False
        if any(x in n for x in ("brazyl", "argent", "ecuador", "peru", "urug", "chile", "paragu", "colombi", "carioca", "paulista", "liga premier")):
            return False
        return ("wloch" in n or "ital" in n or n.strip() == "serie a")

    # Ligue 1 (francuska) — wymagaj kontekstu Francji, żeby odciąć inne "Ligue 1"
    if "ligue 1" in n:
        if "ligue 2" in n or "women" in n or "kobiet" in n:
            return False
        if "franc" in n or "france" in n or "uber eats" in n or n.strip() == "ligue 1":
            return True
        return False

    return False


def soccer_youth_academy_pair(home: str, away: str) -> bool:
    """
    True = para drużyn wygląda na młodzieżową (U15–U23) / juniorską — nie trafia do listy seniorów.
    Oszczędza RAM, CPU i zapytania API/Playwright na meczach poza zakresem porównania.
    """
    for raw in (home, away):
        s = str(raw or "")
        n = f" {norm(s)} "
        if re.search(r"\bu\s*(1[5-9]|2[0-3])\b", n):
            return True
        if re.search(r"\b(u21|u20|u19|u18|u17|u16|u23)\b", n):
            return True
        for kw in ("junior", "juniorsk", "mlodziez", "młodzież", "youth"):
            if kw in n:
                return True
    return False


# ── Normalizacja tekstu ───────────────────────────────────────────────────────

def strip_accents(s: str) -> str:
    s = s or ""
    return "".join(
        c for c in unicodedata.normalize("NFD", s)
        if unicodedata.category(c) != "Mn"
    )


def norm(s) -> str:
    """Normalizuje nazwę drużyny/rynku do prostego ASCII lowercase."""
    s = strip_accents(str(s or "")).lower()
    s = re.sub(r"\b(fc|cf|sc|ac|afc|rfc|bk|sk|fk|ks|ssc|club|women|ladies|u\d{1,2})\b", " ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def sim(a: str, b: str) -> float:
    """Podobieństwo dwóch nazw (0–1)."""
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def slug_pl(s: str) -> str:
    """Slug z polskimi znakami (używany w ID meczu)."""
    _MAP = {
        "ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n",
        "ó": "o", "ś": "s", "ź": "z", "ż": "z",
        "Ą": "a", "Ć": "c", "Ę": "e", "Ł": "l", "Ń": "n",
        "Ó": "o", "Ś": "s", "Ź": "z", "Ż": "z",
    }
    s = "".join(_MAP.get(c, c) for c in str(s or "")).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s.strip())
    return re.sub(r"-+", "-", s).strip("-")


def slug_bc(s: str) -> str:
    """Slug bez polskich znaków (używany w URL Betclic)."""
    s = strip_accents(str(s or "")).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s.strip())
    return re.sub(r"-+", "-", s).strip("-")


# ── Parsowanie liczb ──────────────────────────────────────────────────────────

def parse_odd(v) -> float | None:
    """Parsuje kurs bukmacherski — zwraca float 1.01–200 lub None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        else:
            txt = re.sub(r"[^\d.,-]", "", str(v)).replace(",", ".")
            if not txt:
                return None
            f = float(txt)
        if 1.01 <= f <= 200:
            return round(f, 2)
    except Exception:
        pass
    return None


def parse_ts(s) -> datetime | None:
    """Parsuje timestamp (unix ms/s, ISO string) → datetime."""
    if s is None or s == "":
        return None
    try:
        v = float(str(s))
        if v > 1e12:
            v /= 1000
        if v > 1e9:
            return datetime.fromtimestamp(v)
    except Exception:
        pass

    raw = str(s).strip().replace("Z", "")
    if "+" in raw:
        raw = raw.split("+", 1)[0]
    if "." in raw:
        raw = raw.split(".", 1)[0]

    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt)
        except Exception:
            pass
    return None


def to_float_threshold(txt) -> float | None:
    """Wyciąga próg liczbowy z tekstu, np. 'Powyżej 2,5' → 2.5."""
    m = re.search(r"(\d+(?:[.,]\d+)?)", str(txt or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except Exception:
        return None


def market_key_for_threshold(prefix: str, threshold: float | None) -> str | None:
    """
    Buduje klucz rynku, np. ('ou', 2.5) -> 'ou_25'.
    Akceptuje tylko progi X.5 (0.5, 1.5, 2.5...) — calkowite odrzuca.
    """
    if threshold is None:
        return None
    if abs(threshold - round(threshold)) < 1e-9:
        return None
    txt = f"{threshold:.1f}".replace(".", "")
    return f"{prefix}_{txt}"


def safe_json_loads(txt: str):
    try:
        return json.loads(txt)
    except Exception:
        return None


def first_non_empty(*values):
    for v in values:
        if v not in (None, "", [], {}):
            return v
    return None


# ── ID i daty ─────────────────────────────────────────────────────────────────

def make_id(home: str, away: str, sport: str, dt: datetime | None) -> str:
    # FIX #5: dłuższy prefix (12 znaków zamiast 8) + godzina żeby uniknąć kolizji
    # np. "Manchester United" i "Manchester City" dają różne ID
    h = slug_pl(home)[:12]
    a = slug_pl(away)[:12]
    if dt:
        d = dt.strftime("%d%m%H%M")  # dzień+miesiąc+godzina+minuta
    else:
        d = "00000000"
    return f"{sport[:2]}_{h}_{a}_{d}"


def day_cutoff(days: int) -> datetime:
    return datetime.combine(date.today() + timedelta(days=days - 1), datetime.max.time())


def valid_match(home: str, away: str) -> bool:
    if not home or not away or len(home) < 2 or len(away) < 2:
        return False
    if norm(home) == norm(away):
        return False
    bad = {"szukaj", "kalendarz", "tabela", "live", "promocje", "bonus",
           "zwyciezca", "zdobedzie", "mistrz grupy", "awans", "spadek",
           "outright", "dlugoterminow"}
    hn, an = norm(home), norm(away)
    for w in bad:
        if w in hn or w in an:
            return False
    if re.search(r"\d{1,2}[:/]\d{2}", home) or re.search(r"\d{1,2}[:/]\d{2}", away):
        return False
    return True


# ── Klucze outcome i sanityzacja ──────────────────────────────────────────────

def canonical_outcome_key(raw: str, home: str = "", away: str = "") -> str | None:
    """Normalizuje nazwę outcome do ujednoliconego klucza."""
    src = norm(raw)
    if not src:
        return None
    compact = src.replace(" ", "")

    def _team_like(team_name: str, outcome_name: str) -> bool:
        tn = norm(team_name)
        on = norm(outcome_name)
        if not tn or not on:
            return False
        if tn == on:
            return True
        if sim(tn, on) > 0.55:
            return True
        short, long_ = (tn, on) if len(tn) <= len(on) else (on, tn)
        if len(short) >= 4 and (f" {short} " in f" {long_} "):
            return True
        long_tokens = [t for t in long_.split() if t]
        if 2 <= len(short) <= 5 and len(long_tokens) >= 2:
            initials = "".join(t[0] for t in long_tokens if t and t[0].isalnum())
            if initials == short:
                return True
        return False

    if src in {"1", "home", "gospodarz", "gospodarze"}:           return "home"
    if src in {"x", "draw", "remis"}:                             return "draw"
    if src in {"2", "away", "gosc", "goscie"}:                    return "away"
    if src in {"yes", "tak", "obie strzela", "gg"}:               return "yes"
    if src in {"no", "nie", "ng"}:                                return "no"
    if compact in {"1x", "x1", "10"}:                            return "dc_1x"
    if compact == "12":                                           return "dc_12"
    if compact in {"x2", "2x", "02"}:                            return "dc_x2"
    if src in {"over", "powyzej", "ponad", "wiecej"} or " over" in f" {src}":
        return "over"
    if src in {"under", "ponizej", "mniej"} or " under" in f" {src}":
        return "under"

    if home and _team_like(home, raw):  return "home"
    if away and _team_like(away, raw):  return "away"
    return None


def sanitize_markets(markets: dict) -> dict:
    """
    Filtruje i waliduje słownik rynków.
    Zostawia tylko znane rynki z poprawnymi kursami.
    """
    if not isinstance(markets, dict):
        return {}
    out = {}
    for mk, outs in markets.items():
        if not isinstance(outs, dict):
            continue
        clean = {
            str(ok): parse_odd(price)
            for ok, price in outs.items()
            if ok != "threshold" and parse_odd(price) is not None
        }
        if mk in {"1x2", "ht_1x2"}:
            if {"home", "away"} <= set(clean):
                out[mk] = clean
        elif mk == "btts":
            if {"yes", "no"} <= set(clean):
                out[mk] = {"yes": clean["yes"], "no": clean["no"]}
        elif mk == "dc":
            dc = {k: v for k, v in clean.items() if k in {"dc_1x", "dc_12", "dc_x2"}}
            if dc:
                out[mk] = dc
        elif mk.startswith("ou_"):
            if {"over", "under"} <= set(clean):
                out[mk] = {"over": clean["over"], "under": clean["under"]}
        # Koszykówka
        elif mk == "ml":
            if {"home", "away"} <= set(clean):
                out[mk] = clean
        elif mk.startswith("pts_ou_"):
            if {"over", "under"} <= set(clean):
                out[mk] = {"over": clean["over"], "under": clean["under"]}
        elif mk.startswith("hcp_"):
            if {"home", "away"} <= set(clean):
                out[mk] = clean
        elif mk == "dnb":
            if {"home", "away"} <= set(clean):
                out[mk] = clean
        elif mk == "qualify":
            if {"home", "away"} <= set(clean):
                out[mk] = clean
        elif mk == "ht_ft":
            ft = {k: v for k, v in clean.items() if str(k).startswith("htft_")}
            if len(ft) >= 2:
                out[mk] = ft
        elif mk == "goal_range":
            if len(clean) >= 2:
                out[mk] = clean
        elif mk.startswith("win_both_halves_") or mk.startswith("win_either_half_"):
            if {"yes", "no"} <= set(clean):
                out[mk] = {"yes": clean["yes"], "no": clean["no"]}
        elif is_soccer_ou_pair_market_key(mk):
            if {"over", "under"} <= set(clean):
                out[mk] = {"over": clean["over"], "under": clean["under"]}
        elif mk.startswith("player_") or mk.startswith("qualify_"):
            if len(clean) >= 2:
                out[mk] = clean
        elif mk in ALLOWED_MARKETS:
            if clean:
                out[mk] = clean
    return out
