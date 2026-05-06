"""
scrapers/efortuna.py — eFortuna

Metoda:  XHR interception na liście meczów → fixture ID →
         GET https://api.efortuna.pl/offer/markets/api/v1_0/fixture/{id}/markets
Format:  JSON lista rynków [{marketTypeName, outcomes:[{longName, odds}]}]
Rynki:   1X2, DC, BTTS, HT 1X2, O/U 0.5–5.5 (próg w tekście outcome)
"""

from datetime import datetime

from playwright.async_api import async_playwright

from config import ARGS, LIST_URLS, SPORT_SLUG
from browser import make_ctx, intercept_json, click_cookies
from utils import (
    norm, sim, parse_odd, safe_json_loads, parse_ts, day_cutoff, make_id, valid_match,
    canonical_outcome_key, sanitize_markets,
    to_float_threshold, market_key_for_threshold,
    first_non_empty,
    soccer_discovery_league_allowed,
)
from store import store_upsert  # FIX #9: używaj store_upsert zamiast bezpośredniego zapisu


def extract_efortuna_odds(markets_list: list, home: str, away: str) -> dict:
    """
    Parsuje pełną listę rynków z endpointu /markets.
    Próg O/U jest zakodowany w tekście outcome, nie w nazwie rynku.
    """
    result = {}

    for market in markets_list:
        if not isinstance(market, dict):
            continue

        mname = str(first_non_empty(
            market.get("marketTypeName"), market.get("name"), ""
        )).strip()
        ml = norm(mname)

        # Pomiń rynki zawodnicze i specjalne
        if any(x in ml for x in [
            "zawodnik", "strzelec", "kartk", "strzal",
            "faul", "asyst", "rezerwow", "strzeli gola w obu",
        ]):
            continue

        raw = {}
        for outcome in market.get("outcomes") or []:
            oname = str(first_non_empty(
                outcome.get("longName"), outcome.get("name"), ""
            )).replace("\xa0", " ").strip()
            price = parse_odd(outcome.get("odds"))
            if oname and price is not None:
                raw[oname] = price

        if len(raw) < 2:
            continue

        if ml in {"wynik meczu", "1x2"}:
            if "1x2" not in result:
                parsed = {
                    canonical_outcome_key(on, home, away): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on, home, away) in {"home", "draw", "away"}
                }
                if {"home", "away"} <= set(parsed):
                    result["1x2"] = parsed
            continue

        if "podwojna szansa" in ml or "dwojtyp" in ml:
            if "dc" not in result:
                parsed = {
                    canonical_outcome_key(on): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on) in {"dc_1x", "dc_12", "dc_x2"}
                }
                if parsed:
                    result["dc"] = parsed
            continue

        if "obie druzyny" in ml and "strzela" in ml and "polowa" not in ml:
            if "btts" not in result:
                parsed = {
                    canonical_outcome_key(on): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on) in {"yes", "no"}
                }
                if {"yes", "no"} <= set(parsed):
                    result["btts"] = parsed
            continue

        if ml == "1 polowa":
            if "ht_1x2" not in result:
                parsed = {
                    canonical_outcome_key(on, home, away): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on, home, away) in {"home", "draw", "away"}
                }
                if {"home", "away"} <= set(parsed):
                    result["ht_1x2"] = parsed
            continue

        # Over/Under — próg w treści outcome: "więcej niż\xa02.5" / "mniej niż\xa02.5"
        if "liczba goli" in ml and "polowa" not in ml and "kwarta" not in ml:
            over_val = under_val = threshold_val = None
            for oname, price in raw.items():
                ol = norm(oname)
                t = to_float_threshold(oname)
                if ol.startswith(("wiecej niz", "ponad", "wiecej", "powyzej")):
                    over_val, threshold_val = price, t
                elif ol.startswith(("mniej niz", "ponizej", "mniej")):
                    under_val = price
                    if threshold_val is None:
                        threshold_val = t
            mk = market_key_for_threshold("ou", threshold_val)
            if mk and over_val and under_val and mk not in result:
                result[mk] = {"over": over_val, "under": under_val}
            continue

    return sanitize_markets(result)


def _is_event_obj(obj: dict) -> bool:
    """Sprawdza czy obiekt wygląda jak fixture/event sportowy (nie element UI)."""
    # Musi mieć co najmniej jedno pole charakterystyczne dla eventu
    event_keys = {"participants", "seoName", "kind", "eventId", "eventStart",
                  "betOfferCount", "state", "start", "type", "commenceTime"}
    return bool(event_keys & set(obj.keys()))


