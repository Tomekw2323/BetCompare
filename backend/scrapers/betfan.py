"""
scrapers/betfan.py — Betfan

API: https://www.betfan.pl/api/v1/market/...
Listy: GET /market/categories/{regionId}/events (region = poziom 2 pod sportem)
Kursy: cache `games` z listy lub GET /market/events/{eventId} (pełniejsza lista gier)
Format gier jak Altenar (gameName + outcomes[]), przy czym wynik meczu ma gameName „Mecz”.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import requests

from config import UA, BETFAN_SOCCER_REGION_NAMES
from scrapers.fuksiarz import extract_altenar_odds
from utils import (
    day_cutoff,
    first_non_empty,
    make_id,
    norm,
    parse_ts,
    safe_json_loads,
    soccer_discovery_league_allowed,
    soccer_standard_eight_complete,
    sim,
    valid_match,
)

BETFAN_BASE = "https://www.betfan.pl"
BETFAN_API = f"{BETFAN_BASE}/api/v1"

_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "pl-PL,pl;q=0.9",
    "Referer": f"{BETFAN_BASE}/",
}

# Korzeń drzewa kategorii w /market/categories (categoryId sportu)
SPORT_ROOT_CATEGORY_ID = {
    "soccer": 1,
    "basketball": 2,
    "tennis": 5,
}

_SKIP_REGION_RE = re.compile(
    r"esoccer|e-soccer|e\s*basketball|wirtualn|specjaln|rozrywk|polityk|"
    r"counter\s*strike|\blol\b|dota|valorant|zakład.*specjaln",
    re.I,
)


def _fetch_json(path_suffix: str, timeout: int = 90) -> dict | None:
    url = f"{BETFAN_API}{path_suffix}"
    try:
        r = requests.get(url, headers=_HEADERS, timeout=timeout)
        if r.status_code != 200:
            print(f"[betfan] HTTP {r.status_code} {url[:80]}")
            return None
        return safe_json_loads(r.text)
    except Exception as e:
        print(f"[betfan] GET {url[:80]}: {e}")
        return None


def _find_sport_root(categories_tree: list, root_id: int) -> dict | None:
    def walk(nodes: list) -> dict | None:
        for n in nodes:
            if not isinstance(n, dict):
                continue
            if int(n.get("categoryId", -1)) == root_id:
                return n
            ch = n.get("children") or []
            if isinstance(ch, list) and ch:
                found = walk(ch)
                if found:
                    return found
        return None

    return walk(categories_tree)


def _region_ids_under_sport(sport: str, filtered: bool = True) -> list[int]:
    root_cid = SPORT_ROOT_CATEGORY_ID.get(sport)
    if root_cid is None:
        return []
    payload = _fetch_json("/market/categories", timeout=60)
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") or {}
    cats = data.get("categories")
    if not isinstance(cats, list):
        return []
    root = _find_sport_root(cats, root_cid)
    if not root:
        print(f"[discover/betfan] brak korzenia kategorii sport={sport} id={root_cid}")
        return []
    out: list[int] = []
    for ch in root.get("children") or []:
        if not isinstance(ch, dict):
            continue
        name = str(ch.get("categoryName", ""))
        if _SKIP_REGION_RE.search(name):
            continue
        if sport == "soccer" and filtered:
            if norm(name) not in BETFAN_SOCCER_REGION_NAMES:
                continue
        cid = ch.get("categoryId")
        if cid is not None:
            out.append(int(cid))
    return out


def _betfan_participants(ev: dict) -> tuple[str, str]:
    parts = sorted(ev.get("participants") or [], key=lambda x: x.get("number", 0))
    if len(parts) >= 2:
        h = str(parts[0].get("participantName", "")).strip()
        a = str(parts[1].get("participantName", "")).strip()
        if valid_match(h, a):
            return h, a
    name = str(ev.get("eventName", ""))
    for sep in [" - ", " vs ", " – ", " v "]:
        if sep in name:
            a, b = [x.strip() for x in name.split(sep, 1)]
            if valid_match(a, b):
                return a, b
    return "", ""


def _betfan_team_match(a: str, b: str) -> bool:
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


def _parse_region_events(payload: dict, now: datetime, cutoff: datetime, sport: str) -> list:
    matches: list = []
    data = (payload or {}).get("data") or {}
    blocks = data.get("categories") or []
    if not isinstance(blocks, list):
        return matches

    for block in blocks:
        if not isinstance(block, dict):
            continue
        for ev in block.get("events") or []:
            if not isinstance(ev, dict):
                continue
            if ev.get("isLive"):
                continue
            home, away = _betfan_participants(ev)
            if not valid_match(home, away):
                continue
            dt = parse_ts(ev.get("eventStart"))
            if dt and (dt < now or dt > cutoff):
                continue

            league = first_non_empty(
                ev.get("categoryName"),
                ev.get("parentName"),
                "",
            )
            if sport == "soccer" and not soccer_discovery_league_allowed(league):
                continue
            event_id = str(ev.get("eventId", "") or "")
            games = ev.get("games") or []
            if not isinstance(games, list):
                games = []

            mid = make_id(home, away, sport, dt)
            matches.append(
                {
                    "id": mid,
                    "home": home,
                    "away": away,
                    "league": league or "",
                    "dt": dt.isoformat() if dt else "",
                    "sport": sport,
                    "hints": {
                        "betfan": {
                            "event_id": event_id,
                            "games_cache": games,
                        }
                    },
                }
            )
    return matches


def _discover_sync(sport: str, days: int) -> list:
    now = datetime.now()
    cutoff = day_cutoff(days)
    region_ids = _region_ids_under_sport(sport)
    if not region_ids:
        return []

    print(f"[discover/betfan] sport={sport} regionów={len(region_ids)}")

    collected: list = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        future_map = {
            pool.submit(_fetch_json, f"/market/categories/{rid}/events"): rid for rid in region_ids
        }
        for fut in as_completed(future_map):
            try:
                payload = fut.result()
                if isinstance(payload, dict) and not payload.get("isError", False):
                    collected.extend(_parse_region_events(payload, now, cutoff, sport))
            except Exception as e:
                print(f"[discover/betfan] wątek: {e}")

    dedup: dict = {}
    for m in collected:
        mid = m["id"]
        if mid not in dedup:
            dedup[mid] = m
        else:
            old_n = len((dedup[mid].get("hints", {}).get("betfan") or {}).get("games_cache") or [])
            new_n = len((m.get("hints", {}).get("betfan") or {}).get("games_cache") or [])
            if new_n > old_n:
                dedup[mid] = m

    out = sorted(dedup.values(), key=lambda x: x.get("dt", ""))
    print(f"[discover/betfan] unikalnych meczów: {len(out)} (dni={days})")
    return out


async def discover(sport: str, days: int) -> list:
    return _discover_sync(sport, days)


def _event_detail_games(event_id: str) -> list:
    payload = _fetch_json(f"/market/events/{event_id}", timeout=40)
    if not isinstance(payload, dict) or payload.get("isError"):
        return []
    ev = (payload.get("data") or {}).get("event") or {}
    g = ev.get("games") or []
    return g if isinstance(g, list) else []


def _best_event_id_for_match(match_obj: dict) -> str:
    """
    Fallback gdy hint/event_id zniknie po merge meczów:
    przeszukaj regiony piłki i wybierz najlepszy event po drużynach + czasie.
    """
    target_home = match_obj.get("home", "")
    target_away = match_obj.get("away", "")
    target_dt = parse_ts(match_obj.get("dt"))
    best_eid = ""
    best_score = 0.0

    for rid in _region_ids_under_sport("soccer", filtered=False):
        payload = _fetch_json(f"/market/categories/{rid}/events", timeout=50)
        data = (payload or {}).get("data") if isinstance(payload, dict) else {}
        blocks = (data or {}).get("categories") or []
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict):
                continue
            for ev in block.get("events") or []:
                if not isinstance(ev, dict) or ev.get("isLive"):
                    continue
                home, away = _betfan_participants(ev)
                if not valid_match(home, away):
                    continue
                d = sim(target_home, home) * 0.5 + sim(target_away, away) * 0.5
                s = sim(target_home, away) * 0.5 + sim(target_away, home) * 0.5
                pair_score = max(d, s)
                if not (
                    (_betfan_team_match(target_home, home) and _betfan_team_match(target_away, away))
                    or (_betfan_team_match(target_home, away) and _betfan_team_match(target_away, home))
                    or pair_score >= 0.60
                ):
                    continue
                score = pair_score
                ev_dt = parse_ts(ev.get("eventStart"))
                if target_dt and ev_dt:
                    minutes = abs((target_dt - ev_dt).total_seconds()) / 60.0
                    if minutes <= 180:
                        score += 0.20
                    elif minutes <= 360:
                        score += 0.10
                eid = str(ev.get("eventId", "") or "").strip()
                if eid and score > best_score:
                    best_score = score
                    best_eid = eid
    if best_eid:
        print(f"[odds/betfan] fallback matched event_id={best_eid} score={best_score:.2f}")
    return best_eid


def get_odds(match_obj: dict, sport: str) -> dict:
    hint = match_obj.get("hints", {}).get("betfan", {})
    games: list = list(hint.get("games_cache") or [])
    eid = str(hint.get("event_id", "") or "").strip()

    if games:
        odds = extract_altenar_odds(games, match_obj["home"], match_obj["away"])
        if sport == "soccer" and soccer_standard_eight_complete(odds):
            print(f"[odds/betfan] {len(odds)} rynków z cache (komplet core)")
            return odds
        if sport != "soccer" and odds:
            print(f"[odds/betfan] {len(odds)} rynków z cache")
            return odds

    if eid:
        games = _event_detail_games(eid)
        if games:
            odds = extract_altenar_odds(games, match_obj["home"], match_obj["away"])
            print(f"[odds/betfan] /events/{eid} -> {len(odds)} rynkow")
            return odds

    if sport == "soccer":
        fallback_eid = _best_event_id_for_match(match_obj)
        if fallback_eid:
            games = _event_detail_games(fallback_eid)
            if games:
                odds = extract_altenar_odds(games, match_obj["home"], match_obj["away"])
                print(f"[odds/betfan] fallback /events/{fallback_eid} -> {len(odds)} rynkow")
                return odds

    print(f"[odds/betfan] brak kursów dla {match_obj.get('home')} vs {match_obj.get('away')}")
    return {}
