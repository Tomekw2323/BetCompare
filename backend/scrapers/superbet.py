"""
scrapers/superbet.py — Superbet PL

API: production-superbet-offer-pl.freetls.fastly.net/v2/pl-PL/events/by-date
  ?currentStatus=active&offerState=prematch&sportId=5&...

Struktura eventu:
  eventId, matchName ("Dom·Gość"), matchDate ("YYYY-MM-DD HH:MM:SS"),
  matchTimestamp (Unix ms), sportId, odds: [{marketName, code, price}]

Rynki w listingu: tylko "preselected" (1x2 "Mecz", kody: "1"/"0"/"2").
Pełne odds — osobne wywołanie get_odds przez intercept_json.
"""
from datetime import datetime
from urllib.parse import urljoin

from playwright.async_api import async_playwright

from browser import make_ctx, intercept_json, click_cookies
from config import ARGS, LIST_URLS
from utils import (
    valid_match,
    parse_ts,
    make_id,
    day_cutoff,
    norm,
    parse_odd,
    sanitize_markets,
    to_float_threshold,
    market_key_for_threshold,
    safe_json_loads,
)

BASE_URL = "https://superbet.pl"

# sport → sportId Superbetu
SPORT_IDS = {"soccer": 5, "basketball": 6, "tennis": 7}


def _split_match_name(match_name: str) -> tuple[str, str]:
    """matchName w Superbecie używa znaku · (U+00B7) jako separatora."""
    for sep in ("\u00b7", " - ", " vs ", " – "):
        if sep in match_name:
            parts = match_name.split(sep, 1)
            return parts[0].strip(), parts[1].strip()
    return "", ""


def _market_key_from_name(mn: str) -> str | None:
    if mn in {"mecz", "wynik meczu", "match", "1x2", "match result", "match betting"}:
        return "1x2"
    if "podwójna" in mn or "podwojna" in mn or "double chance" in mn:
        return "dc"
    if ("obie" in mn and ("strzela" in mn or "strzelą" in mn)) or "btts" in mn or "both teams" in mn:
        # BTTS czysty — bez "& powyżej 2.5 gola" itd.
        if "2.5" in mn or "2,5" in mn or "&" in mn:
            return None
        return "btts"
    if (
        "liczba goli" in mn
        or "total goals" in mn
        or "gole w meczu" in mn
        or mn == "suma goli"
        or mn.startswith("suma goli ")
    ):
        return "ou"
    return None


def _code_to_outcome(mk: str, code: str, oname: str) -> str | None:
    """Mapuje code/name outcomu Superbetu na nasz klucz kanoniczny."""
    c = str(code).strip().upper()
    n = str(oname).lower()
    if mk == "1x2":
        if c == "1": return "home"
        if c in {"0", "X"}: return "draw"
        if c == "2": return "away"
    if mk == "dc":
        if c == "1X" or c == "10": return "dc_1x"
        if c == "12": return "dc_12"
        if c in {"X2", "02"}: return "dc_x2"
    if mk == "btts":
        if "tak" in n or "yes" in n: return "yes"
        if "nie" in n or "no" in n: return "no"
    if mk == "ou":
        if "over" in n or "ponad" in n or "powyżej" in n: return "over"
        if "under" in n or "poniżej" in n: return "under"
    return None