def _find_fixture_list(data, depth=0) -> list:
    """Rekurencyjnie szuka listy fixture-ów/eventów w JSON."""
    if depth > 8:
        return []
    if isinstance(data, list):
        if (data and isinstance(data[0], dict)
                and _is_event_obj(data[0])
                and any(k in data[0] for k in ("id", "name", "eventName"))):
            return data
        result = []
        for item in data:
            result.extend(_find_fixture_list(item, depth + 1))
        return result
    if isinstance(data, dict):
        for key in ("fixtures", "events", "event", "matches", "items", "results", "data"):
            val = data.get(key)
            if isinstance(val, list) and val:
                found = _find_fixture_list(val, depth + 1)
                if found:
                    return found
        result = []
        for val in data.values():
            if isinstance(val, (dict, list)):
                result.extend(_find_fixture_list(val, depth + 1))
        return result
    return []


def _parse_fixture_name(name: str):
    """Parsuje 'Drużyna A - Drużyna B' → (h, a) lub ('', '')."""
    for sep in [" - ", " vs ", " – ", " v "]:
        if sep in name:
            parts = name.split(sep, 1)
            return parts[0].strip(), parts[1].strip()
    return "", ""


def _match_fixture(fixture: dict, home: str, away: str, threshold=0.65):
    """Sprawdza czy fixture pasuje do szukanego meczu. Zwraca (h, a, fid, seo) lub None."""
    if not isinstance(fixture, dict):
        return None

    h, a = "", ""

    # Nowy format eFortuna: homeTeam/awayTeam jako dict
    ht = fixture.get("homeTeam")
    at = fixture.get("awayTeam")
    if isinstance(ht, dict) and isinstance(at, dict):
        h = str(ht.get("name", ""))
        a = str(at.get("name", ""))

    # Uczestnicy Kambi
    if not h:
        parts = fixture.get("participants", [])
        home_p = next((p for p in parts if str(p.get("type", "")).upper() in ("HOME", "1")), None)
        away_p = next((p for p in parts if str(p.get("type", "")).upper() in ("AWAY", "2")), None)
        if home_p and away_p:
            h = str(home_p.get("name", ""))
            a = str(away_p.get("name", ""))
        elif len(parts) >= 2:
            sp = sorted(parts, key=lambda p: p.get("number", p.get("order", 0)))
            h = str(sp[0].get("name", ""))
            a = str(sp[1].get("name", ""))

    # Fallback: parsuj pole name ("Team A - Team B")
    if not h:
        h, a = _parse_fixture_name(str(fixture.get("name", fixture.get("eventName", ""))))

    if not h or not a:
        return None

    if sim(home, h) > threshold and sim(away, a) > threshold:
        fid = (fixture.get("id") or fixture.get("eventId") or
               fixture.get("fixtureId") or fixture.get("event_id") or "")
        seo = (fixture.get("seoName") or fixture.get("slug") or "")
        return h, a, str(fid), str(seo)
    return None


