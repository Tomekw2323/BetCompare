"""
scrapers/etoto.py — Etoto

API: GET https://api.etoto.pl/rest/market/categories/multi/{ids}/events
Zwraca listę meczów z kursami w formacie Altenar.

IDs kategorii (piłka nożna):
  3291  = Kwal. MŚ Europa
  787   = Premier League
  956   = La Liga
  5546  = Bundesliga
  5578  = Serie A
  5544  = Ligue 1
  5605  = Ekstraklasa
  2226  = Liga Mistrzów
  1219  = NBA
  549   = Tenis ATP
  1312  = Tenis WTA
  (+ inne z URL-a: 26113,36458,626,27135)
"""

import re
from datetime import datetime

import requests
from playwright.async_api import async_playwright

from scrapers.fuksiarz import extract_altenar_odds
from config import ARGS, UA
from browser import make_ctx, click_cookies
from store import store_get, store_upsert
from utils import (
    valid_match, parse_ts, make_id, day_cutoff,
    slug_pl, sim, norm, safe_json_loads, first_non_empty,
    soccer_standard_eight_complete,
    soccer_discovery_league_allowed,
)

ETOTO_BASE = "https://www.etoto.pl"
ETOTO_API  = "https://api.etoto.pl/rest/market/categories/multi"

# Kategorie piłki nożnej — tylko Top5 + Liga Mistrzów (aktualne ID Etoto)
# 206=Premier League, 1165=LaLiga, 847=Bundesliga, 210=Serie A, 350=Ligue 1, 281=Liga Mistrzów
SOCCER_CATEGORY_IDS = "206,1165,847,210,350,281"

# Mapowanie sport → IDs
SPORT_CATEGORY_IDS = {
    "soccer":     SOCCER_CATEGORY_IDS,
    "basketball": "1219",        # NBA
    "tennis":     "549,1312",   # ATP + WTA
}

_ETOTO_REQ_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "pl-PL,pl;q=0.9",
    "Referer": f"{ETOTO_BASE}/",
    "Request-Language": "pl",
}

# Poniżej tej liczby `eventGames` endpoint /events/{id} zwykle zwraca tylko boost/specjal — trzeba innego eventId
_MIN_ETOTO_GAMES = 25


def _etoto_http_event_games(event_id: str) -> list:
    """GET /rest/market/events/{id} → eventGames (synchronicznie)."""
    if not event_id:
        return []
    url = f"https://api.etoto.pl/rest/market/events/{event_id}"
    try:
        r = requests.get(url, headers=_ETOTO_REQ_HEADERS, timeout=35)
        if r.status_code != 200:
            return []
        payload = safe_json_loads(r.text)
        if not isinstance(payload, dict):
            return []
        data = payload.get("data", payload)
        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict):
            return []
        games = data.get("eventGames") or []
        return games if isinstance(games, list) else []
    except Exception as e:
        print(f"[odds/etoto] http events/{event_id}: {e}")
        return []


def _etoto_participants(ev: dict) -> tuple[str, str]:
    home, away = "", ""
    participants = sorted(
        ev.get("participants", []),
        key=lambda x: x.get("number", x.get("order", 0)),
    )
    if len(participants) >= 2:
        home = str(participants[0].get("name", "")).strip()
        away = str(participants[1].get("name", "")).strip()
    if not home:
        name = str(ev.get("eventName", ev.get("name", "")))
        for sep in [" - ", " vs ", " – ", " v "]:
            if sep in name:
                home, away = [x.strip() for x in name.split(sep, 1)]
                break
    return home, away


def _etoto_team_match(a: str, b: str) -> bool:
    """
    Łagodniejsze dopasowanie nazw drużyn:
    - skróty (PSG) do pełnej nazwy (Paris Saint-Germain),
    - fragmenty (Bayern) do pełnej nazwy (Bayern Monachium),
    - klasyczne sim().
    """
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


