"""
TOTALbet — publiczne API dealer/bdata/v1 (bez Playwright).
Lista: GET .../bet/events/popular-events (paginacja)
Kursy: GET .../bet/events/{uuid} → component_lists[].grid (rynki + kursy)
"""

from __future__ import annotations

import re
from datetime import datetime

import requests

from config import UA
from utils import (
    canonical_outcome_key,
    day_cutoff,
    first_non_empty,
    make_id,
    market_key_for_threshold,
    norm,
    parse_odd,
    parse_ts,
    sanitize_markets,
    sim,
    soccer_discovery_league_allowed,
    strip_accents,
    to_float_threshold,
    valid_match,
)

API_BASE = "https://totalbet.pl/dealer/bdata/v1/bet"

# UUID dyscyplin z /bet/categories?category_type=sport
DISCIPLINE_UUID = {
    "soccer": "ff57b93d-f74c-4015-a23b-e89f68b8d2c9",
    "basketball": "9dd9579a-b12b-4e8a-bb8c-133c3688db7b",
    "tennis": "e893a222-bcd8-4508-844f-467626a8cb03",
}

_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "pl-PL,pl;q=0.9",
    "Origin": "https://www.totalbet.pl",
    "Referer": "https://www.totalbet.pl/",
}


def _get_json(path: str, timeout: int = 45) -> dict | None:
    url = f"{API_BASE}{path}" if path.startswith("/") else f"{API_BASE}/{path}"
    try:
        r = requests.get(url, headers=_HEADERS, timeout=timeout)
        if r.status_code != 200:
            print(f"[totalbet] HTTP {r.status_code} {url[:90]}")
            return None
        return r.json()
    except Exception as e:
        print(f"[totalbet] GET {url[:80]}: {e}")
        return None


def _totalbet_double_chance_key(label: str, home: str, away: str) -> str | None:
    """TOTALbet: „Gospodarz lub remis” zamiast 1X — canonical_outcome_key tego nie rozpoznaje."""
    ok = canonical_outcome_key(label)
    if ok in {"dc_1x", "dc_12", "dc_x2"}:
        return ok
    s = norm(label)
    if " lub " not in s:
        return None
    left, _, right = s.partition(" lub ")
    left, right = left.strip(), right.strip()

    def side(chunk: str) -> str | None:
        if chunk in {"remis", "draw", "x"}:
            return "draw"
        if home and sim(chunk, home) > 0.48:
            return "home"
        if away and sim(chunk, away) > 0.48:
            return "away"
        nh, na = norm(home), norm(away)
        if nh and len(nh) >= 4 and nh[:4] in chunk:
            return "home"
        if na and len(na) >= 4 and na[:4] in chunk:
            return "away"
        return None

    a, b = side(left), side(right)
    if not a or not b:
        return None
    pair = frozenset((a, b))
    if pair == frozenset({"home", "draw"}):
        return "dc_1x"
    if pair == frozenset({"home", "away"}):
        return "dc_12"
    if pair == frozenset({"draw", "away"}):
        return "dc_x2"
    return None