async def get_odds(match_obj: dict, sport: str) -> dict:
    """Pobiera kursy z eFortuna — nowa struktura API (tournament/matches)."""
    home = match_obj["home"]
    away = match_obj["away"]
    print(f"[odds/efortuna] searching for {home} vs {away}")
    list_url = LIST_URLS["efortuna"][sport]

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()
        try:
            responses = await intercept_json(page, list_url, wait_ms=9000)
            print(f"[odds/efortuna] {len(responses)} responses captured")

            fixture_id = seo = None

            # Krok 1: szukaj w odpowiedziach tournament/matches (primary source)
            for resp in responses:
                url = resp.get("url", "")
                if "/tournament/" not in url or "/matches" not in url:
                    continue
                data = resp.get("data", {})
                fixtures = data.get("fixtures", [])
                if not isinstance(fixtures, list):
                    continue
                for fx in fixtures:
                    m = _match_fixture(fx, home, away)
                    if m:
                        h, a, fixture_id, seo = m
                        print(f"[odds/efortuna] found in tournament: {h} vs {a} | fid={fixture_id}")
                        break
                if fixture_id:
                    break

            # Krok 2: szukaj w widget/upcoming i fixtures endpoint
            if not fixture_id:
                for resp in responses:
                    data = resp.get("data", {})
                    if not isinstance(data, dict):
                        continue
                    for key in ("fixtures",):
                        fxs = data.get(key, [])
                        if not isinstance(fxs, list):
                            continue
                        for fx in fxs:
                            m = _match_fixture(fx, home, away)
                            if m:
                                h, a, fixture_id, seo = m
                                print(f"[odds/efortuna] found in {key}: {h} vs {a} | fid={fixture_id}")
                                break
                        if fixture_id:
                            break
                    if fixture_id:
                        break

            # Krok 3: załaduj więcej turniejów przez przewijanie strony
            if not fixture_id:
                try:
                    extra = []

                    async def on_extra(r):
                        try:
                            if "/tournament/" in r.url and "/matches" in r.url and r.status == 200:
                                ct = (r.headers.get("content-type", "") or "").lower()
                                if "json" in ct:
                                    body = await r.body()
                                    payload = safe_json_loads(body.decode("utf-8", "ignore"))
                                    if payload:
                                        extra.append(payload)
                        except Exception:
                            pass

                    page.on("response", on_extra)
                    # Przewiń żeby załadować więcej turniejów
                    for _ in range(4):
                        await page.evaluate("window.scrollBy(0, 600)")
                        await page.wait_for_timeout(1200)
                    page.remove_listener("response", on_extra)

                    for data in extra:
                        fixtures = data.get("fixtures", [])
                        for fx in fixtures:
                            m = _match_fixture(fx, home, away)
                            if m:
                                h, a, fixture_id, seo = m
                                print(f"[odds/efortuna] found after scroll: {h} vs {a} | fid={fixture_id}")
                                break
                        if fixture_id:
                            break
                except Exception as e:
                    print(f"[odds/efortuna] scroll error: {e}")

            if not fixture_id:
                print(f"[odds/efortuna] fixture not found for {home} vs {away}")
                return {}

            # Zapisz hint
            store_upsert({**match_obj, "hints": {
                **match_obj.get("hints", {}),
                "efortuna": {"external_id": fixture_id, "seo_name": seo}
            }})

            # Pobierz pełne kursy przez bezpośredni fetch API
            markets_url = f"https://api.efortuna.pl/offer/markets/api/v1_0/fixture/{fixture_id}/markets"
            print(f"[odds/efortuna] -> {markets_url}")

            markets_data = []

            # Najpierw spróbuj bezpośredni fetch (szybsze, mniej overhead)
            try:
                direct = await page.evaluate(
                    """async (u) => {
                        const r = await fetch(u, {
                            headers: {'Accept': 'application/json', 'Content-Type': 'application/json'}
                        });
                        if (!r.ok) return null;
                        return await r.json();
                    }""",
                    markets_url,
                )
                if isinstance(direct, list):
                    markets_data = direct
                    print(f"[odds/efortuna] direct fetch: {len(markets_data)} markets")
            except Exception as e:
                print(f"[odds/efortuna] direct fetch error: {e}")

            # Fallback: nawiguj na stronę meczu
            if not markets_data:
                ef_sport = SPORT_SLUG["efortuna"].get(sport, "pilka-nozna")
                match_url = (
                    f"https://www.efortuna.pl/zaklady-bukmacherskie/{ef_sport}/{seo}"
                    if seo else markets_url
                )

                resp_markets = []

                async def on_markets(r):
                    try:
                        ct = (r.headers.get("content-type", "") or "").lower()
                        if r.status == 200 and "/markets" in r.url and "json" in ct and "/overview" not in r.url:
                            body = await r.body()
                            payload = safe_json_loads(body.decode("utf-8", "ignore"))
                            if isinstance(payload, list):
                                resp_markets.extend(payload)
                    except Exception:
                        pass

                page.on("response", on_markets)
                try:
                    await page.goto(match_url, wait_until="domcontentloaded", timeout=25000)
                    await click_cookies(page)
                    await page.wait_for_timeout(3500)
                except Exception as e:
                    print(f"[odds/efortuna] goto error: {e}")
                try:
                    page.remove_listener("response", on_markets)
                except Exception:
                    pass
                markets_data = resp_markets

            if not markets_data:
                print("[odds/efortuna] 0 markets data")
                return {}

            odds = extract_efortuna_odds(markets_data, home, away)
            print(f"[odds/efortuna] {len(odds)} markets: {list(odds.keys())}")
            return odds

        except Exception as e:
            print(f"[odds/efortuna] ERROR: {e}")
            return {}
        finally:
            await page.close()
            await ctx.close()
            await browser.close()