def _etoto_catalog_best_event_id(match_obj: dict, sport: str) -> str | None:
    """
    Szuka eventId z listy multi/.../events z największą liczbą eventGames
    dla tych samych drużyn (unika zdublowanych ID typu tylko „Etoto Boost”).
    """
    cat = SPORT_CATEGORY_IDS.get(sport, SOCCER_CATEGORY_IDS)
    url = f"{ETOTO_API}/{cat}/events"
    try:
        r = requests.get(url, headers=_ETOTO_REQ_HEADERS, timeout=40)
        if r.status_code != 200:
            return None
        payload = safe_json_loads(r.text)
        events = _deep_find_events(payload)
        if not events and isinstance(payload, dict):
            events = payload.get("data") or []
        if not isinstance(events, list):
            return None
    except Exception as e:
        print(f"[odds/etoto] catalog GET error: {e}")
        return None

    mh, ma = match_obj.get("home", ""), match_obj.get("away", "")
    best_id, best_n, best_sc = None, 0, 0.0
    for ev in events:
        if not isinstance(ev, dict):
            continue
        h, a = _etoto_participants(ev)
        if not valid_match(h, a):
            continue
        d = sim(mh, h) * 0.5 + sim(ma, a) * 0.5
        s = sim(mh, a) * 0.5 + sim(ma, h) * 0.5
        sc = max(d, s)
        if not (
            (_etoto_team_match(mh, h) and _etoto_team_match(ma, a))
            or (_etoto_team_match(mh, a) and _etoto_team_match(ma, h))
            or sc >= 0.62
        ):
            continue
        ng = len(ev.get("eventGames") or [])
        if ng > best_n or (ng == best_n and sc > best_sc):
            best_n, best_sc, best_id = ng, sc, str(ev.get("eventId", ev.get("id", "")) or "")
    if best_id:
        print(f"[odds/etoto] catalog resolved event_id={best_id} ({best_n} games in list, score={best_sc:.2f})")
    return best_id or None


def _etoto_persist_event_id(match_mid: str, new_eid: str) -> None:
    row = store_get(match_mid)
    if not row or not new_eid:
        return
    et = dict((row.get("hints") or {}).get("etoto") or {})
    if et.get("event_id") == new_eid:
        return
    et["event_id"] = str(new_eid)
    store_upsert({"id": match_mid, "hints": {"etoto": et}})


# ── Parser odpowiedzi API ─────────────────────────────────────────────────────

def _parse_events_response(data, now: datetime, cutoff: datetime, sport: str) -> list:
    """
    Parsuje odpowiedź /events API Etoto.
    Format: lista eventów z participants[], eventGames[], eventStart itp.
    """
    matches = []

    # Odpowiedź może być listą lub słownikiem z kluczem data/events
    events = []
    if isinstance(data, list):
        events = data
    elif isinstance(data, dict):
        for key in ("data", "events", "items", "results", "eventList"):
            if isinstance(data.get(key), list):
                events = data[key]
                break
        if not events:
            # Rekurencyjnie szukaj list
            for val in data.values():
                if isinstance(val, list) and len(val) > 0 and isinstance(val[0], dict):
                    events = val
                    break

    for ev in events:
        if not isinstance(ev, dict):
            continue

        # Drużyny
        participants = sorted(
            ev.get("participants", []),
            key=lambda x: x.get("number", x.get("order", 0))
        )
        home, away = "", ""
        if len(participants) >= 2:
            home = str(participants[0].get("name", "")).strip()
            away = str(participants[1].get("name", "")).strip()

        if not home:
            name = str(ev.get("eventName", ev.get("name", "")))
            for sep in [" - ", " vs ", " – ", " v "]:
                if sep in name:
                    home, away = [x.strip() for x in name.split(sep, 1)]
                    break

        if not valid_match(home, away):
            continue

        # Data
        dt = parse_ts(ev.get("eventStart") or ev.get("startDate") or ev.get("date"))
        if dt and (dt < now or dt > cutoff):
            continue

        # Liga
        league = first_non_empty(
            ev.get("category3Name"), ev.get("leagueName"),
            ev.get("category2Name"), ev.get("tournamentName"), ""
        )
        if sport == "soccer" and not soccer_discovery_league_allowed(league):
            continue

        # Kursy (eventGames)
        games_cache = ev.get("eventGames", [])

        # Event ID i URL meczu
        event_id = str(ev.get("eventId", ev.get("id", "")))
        event_slug = ev.get("eventSlug", ev.get("slug", ""))
        if not event_slug:
            h = slug_pl(home)
            a = slug_pl(away)
            event_slug = f"{h}-{a}"
        # URL: nie znamy country/league slug, więc użyjemy event_id do fallback
        match_url = f"{ETOTO_BASE}/zaklady-bukmacherskie/pilka-nozna/{event_slug}/{event_id}" if event_id else ""

        mid = make_id(home, away, sport, dt)
        matches.append({
            "id":     mid,
            "home":   home,
            "away":   away,
            "league": league or "",
            "dt":     dt.isoformat() if dt else "",
            "sport":  sport,
            "hints": {
                "etoto": {
                    "event_id":    event_id,
                    "match_url":   match_url,
                    "games_cache": games_cache,
                }
            },
        })

    return matches