def _parse_superbet_odds(odds_list: list, home: str, away: str) -> dict:
    """Konwertuje płaską listę odds Superbetu na nasz format rynków."""
    # Grupuj po marketName — pomijaj kombinowane zakłady (zawierają ";")
    from collections import defaultdict
    by_market: dict[str, list] = defaultdict(list)
    for o in odds_list:
        if not isinstance(o, dict):
            continue
        raw_mn = str(o.get("marketName", "") or "")
        if ";" in raw_mn:  # kombinowany/boosterowy zakład
            continue
        mn = norm(raw_mn)
        if mn:
            by_market[mn].append(o)

    markets: dict[str, dict] = {}
    for mn, outs in by_market.items():
        base_mk = _market_key_from_name(mn)
        if base_mk is None:
            continue

        # O/U goli — jedna grupa „Liczba goli” ma wiele par (1.5, 2.5, 3.5…)
        if base_mk == "ou":
            by_thresh: dict[float, dict[str, float]] = {}
            for o in outs:
                oname = str(o.get("name", "") or "")
                if ";" in oname or "mecz" in norm(oname) or "&" in oname:
                    continue
                price = parse_odd(o.get("price"))
                if price is None:
                    continue
                t = to_float_threshold(oname)
                if t is None:
                    continue
                mk_ou = market_key_for_threshold("ou", t)
                if mk_ou is None:
                    continue
                ol = norm(oname)
                side = _code_to_outcome("ou", str(o.get("code", "") or ""), oname)
                if side not in ("over", "under"):
                    if ol.startswith(("wiecej niz", "wiecej", "ponad", "powyzej")):
                        side = "over"
                    elif ol.startswith(("mniej niz", "mniej", "ponizej")):
                        side = "under"
                if side not in ("over", "under"):
                    continue
                by_thresh.setdefault(t, {})[side] = price

            ou_std = {0.5, 1.5, 2.5, 3.5, 4.5}
            for t, pmap in sorted(by_thresh.items()):
                if t not in ou_std:
                    continue
                mk_ou = market_key_for_threshold("ou", t)
                if mk_ou is None or mk_ou in markets:
                    continue
                if {"over", "under"} <= set(pmap):
                    if any(p > 6.0 for p in pmap.values()):
                        continue
                    markets[mk_ou] = {"over": pmap["over"], "under": pmap["under"]}
            continue

        mk = base_mk
        if mk in markets:
            continue

        out_map: dict[str, float] = {}
        for o in outs:
            code = str(o.get("code", "") or "")
            oname = str(o.get("name", "") or "")
            price = parse_odd(o.get("price"))
            if price is None:
                continue
            ok = _code_to_outcome(mk, code, oname)
            if ok:
                out_map[ok] = price

        if out_map:
            markets[mk] = out_map

    return sanitize_markets(markets)


def _extract_events(payloads: list[dict], now: datetime, cutoff: datetime, sport: str) -> list:
    """Wyciąga eventy z przechwyconych payloadów Superbetu."""
    sport_id = SPORT_IDS.get(sport, 5)
    events = []

    for pack in payloads:
        url = pack.get("url", "")
        if "events/by-date" not in url:
            continue
        data = pack.get("data")
        if not isinstance(data, dict):
            continue
        event_list = data.get("data")
        if not isinstance(event_list, list):
            continue

        for ev in event_list:
            if not isinstance(ev, dict):
                continue
            if ev.get("sportId") != sport_id:
                continue

            home, away = _split_match_name(str(ev.get("matchName", "") or ""))
            if not valid_match(home, away):
                continue

            # Data: unixDateMillis (Unix ms, rzeczywisty czas startu) lub matchDate
            dt = parse_ts(ev.get("unixDateMillis") or ev.get("matchDate"))
            if not dt or dt < now or dt > cutoff:
                continue

            event_id = str(ev.get("eventId", "") or "")
            # Preselected odds (tylko 1x2 "Mecz")
            odds_cache = ev.get("odds") or []

            mid = make_id(home, away, sport, dt)
            events.append({
                "id":     mid,
                "home":   home,
                "away":   away,
                "league": "",  # listing nie podaje nazwy ligi
                "dt":     dt.isoformat(),
                "sport":  sport,
                "hints": {
                    "superbet": {
                        "event_id":   event_id,
                        "odds_cache": odds_cache,
                    }
                },
            })

    return events


_API_BASE = "https://production-superbet-offer-pl.freetls.fastly.net"


def _extract_events_raw(event_list: list, now: datetime, cutoff: datetime, sport: str) -> list:
    """Przetwarza surową listę eventów z API (nie przez intercept_json)."""
    sport_id = SPORT_IDS.get(sport, 5)
    events = []
    for ev in event_list:
        if not isinstance(ev, dict):
            continue
        if ev.get("sportId") != sport_id:
            continue
        home, away = _split_match_name(str(ev.get("matchName", "") or ""))
        if not valid_match(home, away):
            continue
        dt = parse_ts(ev.get("unixDateMillis") or ev.get("matchDate"))
        if not dt or dt < now or dt > cutoff:
            continue
        event_id = str(ev.get("eventId", "") or "")
        odds_cache = ev.get("odds") or []
        mid = make_id(home, away, sport, dt)
        events.append({
            "id":     mid,
            "home":   home,
            "away":   away,
            "league": "",
            "dt":     dt.isoformat(),
            "sport":  sport,
            "hints": {
                "superbet": {
                    "event_id":   event_id,
                    "odds_cache": odds_cache,
                }
            },
        })
    return events