def _totalbet_header_label_norm(s: str) -> str:
    """Jak norm(), ale bez gubienia polskiego ł (w norm() \\u0142 nie jest w [a-z])."""
    t = strip_accents(str(s or "").lower().replace("\u0142", "l").replace("\u0141", "l"))
    t = re.sub(r"[^a-z0-9\s]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _grid_caly_mecz_column(grid) -> int | None:
    """Kolumna „Cały mecz” w nagłówku (DC, BTTS z wieloma połowami) — indeks lub None."""
    if not grid or not isinstance(grid[0], list):
        return None
    header = grid[0]
    for ci, cell in enumerate(header):
        if not isinstance(cell, dict):
            continue
        if (cell.get("type") or "").lower() != "label":
            continue
        tx = _totalbet_header_label_norm(str(cell.get("text") or ""))
        if tx == "caly mecz" or tx.startswith("caly mecz "):
            return ci
    return None


def _iter_event_blocks(ev: dict):
    """component_lists + zagnieżdżone components (TOTALbet często trzyma siatkę głębiej)."""
    seen: set[int] = set()

    def walk(blocks):
        for block in blocks or []:
            if not isinstance(block, dict):
                continue
            bid = id(block)
            if bid in seen:
                continue
            seen.add(bid)
            yield block
            inner = block.get("components")
            if isinstance(inner, list):
                yield from walk(inner)

    yield from walk(ev.get("component_lists"))


def _iter_odds_cells(grid, main_col: int | None) -> list[dict]:
    """
    Z komórki typu outcome z kursami. Gdy main_col ustawione (nagłówek „Cały mecz”),
    bierz tylko tę kolumnę — inaczej mieszają się połowy i psują DC/BTTS.
    """
    out = []
    for row in grid or []:
        if not isinstance(row, list):
            continue
        if main_col is not None and len(row) > main_col:
            cells = [row[main_col]]
        else:
            cells = row
        for cell in cells:
            if not isinstance(cell, dict):
                continue
            if cell.get("odds") is None:
                continue
            if (cell.get("type") or "").lower() in {"text", "label", "empty"}:
                continue
            if (cell.get("type") or "").lower() != "outcome":
                continue
            out.append(cell)
    return out


def _market_type_from_title(title: str) -> str | None:
    tn = norm(title)
    raw_l = str(title or "").lower()
    if (
        "wynik meczu" in tn
        or tn == "mecz"
        or "1x2" in raw_l
        or "match result" in raw_l
        or (tn.startswith("wynik") and "polowa" not in tn and "1 polowa" not in tn)
    ) and "polowa" not in tn:
        return "1x2"
    if ("1 polowa" in tn or "polowa wynik" in tn) and "wynik" in tn:
        return "ht_1x2"
    if (
        "podwojna szansa" in tn
        or "podwojny typ" in tn
        or "double chance" in raw_l
        or "doppelte chance" in raw_l
    ):
        return "dc"
    if (
        "obie druzyny" in tn
        or "oba zespoly" in tn
        or "btts" in tn
        or "both teams" in raw_l
        or "both team" in raw_l
    ):
        if "2.5" in title or "2,5" in title or "&" in title:
            return None
        return "btts"
    # „Total (suma)” → norm „total suma” (bez słowa „goli” w tytule)
    if raw_l.startswith("total") and "suma" in raw_l and "polowa" not in tn:
        return "ou"
    if (
        (
            "liczba goli" in tn
            or "gole powyzej" in tn
            or "powyzej ponizej" in tn
            or "over under" in raw_l
            or "over/under" in raw_l.replace(" ", "")
            or ("total" in tn and "goal" in tn)
            or ("suma" in tn and "goli" in tn)
            or "bramek w meczu" in tn
            or ("liczba" in tn and "bramek" in tn)
            or "number of goals" in raw_l
        )
        and "polowa" not in tn
    ):
        return "ou"
    return None


def _parse_event_markets(ev: dict, home: str, away: str, sport: str) -> dict:
    markets: dict = {}
    for block in _iter_event_blocks(ev):
        title = str(block.get("name") or block.get("title") or "")
        mk = _market_type_from_title(title)
        if not mk:
            continue
        grid = block.get("grid")
        main_col = _grid_caly_mecz_column(grid) if mk in {"dc", "btts"} else None
        cells = _iter_odds_cells(grid, main_col)
        if not cells:
            continue

        if mk in {"1x2", "ht_1x2"}:
            parsed = {}
            for c in cells:
                label = str(c.get("name") or "").strip()
                price = parse_odd(c.get("odds"))
                if not label or price is None:
                    continue
                ok = canonical_outcome_key(label, home, away)
                if ok in {"home", "draw", "away"}:
                    parsed[ok] = price
            if {"home", "away"} <= set(parsed) and mk not in markets:
                markets[mk] = parsed
            continue

        if mk == "dc":
            parsed = {}
            for c in cells:
                label = str(c.get("name") or "").strip()
                price = parse_odd(c.get("odds"))
                if not label or price is None:
                    continue
                ok = _totalbet_double_chance_key(label, home, away)
                if ok in {"dc_1x", "dc_12", "dc_x2"}:
                    parsed[ok] = price
            if parsed and "dc" not in markets:
                markets["dc"] = parsed
            continue

        if mk == "btts":
            parsed = {}
            for c in cells:
                label = str(c.get("name") or "").strip()
                price = parse_odd(c.get("odds"))
                if not label or price is None:
                    continue
                ok = canonical_outcome_key(label)
                if ok in {"yes", "no"}:
                    parsed[ok] = price
            if {"yes", "no"} <= set(parsed) and "btts" not in markets:
                markets["btts"] = parsed
            continue

        if mk == "ou":
            by_thresh: dict[float, dict] = {}
            for c in cells:
                label = str(c.get("name") or "").strip()
                price = parse_odd(c.get("odds"))
                if not label or price is None:
                    continue
                ll = norm(label)
                direction = None
                if ll.startswith(("powyzej", "ponad", "over")):
                    direction = "over"
                elif ll.startswith(("ponizej", "mniej", "under")):
                    direction = "under"
                if not direction:
                    continue
                t = to_float_threshold(label)
                if t is None:
                    continue
                by_thresh.setdefault(t, {})[direction] = price
            for t, sides in by_thresh.items():
                if not (sides.get("over") and sides.get("under")):
                    continue
                key = market_key_for_threshold("ou", t)
                if key and key not in markets:
                    markets[key] = {"over": sides["over"], "under": sides["under"]}
            continue

    if sport == "basketball":
        for block in _iter_event_blocks(ev):
            title = str(block.get("name") or block.get("title") or "")
            tn = norm(title)
            cells = _iter_odds_cells(block.get("grid"), None)
            if not cells:
                continue
            if ("zwyciezca" in tn and "mecz" in tn) or tn == "zwyciezca":
                parsed = {}
                for c in cells:
                    label = str(c.get("name") or "").strip()
                    price = parse_odd(c.get("odds"))
                    if not label or price is None:
                        continue
                    ok = canonical_outcome_key(label, home, away)
                    if ok in {"home", "away"}:
                        parsed[ok] = price
                if {"home", "away"} <= set(parsed) and "ml" not in markets:
                    markets["ml"] = parsed

    return sanitize_markets(markets)


def _discover_sync(sport: str, days: int) -> list:
    disc = DISCIPLINE_UUID.get(sport)
    if not disc:
        return []

    now = datetime.now()
    cutoff = day_cutoff(days)
    collected: list = []
    page = 1

    while page <= 40:
        payload = _get_json(
            f"/events?discipline_uuid={disc}&type=prematch&page={page}&per_page=50",
            timeout=55,
        )
        if not isinstance(payload, dict):
            break
        events = (payload.get("data") or {}).get("events") or []
        if not isinstance(events, list) or not events:
            break

        for ev in events:
            if not isinstance(ev, dict):
                continue
            if ev.get("discipline_uuid") != disc:
                continue

            parts = ev.get("participants") or []
            if len(parts) != 2:
                continue
            home = str(parts[0].get("name", "")).strip()
            away = str(parts[1].get("name", "")).strip()
            if not valid_match(home, away):
                continue

            dt = parse_ts(ev.get("start_at"))
            if dt and (dt < now or dt > cutoff):
                continue

            league = first_non_empty(
                (ev.get("tournament") or {}).get("name"),
                (ev.get("category") or {}).get("name"),
                "",
            )
            if sport == "soccer" and not soccer_discovery_league_allowed(league):
                continue

            uid = str(ev.get("uuid") or "").strip()
            if not uid:
                continue

            collected.append(
                {
                    "id": make_id(home, away, sport, dt),
                    "home": home,
                    "away": away,
                    "league": league or "",
                    "dt": dt.isoformat() if dt else "",
                    "sport": sport,
                    "hints": {"totalbet": {"event_uuid": uid}},
                }
            )

        page += 1

    dedup: dict = {}
    for m in collected:
        mid = m["id"]
        if mid not in dedup:
            dedup[mid] = m

    out = sorted(dedup.values(), key=lambda x: x.get("dt", ""))
    print(f"[discover/totalbet] unikalnych: {len(out)} (sport={sport}, dni={days})")
    return out


async def discover(sport: str, days: int) -> list:
    return _discover_sync(sport, days)


def get_odds(match_obj: dict, sport: str) -> dict:
    uid = str(
        (match_obj.get("hints") or {}).get("totalbet", {}).get("event_uuid") or ""
    ).strip()
    if not uid:
        print(f"[odds/totalbet] brak event_uuid dla {match_obj.get('home')}")
        return {}

    payload = _get_json(f"/events/{uid}", timeout=60)
    if not isinstance(payload, dict):
        return {}
    ev = (payload.get("data") or {}).get("event") or {}
    if not isinstance(ev, dict):
        return {}

    parts = ev.get("participants") or []
    home = match_obj.get("home", "")
    away = match_obj.get("away", "")
    if len(parts) == 2:
        home = str(parts[0].get("name", "")).strip() or home
        away = str(parts[1].get("name", "")).strip() or away

    odds = _parse_event_markets(ev, home, away, sport)
    print(f"[odds/totalbet] {len(odds)} rynków: {list(odds.keys())}")
    return odds