def _extract_fixture_teams(fixture: dict) -> tuple[str, str]:
    if not isinstance(fixture, dict):
        return "", ""

    ht = fixture.get("homeTeam")
    at = fixture.get("awayTeam")
    if isinstance(ht, dict) and isinstance(at, dict):
        h = str(ht.get("name", "") or "").strip()
        a = str(at.get("name", "") or "").strip()
        if h and a:
            return h, a

    parts = fixture.get("participants", [])
    if isinstance(parts, list) and parts:
        home_p = next((p for p in parts if str(p.get("type", "")).upper() in ("HOME", "1")), None)
        away_p = next((p for p in parts if str(p.get("type", "")).upper() in ("AWAY", "2")), None)
        if home_p and away_p:
            h = str(home_p.get("name", "") or "").strip()
            a = str(away_p.get("name", "") or "").strip()
            if h and a:
                return h, a
        if len(parts) >= 2:
            sp = sorted(parts, key=lambda p: p.get("number", p.get("order", 0)))
            h = str(sp[0].get("name", "") or "").strip()
            a = str(sp[1].get("name", "") or "").strip()
            if h and a:
                return h, a

    return _parse_fixture_name(str(fixture.get("name", fixture.get("eventName", "")) or ""))


async def discover(sport: str, days: int) -> list:
    now = datetime.now()
    cutoff = day_cutoff(days)
    list_url = LIST_URLS["efortuna"][sport]

    collected = []

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()

        async def on_resp(r):
            try:
                if r.status != 200:
                    return
                ct = (r.headers.get("content-type", "") or "").lower()
                if "json" not in ct:
                    return
                url = r.url.lower()
                if "efortuna.pl" not in url:
                    return
                body = await r.body()
                if not body or len(body) < 50:
                    return
                payload = safe_json_loads(body.decode("utf-8", "ignore"))
                if payload is not None:
                    collected.append({"url": r.url, "data": payload})
            except Exception:
                pass

        page.on("response", on_resp)
        try:
            await page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
            await click_cookies(page)
            await page.wait_for_timeout(2000)
            for _ in range(6):
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_timeout(900)
        finally:
            try:
                page.remove_listener("response", on_resp)
            except Exception:
                pass
            await page.close()
            await ctx.close()
            await browser.close()

    all_matches = []
    for item in collected:
        data = item.get("data")
        fixtures = _find_fixture_list(data)
        if not fixtures:
            continue
        for fx in fixtures:
            if not isinstance(fx, dict):
                continue

            home, away = _extract_fixture_teams(fx)
            if not valid_match(home, away):
                continue

            dt = parse_ts(first_non_empty(
                fx.get("eventStart"),
                fx.get("start"),
                fx.get("startTime"),
                fx.get("startDate"),
                fx.get("commenceTime"),
                fx.get("startAt"),
            ))
            if dt and (dt < now or dt > cutoff):
                continue

            fid = str(first_non_empty(
                fx.get("id"),
                fx.get("eventId"),
                fx.get("fixtureId"),
                fx.get("event_id"),
                "",
            ) or "")
            if not fid:
                continue

            league = str(first_non_empty(
                fx.get("tournamentName"),
                fx.get("categoryName"),
                (fx.get("tournament") or {}).get("name") if isinstance(fx.get("tournament"), dict) else None,
                (fx.get("competition") or {}).get("name") if isinstance(fx.get("competition"), dict) else None,
                "",
            ) or "")
            if sport == "soccer" and not soccer_discovery_league_allowed(league):
                continue
            seo = str(first_non_empty(fx.get("seoName"), fx.get("slug"), "") or "")

            all_matches.append({
                "id": make_id(home, away, sport, dt),
                "home": home,
                "away": away,
                "league": league,
                "dt": dt.isoformat() if dt else "",
                "sport": sport,
                "hints": {
                    "efortuna": {"external_id": fid, "seo_name": seo},
                },
            })

    deduped = {}
    for m in all_matches:
        mid = m["id"]
        if mid not in deduped:
            deduped[mid] = m
        else:
            deduped[mid].setdefault("hints", {}).update(m.get("hints", {}))
            if not deduped[mid].get("league") and m.get("league"):
                deduped[mid]["league"] = m["league"]
            if not deduped[mid].get("dt") and m.get("dt"):
                deduped[mid]["dt"] = m["dt"]

    result_list = sorted(deduped.values(), key=lambda x: x.get("dt", ""))
    print(f"[discover/efortuna] {len(result_list)} unique matches (cutoff: days={days})")
    return result_list
