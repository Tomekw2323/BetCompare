"""
scrapers/lvbet.py — LVBet PL

REST API: https://offer.lvbet.pl/client-api/v5/
  /matches/?sport_id={sid}&lang=pl&country=pl&type=prematch
  /matches/{match_id}/markets?lang=pl&country=pl  — pełna lista rynków (O/U 0.5–4.5)
  (fallback) /matches/primary-column-markets/?matches_ids=…

Match structure:
  match_id, home: [str], away: [str], date (ISO), sports_groups_ids, state.is_pre/is_live

Market structure:
  label: "match result" → 1x2 (selections[0]=home, [1]=draw, [2]=away)
  label: "both teams to score" → btts (yes/no)
  label: "double chance" → dc (selections[0]=dc_1x, [1]=dc_12, [2]=dc_x2)
  label: "total goals" + line=2.5 → ou_25 (over/under)
"""
import time

import requests
from datetime import datetime

from config import FILTER_SOCCER_DISCOVERY, LIST_URLS
from utils import (
    valid_match,
    parse_ts,
    make_id,
    day_cutoff,
    parse_odd,
    sanitize_markets,
    norm,
    to_float_threshold,
    market_key_for_threshold,
    soccer_discovery_league_allowed,
    sim,
)

_API_BASE = "https://offer.lvbet.pl/client-api/v5"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, */*",
    "Accept-Language": "pl-PL,pl;q=0.9",
    "Referer": "https://lvbet.pl/",
    "Origin": "https://lvbet.pl",
}

# LVBet sports_group_id dla każdego sportu (sport group 1 = piłka nożna)
_SPORT_GROUP_IDS = {
    "soccer":     1,
    "basketball": 3,   # Koszykówka (NBA/EuroLeague)
    "tennis":     4,
}

_LVBET_SG_CACHE: dict = {"t": 0.0, "ids": frozenset()}


def _lvbet_team_match(a: str, b: str) -> bool:
    na = norm(a)
    nb = norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if sim(na, nb) >= 0.62:
        return True
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 4 and f" {short} " in f" {long_} ":
        return True
    tokens = [t for t in long_.split() if t]
    if 2 <= len(short) <= 5 and len(tokens) >= 2:
        initials = "".join(t[0] for t in tokens if t and t[0].isalnum())
        if initials == short:
            return True
    return False


def _lvbet_allowed_sports_group_ids() -> frozenset:
    """ID grup (lig) zgodnych z filtrem piłkarskim — z /sports-groups (cache 1h)."""
    if not FILTER_SOCCER_DISCOVERY:
        return frozenset()
    now = time.time()
    if now - _LVBET_SG_CACHE["t"] < 3600 and _LVBET_SG_CACHE["ids"]:
        return _LVBET_SG_CACHE["ids"]
    try:
        r = requests.get(
            f"{_API_BASE}/sports-groups/?lang=pl&country=pl",
            headers=_HEADERS,
            timeout=120,
        )
        r.raise_for_status()
        rows = r.json()
    except Exception as e:
        print(f"[discover/lvbet] sports-groups: {e}")
        return frozenset()

    allowed: set[int] = set()
    if not isinstance(rows, list):
        _LVBET_SG_CACHE["t"] = now
        _LVBET_SG_CACHE["ids"] = frozenset()
        return _LVBET_SG_CACHE["ids"]

    for row in rows:
        if not isinstance(row, dict):
            continue
        blob = f"{row.get('name', '')} | {row.get('label', '')}"
        if not soccer_discovery_league_allowed(blob):
            continue
        sid = row.get("sports_group_id")
        if sid is not None:
            try:
                allowed.add(int(sid))
            except (TypeError, ValueError):
                pass

    _LVBET_SG_CACHE["t"] = now
    _LVBET_SG_CACHE["ids"] = frozenset(allowed)
    print(f"[discover/lvbet] sports-groups: {len(allowed)} dozwolonych lig (filtr)")
    return _LVBET_SG_CACHE["ids"]


def _parse_lvbet_markets(markets_data: list, home: str, away: str) -> dict:
    """Parsuje listę rynków z primary-column-markets do naszego formatu."""
    result: dict[str, dict] = {}

    for m in markets_data:
        if not isinstance(m, dict):
            continue
        state = (m.get("state") or {}).get("status", "")
        if state != "open":
            continue

        label_raw = str(m.get("label", "") or "").strip().lower()
        label_n = norm(label_raw)
        line = m.get("line", 0)
        sels = m.get("selections") or []
        if not sels:
            continue

        if label_raw == "match result":
            # Selections: [home_win, draw, away_win] (kolejność stała)
            if len(sels) < 3:
                continue
            if "1x2" in result:
                continue
            out_map: dict[str, float] = {}
            for idx, key in enumerate(("home", "draw", "away")):
                if idx < len(sels):
                    price = parse_odd((sels[idx].get("rate") or {}).get("decimal"))
                    if price is not None:
                        out_map[key] = price
            if len(out_map) == 3:
                result["1x2"] = out_map

        elif label_raw == "both teams to score":
            if "btts" in result:
                continue
            out_map = {}
            for s in sels:
                sl = str(s.get("label", "") or "").lower().strip()
                price = parse_odd((s.get("rate") or {}).get("decimal"))
                if price is None:
                    continue
                if sl == "yes":
                    out_map["yes"] = price
                elif sl == "no":
                    out_map["no"] = price
            if "yes" in out_map and "no" in out_map:
                result["btts"] = out_map

        elif label_raw == "double chance":
            # Selections: [1X, 12, X2] (kolejność stała)
            if len(sels) < 3:
                continue
            if "dc" in result:
                continue
            out_map = {}
            for idx, key in enumerate(("dc_1x", "dc_12", "dc_x2")):
                if idx < len(sels):
                    price = parse_odd((sels[idx].get("rate") or {}).get("decimal"))
                    if price is not None:
                        out_map[key] = price
            if len(out_map) == 3:
                result["dc"] = out_map

        elif (
            label_n.startswith("total goals")
            and "1st" not in label_raw
            and "2nd" not in label_raw
            and "half" not in label_n
            and "asian" not in label_n
            and "odd even" not in label_n
            and "3 way" not in label_n
            and "bands" not in label_n
            and "exact" not in label_n
            and "combination" not in label_n
            and "outcome and total goals" not in label_n
            and "both teams to score and total goals" not in label_n
            and "outcome or total goals" not in label_n
        ):
            # Tylko suma goli meczu (nie „Drużyna X total goals”)
            try:
                line_f = float(line)
            except (TypeError, ValueError):
                line_f = None
            if line_f is None:
                continue
            ou_std = (0.5, 1.5, 2.5, 3.5, 4.5)
            if not any(abs(line_f - t) < 0.01 for t in ou_std):
                continue
            mk = market_key_for_threshold("ou", line_f)
            if mk is None or mk in result:
                continue
            out_map = {}
            for s in sels:
                sl = str(s.get("label", "") or "").lower().strip()
                sn = norm(str(s.get("name", "") or ""))
                price = parse_odd((s.get("rate") or {}).get("decimal"))
                if price is None:
                    continue
                if "over" in sl or "powyz" in sn or "ponad" in sn:
                    out_map["over"] = price
                elif "under" in sl or "poniz" in sn or "mniej" in sn:
                    out_map["under"] = price
                elif to_float_threshold(s.get("name", "")) is not None:
                    if "over" in sl or sn.startswith("wiecej") or sn.startswith("powyzej"):
                        out_map["over"] = price
                    elif "under" in sl or sn.startswith("mniej") or sn.startswith("ponizej"):
                        out_map["under"] = price
            if "over" in out_map and "under" in out_map:
                result[mk] = out_map

    return sanitize_markets(result)


async def discover(sport: str, days: int) -> list:
    now = datetime.now()
    cutoff = day_cutoff(days)
    sport_group_id = _SPORT_GROUP_IDS.get(sport, 1)

    url = (
        f"{_API_BASE}/matches/"
        f"?sport_id={sport_group_id}&lang=pl&country=pl&type=prematch"
    )
    print(f"[discover/lvbet] GET {url}")
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=15)
        resp.raise_for_status()
        all_matches = resp.json()
    except Exception as e:
        print(f"[discover/lvbet] error: {e}")
        return []

    if not isinstance(all_matches, list):
        print(f"[discover/lvbet] unexpected response type: {type(all_matches)}")
        return []

    print(f"[discover/lvbet] API returned {len(all_matches)} total matches")

    allowed_sg = _lvbet_allowed_sports_group_ids() if sport == "soccer" else frozenset()

    events = []
    for m in all_matches:
        if not isinstance(m, dict):
            continue

        # Filtruj po sport_group_id
        sids = m.get("sports_groups_ids") or []
        if sport_group_id not in sids:
            continue

        # Sprawdź stan (pre-match, nie live)
        state = m.get("state") or {}
        if state.get("is_live") or not state.get("is_pre"):
            continue

        # Pomiń rynki specjalne (home lub away jest None lub pusta lista)
        home_list = m.get("home")
        away_list = m.get("away")
        if not home_list or not away_list:
            continue
        if not isinstance(home_list, list) or not isinstance(away_list, list):
            continue

        home = str(home_list[0]).strip() if home_list else ""
        away = str(away_list[0]).strip() if away_list else ""

        # Pomiń specjalne oferty (zakłady specjalne, specials)
        if not home or not away:
            continue
        if "specjalne" in home.lower() or "specjalne" in away.lower():
            continue
        if not valid_match(home, away):
            continue

        if sport == "soccer" and allowed_sg:
            sids = m.get("sports_groups_ids") or []
            if not any(int(x) in allowed_sg for x in sids if x is not None):
                continue

        dt = parse_ts(m.get("date"))
        if not dt or dt < now or dt > cutoff:
            continue

        match_id = str(m.get("match_id", "") or "").strip()

        mid = make_id(home, away, sport, dt)
        events.append({
            "id":     mid,
            "home":   home,
            "away":   away,
            "league": "",
            "dt":     dt.isoformat(),
            "sport":  sport,
            "hints":  {"lvbet": {"match_id": match_id}},
        })

    # Deduplikacja
    dedup: dict[str, dict] = {}
    for e in events:
        mid = e["id"]
        if mid not in dedup:
            dedup[mid] = e

    result = sorted(dedup.values(), key=lambda x: x["dt"])
    print(f"[discover/lvbet] {len(result)} unique matches (cutoff: days={days})")
    return result


async def get_odds(match_obj: dict, sport: str) -> dict:
    hint = (match_obj.get("hints") or {}).get("lvbet") or {}
    match_id = str(hint.get("match_id", "") or "").strip()
    if not match_id and sport == "soccer":
        # Fallback: odszukaj match_id po nazwach drużyn i czasie, gdy hint zniknął po merge.
        try:
            prematch_url = (
                f"{_API_BASE}/matches/"
                f"?sport_id={_SPORT_GROUP_IDS.get('soccer', 1)}&lang=pl&country=pl&type=prematch"
            )
            resp = requests.get(prematch_url, headers=_HEADERS, timeout=20)
            resp.raise_for_status()
            rows = resp.json()
            best_id = ""
            best_score = 0.0
            target_dt = parse_ts(match_obj.get("dt"))
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict):
                    continue
                state = row.get("state") or {}
                if state.get("is_live") or not state.get("is_pre"):
                    continue
                hlist = row.get("home") or []
                alist = row.get("away") or []
                if not hlist or not alist:
                    continue
                h = str(hlist[0]).strip()
                a = str(alist[0]).strip()
                if not valid_match(h, a):
                    continue
                d = sim(match_obj.get("home", ""), h) * 0.5 + sim(match_obj.get("away", ""), a) * 0.5
                s = sim(match_obj.get("home", ""), a) * 0.5 + sim(match_obj.get("away", ""), h) * 0.5
                pair_score = max(d, s)
                if not (
                    (_lvbet_team_match(match_obj.get("home", ""), h) and _lvbet_team_match(match_obj.get("away", ""), a))
                    or (_lvbet_team_match(match_obj.get("home", ""), a) and _lvbet_team_match(match_obj.get("away", ""), h))
                    or pair_score >= 0.60
                ):
                    continue
                score = pair_score
                row_dt = parse_ts(row.get("date"))
                if target_dt and row_dt:
                    minutes = abs((target_dt - row_dt).total_seconds()) / 60.0
                    if minutes <= 180:
                        score += 0.20
                    elif minutes <= 360:
                        score += 0.10
                rid = str(row.get("match_id", "") or "").strip()
                if rid and score > best_score:
                    best_id = rid
                    best_score = score
            if best_id:
                match_id = best_id
                print(f"[odds/lvbet] fallback matched match_id={best_id} score={best_score:.2f}")
        except Exception as e:
            print(f"[odds/lvbet] fallback lookup error: {e}")

    if not match_id:
        return {}

    home = match_obj.get("home", "")
    away = match_obj.get("away", "")
    print(f"[odds/lvbet] fetching markets for {match_id} ({home} vs {away})")

    markets_data = None
    # Pełna oferta — setki rynków (primary-column ma tylko skrót, często linię 2.0 zamiast 2.5)
    url_full = f"{_API_BASE}/matches/{match_id}/markets?lang=pl&country=pl"
    try:
        resp = requests.get(url_full, headers=_HEADERS, timeout=55)
        resp.raise_for_status()
        markets_data = resp.json()
        if isinstance(markets_data, list):
            print(f"[odds/lvbet] full /markets -> {len(markets_data)} rows")
    except Exception as e:
        print(f"[odds/lvbet] full /markets error: {e}")

    if not isinstance(markets_data, list) or not markets_data:
        url_pc = (
            f"{_API_BASE}/matches/primary-column-markets/"
            f"?matches_ids={match_id}&lang=pl&country=pl&expand=1"
        )
        try:
            resp = requests.get(url_pc, headers=_HEADERS, timeout=15)
            resp.raise_for_status()
            markets_data = resp.json()
        except Exception as e:
            print(f"[odds/lvbet] primary-column error: {e}")
            return {}

    if not isinstance(markets_data, list):
        return {}

    markets = _parse_lvbet_markets(markets_data, home, away)
    print(f"[odds/lvbet] {len(markets)} markets for {home} vs {away}")
    return markets