def _deep_find_events(obj, depth=0) -> list:
    """Rekurencyjnie szuka list eventów w zagnieżdżonym JSON."""
    if depth > 6:
        return []
    if isinstance(obj, list):
        # Sprawdź czy to lista eventów
        if obj and isinstance(obj[0], dict) and any(
            k in obj[0] for k in ("eventId", "participants", "eventStart", "eventName")
        ):
            return obj
        result = []
        for item in obj:
            result.extend(_deep_find_events(item, depth + 1))
        return result
    if isinstance(obj, dict):
        # Sprawdź bezpośrednio
        for key in ("data", "events", "items", "results", "eventList", "matches"):
            val = obj.get(key)
            if isinstance(val, list) and val:
                found = _deep_find_events(val, depth + 1)
                if found:
                    return found
        result = []
        for val in obj.values():
            if isinstance(val, (dict, list)):
                result.extend(_deep_find_events(val, depth + 1))
        return result
    return []


# ── Discovery ─────────────────────────────────────────────────────────────────

async def _discover_etoto(sport: str, days: int) -> list:
    """
    Pobiera mecze przez API /events z nagłówkami przeglądarki.
    Używa Playwright żeby mieć poprawne cookies/session.
    """
    now = datetime.now()
    cutoff = day_cutoff(days)

    category_ids = SPORT_CATEGORY_IDS.get(sport, SOCCER_CATEGORY_IDS)
    api_url = f"{ETOTO_API}/{category_ids}/events"

    print(f"[discover/etoto] calling API: {api_url[:80]}")

    collected = []

    async def on_resp(r):
        try:
            if r.status != 200:
                return
            ct = (r.headers.get("content-type", "") or "").lower()
            if "json" not in ct:
                return
            url = r.url
            if "api.etoto.pl" not in url:
                return
            if "/events" not in url and "/major" not in url:
                return
            body = await r.body()
            if not body or len(body) < 100:
                return
            payload = safe_json_loads(body.decode("utf-8", "ignore"))
            if payload is not None:
                collected.append({"url": url, "data": payload})
                print(f"[discover/etoto] captured {len(body)}B from {url[:70]}")
        except Exception:
            pass

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()
        page.on("response", on_resp)
        try:
            # Wejdź na stronę żeby zdobyć cookies/session
            await page.goto("https://www.etoto.pl/pilka-nozna/", wait_until="domcontentloaded", timeout=30000)
            await click_cookies(page)
            await page.wait_for_timeout(3000)

            # Bezpośrednie wywołanie API przez fetch z kontekstu strony
            result = await page.evaluate(f"""
                async () => {{
                    try {{
                        const r = await fetch('{api_url}', {{
                            method: 'GET',
                            headers: {{
                                'Accept': 'application/json, text/javascript, */*; q=0.01',
                                'Accept-Language': 'pl-PL,pl;q=0.9',
                                'Request-Language': 'pl',
                                'X-Requested-With': 'XMLHttpRequest',
                                'Referer': 'https://www.etoto.pl/',
                            }},
                            credentials: 'include',
                        }});
                        const text = await r.text();
                        return {{ status: r.status, body: text }};
                    }} catch(e) {{
                        return {{ error: e.toString() }};
                    }}
                }}
            """)

            if result and result.get("status") == 200:
                payload = safe_json_loads(result.get("body", ""))
                if payload is not None:
                    collected.append({"url": api_url, "data": payload, "direct": True})
                    print(f"[discover/etoto] direct API call OK, {len(result.get('body',''))}B")
            else:
                print(f"[discover/etoto] direct API: {result}")

            # Dodatkowe czekanie na XHR
            await page.wait_for_timeout(3000)

        finally:
            try:
                page.remove_listener("response", on_resp)
            except Exception:
                pass
            await page.close()
            await ctx.close()
            await browser.close()

    # Parsuj zebrane odpowiedzi
    all_matches = []
    for item in collected:
        data = item.get("data")
        # Szukaj eventów rekurencyjnie
        events = _deep_find_events(data)
        if events:
            print(f"[discover/etoto] found {len(events)} events in {item['url'][:60]}")
            parsed = _parse_events_response(events, now, cutoff, sport)
            all_matches.extend(parsed)
        else:
            # Spróbuj bezpośrednio
            parsed = _parse_events_response(data, now, cutoff, sport)
            if parsed:
                all_matches.extend(parsed)

    # Deduplikacja — preferuj wpis z dłuższym games_cache (pełniejsze eventGames z API)
    deduped = {}
    for m in all_matches:
        mid = m["id"]
        if mid not in deduped:
            deduped[mid] = m
        else:
            old_n = len((deduped[mid].get("hints", {}).get("etoto") or {}).get("games_cache") or [])
            new_n = len((m.get("hints", {}).get("etoto") or {}).get("games_cache") or [])
            if new_n > old_n:
                deduped[mid] = m

    result_list = sorted(deduped.values(), key=lambda x: x.get("dt", ""))
    print(f"[discover/etoto] {len(result_list)} unique matches (cutoff: days={days})")
    return result_list