_API_BASE = "https://production-superbet-offer-pl.freetls.fastly.net"


async def discover(sport: str, days: int) -> list:
    now = datetime.now()
    cutoff = day_cutoff(days)
    url = LIST_URLS["superbet"][sport]
    sport_id = SPORT_IDS.get(sport, 5)

    start_str = now.strftime("%Y-%m-%d %H:%M:%S")
    end_str   = cutoff.strftime("%Y-%m-%d %H:%M:%S")
    api_url = (
        f"{_API_BASE}/v2/pl-PL/events/by-date"
        f"?currentStatus=active&offerState=prematch"
        f"&startDate={start_str}&endDate={end_str}&sportId={sport_id}"
    )

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await click_cookies(page)
            await page.wait_for_timeout(2000)
            raw = await page.evaluate(f"""
                async () => {{
                    const resp = await fetch({repr(api_url)}, {{
                        headers: {{ Accept: 'application/json' }}
                    }});
                    const data = await resp.json();
                    return data.data || [];
                }}
            """)
        except Exception as e:
            print(f"[discover/superbet] error: {e}")
            raw = []
        finally:
            await page.close()
            await ctx.close()
            await browser.close()

    if not isinstance(raw, list):
        print(f"[discover/superbet] unexpected type: {type(raw)}")
        return []

    print(f"[discover/superbet] API returned {len(raw)} events")
    events = _extract_events_raw(raw, now, cutoff, sport)
    print(f"[discover/superbet] extracted {len(events)} raw events")

    dedup: dict[str, dict] = {}
    for e in events:
        mid = e["id"]
        if mid not in dedup:
            dedup[mid] = e
        else:
            existing = len((dedup[mid].get("hints", {}).get("superbet") or {}).get("odds_cache", []))
            incoming = len((e.get("hints", {}).get("superbet") or {}).get("odds_cache", []))
            if incoming > existing:
                dedup[mid] = e

    result = sorted(dedup.values(), key=lambda x: x.get("dt", ""))
    print(f"[discover/superbet] {len(result)} unique matches (cutoff: days={days})")
    return result


async def get_odds(match_obj: dict, sport: str) -> dict:
    hint = (match_obj.get("hints") or {}).get("superbet") or {}
    home = match_obj.get("home", "")
    away = match_obj.get("away", "")

    event_id = str(hint.get("event_id", "") or "")
    if not event_id:
        return {}

    # Pełne rynki przez endpoint /v2/pl-PL/events/{id}?offerState=prematch
    api_url = f"{_API_BASE}/v2/pl-PL/events/{event_id}?offerState=prematch"
    print(f"[odds/superbet] fetching event {event_id}")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()
        try:
            await page.goto(LIST_URLS["superbet"][sport], wait_until="domcontentloaded", timeout=25000)
            await click_cookies(page)
            await page.wait_for_timeout(1500)

            result = await page.evaluate(f"""
                async () => {{
                    try {{
                        const r = await fetch({repr(api_url)}, {{
                            headers: {{ Accept: 'application/json' }},
                        }});
                        const data = await r.json();
                        const ev = (data.data || [])[0] || {{}};
                        return {{ status: r.status, odds: ev.odds || [] }};
                    }} catch(e) {{
                        return {{ error: e.toString() }};
                    }}
                }}
            """)
        except Exception as e:
            print(f"[odds/superbet] error: {e}")
            return {}
        finally:
            await page.close()
            await ctx.close()
            await browser.close()

    if not result or result.get("error") or result.get("status") != 200:
        print(f"[odds/superbet] API error: {result}")
        return {}

    odds_list = result.get("odds") or []
    if not isinstance(odds_list, list):
        return {}

    markets = _parse_superbet_odds(odds_list, home, away)
    print(f"[odds/superbet] {len(markets)} markets from API")
    return markets