async def discover(sport: str, days: int) -> list:
    return await _discover_etoto(sport, days)


# ── Kursy ─────────────────────────────────────────────────────────────────────

async def get_odds(match_obj: dict, sport: str) -> dict:
    """
    Kursy z /rest/market/events/{event_id} (HTTP).
    Ten sam mecz może mieć kilka eventId w Altenarze — zły ID zwraca tylko „Boost” (1 gra).
    Wtedy szukamy właściwego ID w liście multi/.../events po nazwach drużyn.
    """
    hint = match_obj.get("hints", {}).get("etoto", {})
    event_id = str(hint.get("event_id", "") or "").strip()
    games_cache = hint.get("games_cache", []) or []

    if games_cache and sport == "soccer":
        odds_cached = extract_altenar_odds(games_cache, match_obj["home"], match_obj["away"])
        if soccer_standard_eight_complete(odds_cached):
            print(f"[odds/etoto] {len(odds_cached)} markets from cache (standard eight)")
            return odds_cached
        print(f"[odds/etoto] cache incomplete ({list(odds_cached.keys())}), fetching via HTTP")
    elif games_cache:
        odds_cached = extract_altenar_odds(games_cache, match_obj["home"], match_obj["away"])
        if odds_cached:
            print(f"[odds/etoto] {len(odds_cached)} markets from cache (non-soccer)")
            return odds_cached

    games: list = []
    eid = event_id
    if eid:
        games = _etoto_http_event_games(eid)
        if games:
            print(f"[odds/etoto] /events/{eid} -> {len(games)} games")

    if len(games) < _MIN_ETOTO_GAMES:
        cat_eid = _etoto_catalog_best_event_id(match_obj, sport)
        if cat_eid:
            g2 = _etoto_http_event_games(cat_eid)
            if len(g2) > len(games):
                games, eid = g2, cat_eid
                print(f"[odds/etoto] using catalog event_id={eid} -> {len(games)} games")
                _etoto_persist_event_id(match_obj["id"], eid)

    if not eid and len(games) < _MIN_ETOTO_GAMES:
        print("[odds/etoto] no event_id, running discovery...")
        try:
            fresh = await _discover_etoto(sport, days=4)
            best, best_score = None, 0.0
            for fm in fresh:
                score = (sim(match_obj["home"], fm["home"]) * 0.5 +
                         sim(match_obj["away"], fm["away"]) * 0.5)
                if score > best_score:
                    best_score, best = score, fm
            if best and best_score > 0.6:
                eid = str((best.get("hints", {}).get("etoto") or {}).get("event_id", "") or "")
                if eid:
                    games = _etoto_http_event_games(eid)
                    print(f"[odds/etoto] discovery event_id={eid} -> {len(games)} games")
        except Exception as ex:
            print(f"[odds/etoto] discovery error: {ex}")

    if len(games) < _MIN_ETOTO_GAMES and games_cache:
        games = list(games_cache)
        print(f"[odds/etoto] fallback games_cache -> {len(games)} games")

    if not games:
        print("[odds/etoto] no games — empty result")
        return {}

    odds = extract_altenar_odds(games, match_obj["home"], match_obj["away"])
    print(f"[odds/etoto] {len(odds)} markets: {list(odds.keys())}")
    return odds
