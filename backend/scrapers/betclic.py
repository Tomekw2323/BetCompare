"""
scrapers/betclic.py — Betclic

Metoda:    DOM parsing (Betclic używa gRPC-web, nie JSON API)
Discovery: BeautifulSoup na stronie listy lig + weryfikacja strony meczu
Kursy:     JavaScript evaluate na załadowanej stronie meczu
Strategie (kolejność prób):
  1. XHR interception (na wypadek gdyby kiedyś pojawił się JSON endpoint)
  2. Embedded JSON w HTML (__NEXT_DATA__ itp.)
  3. DOM structured parse (główna metoda)
  4. Fallback 1X2 z listy meczów
"""

import re
import sys
import html as html_lib
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from betclic_curl import betclic_storage_state_from_curl
from config import ARGS, LIST_URLS, SPORT_SLUG, BETCLIC_LEAGUE_URLS, BETCLIC_SOCCER_DISCOVERY_URLS
from browser import make_ctx, click_cookies
from utils import (
    norm, sim, parse_odd, safe_json_loads, valid_match, parse_ts, day_cutoff, make_id,
    canonical_outcome_key, sanitize_markets,
    to_float_threshold, market_key_for_threshold,
    first_non_empty,
    soccer_discovery_league_allowed,
)
from store import _matches, _matches_lock

# Nagłówki zbliżone do przeglądarki (Betclic często zwraca 403 dla „gołego” Chromium)
BETCLIC_PLAYWRIGHT_HEADERS = {
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}


# ── Pomocnicze funkcje ────────────────────────────────────────────────────────

class BetclicForbidden(Exception):
    pass

def _norm_league(s: str) -> str:
    return norm(s or "").replace(" laliga ", " la liga ").strip()


def _hhmm(dt_iso: str) -> str:
    try:
        return datetime.fromisoformat(dt_iso).strftime("%H:%M") if dt_iso else ""
    except Exception:
        return ""


def _parse_odd_text(txt) -> float | None:
    if not txt:
        return None
    txt = str(txt).strip().replace("\xa0", " ").replace(",", ".")
    m = re.search(r"\d+(?:\.\d+)?", txt)
    if not m:
        return None
    try:
        val = float(m.group(0))
        return round(val, 2) if val > 1.0 else None
    except Exception:
        return None


def _team_match(a: str, b: str, threshold: float = 0.75) -> bool:
    """Dopasowuje nazwy drużyn — obsługuje skróty i różne zapisy."""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if sim(a, b) >= threshold:
        return True
    # Krótszy string zawarty w dłuższym (np. "Newcastle" w "Newcastle United")
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if shorter and shorter in longer:
        return True
    # Skróty: pierwsze słowo jedno zawiera drugie + ostatnie słowo identyczne
    wa, wb = na.split(), nb.split()
    if len(wa) >= 2 and len(wb) >= 2:
        first_ok = wa[0] in wb[0] or wb[0] in wa[0]
        last_ok  = wa[-1] == wb[-1]
        if first_ok and last_ok:
            return True
    return False


def _team_in_label(team: str, label: str) -> bool:
    """Sprawdza czy nazwa drużyny jest zawarta w etykiecie DC/1X2."""
    nt = norm(team)
    nl = norm(label)
    if not nt or not nl:
        return False
    if nt in nl:
        return True
    team_words = nt.split()
    if len(team_words) >= 2:
        if all(w in nl for w in team_words):
            return True
        for i, tw in enumerate(team_words):
            for lw in nl.split():
                if (tw in lw or lw in tw) and len(tw) >= 3:
                    remaining = [w for j, w in enumerate(team_words) if j != i]
                    if all(rw in nl for rw in remaining):
                        return True
    return False


def _same_pair(target_home: str, target_away: str, page_home: str, page_away: str) -> bool:
    if not all([target_home, target_away, page_home, page_away]):
        return False
    direct  = _team_match(target_home, page_home) and _team_match(target_away, page_away)
    swapped = _team_match(target_home, page_away) and _team_match(target_away, page_home)
    return direct or swapped


def _listing_urls(match_obj: dict, sport: str) -> list[str]:
    urls = []
    if sport == "soccer":
        league_key = _norm_league(match_obj.get("league", ""))
        if league_key in BETCLIC_LEAGUE_URLS:
            urls.append(BETCLIC_LEAGUE_URLS[league_key])
        for u in BETCLIC_SOCCER_DISCOVERY_URLS:
            if u not in urls:
                urls.append(u)
        return urls
    return [LIST_URLS["betclic"][sport]]


# ── Parsowanie JSON (XHR / embedded) ─────────────────────────────────────────

def _extract_embedded_json(html: str) -> list[dict]:
    results = []
    patterns = [
        r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        r'window\.__NEXT_DATA__\s*=\s*({.*?})\s*;</script>',
        r'window\.__INITIAL_STATE__\s*=\s*({.*?})\s*;',
        r'window\.__APOLLO_STATE__\s*=\s*({.*?})\s*;',
    ]
    for pattern in patterns:
        for m in re.finditer(pattern, html, re.IGNORECASE | re.DOTALL):
            raw = html_lib.unescape(m.group(1).strip())
            payload = safe_json_loads(raw)
            if isinstance(payload, (dict, list)):
                results.append({"url": "embedded_html", "data": payload})
    return results


def _iter_market_objects(obj, depth: int = 0):
    """Rekurencyjnie przeszukuje JSON w poszukiwaniu obiektów z outcomes."""
    if depth > 10:
        return
    if isinstance(obj, list):
        for item in obj:
            yield from _iter_market_objects(item, depth + 1)
        return
    if not isinstance(obj, dict):
        return
    for key in ("outcomes", "selections", "bets", "options", "children", "propositions"):
        if isinstance(obj.get(key), list) and obj[key]:
            yield obj
            break
    for val in obj.values():
        if isinstance(val, (dict, list)):
            yield from _iter_market_objects(val, depth + 1)


def _market_name(obj: dict) -> str:
    for key in ("name", "marketName", "label", "title", "type", "groupName",
                "criterion", "betType", "shortName"):
        v = obj.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _selection_label(sel: dict) -> str:
    return str(first_non_empty(
        sel.get("name"), sel.get("label"), sel.get("title"),
        sel.get("selectionName"), sel.get("shortName"),
        sel.get("description"), sel.get("outcomeName"), "",
    ))


def _selection_price(sel: dict) -> float | None:
    for key in ("odds", "price", "value", "decimalOdds", "quote", "coefficient"):
        odd = parse_odd(sel.get(key))
        if odd is not None:
            return odd
    nested = sel.get("price")
    if isinstance(nested, dict):
        for key in ("decimal", "value", "odds"):
            odd = parse_odd(nested.get(key))
            if odd is not None:
                return odd
    return None


def _market_type(name: str) -> str | None:
    nl = norm(name)
    if nl in {"1x2", "wynik meczu", "result", "match result"}:
        return "1x2"
    if "obie druzyny strzela" in nl or nl == "btts" or "both teams to score" in nl:
        return "btts"
    if "podwojna szansa" in nl or "double chance" in nl:
        return "dc"
    if ("1 polowa" in nl or "first half" in nl) and "1x2" in nl:
        return "ht_1x2"
    if "liczba goli" in nl or "total goals" in nl or "over under" in nl:
        mk = market_key_for_threshold("ou", to_float_threshold(name))
        if mk:
            return mk
    return None


def _parse_api_responses(responses: list, home: str, away: str) -> dict:
    markets = {}
    for resp in responses:
        for obj in _iter_market_objects(resp.get("data")):
            mk = _market_type(_market_name(obj))
            if not mk:
                continue
            outcomes = (obj.get("outcomes") or obj.get("selections") or
                        obj.get("bets") or obj.get("options") or
                        obj.get("children") or obj.get("propositions") or [])
            if not isinstance(outcomes, list):
                continue
            parsed = {}
            for sel in outcomes:
                if not isinstance(sel, dict):
                    continue
                label = str(_selection_label(sel)).strip()
                price = _selection_price(sel)
                if not label or price is None:
                    continue
                if mk.startswith("ou_"):
                    ll = norm(label)
                    if ll.startswith(("powyzej", "ponad", "over")):
                        parsed["over"] = price
                    elif ll.startswith(("ponizej", "under", "mniej")):
                        parsed["under"] = price
                else:
                    ok = canonical_outcome_key(label, home, away)
                    if mk in {"1x2", "ht_1x2"} and ok in {"home", "draw", "away"}:
                        parsed[ok] = price
                    elif mk == "btts" and ok in {"yes", "no"}:
                        parsed[ok] = price
                    elif mk == "dc" and ok in {"dc_1x", "dc_12", "dc_x2"}:
                        parsed[ok] = price
            clean = sanitize_markets({mk: parsed}).get(mk)
            if clean and (mk not in markets or len(clean) > len(markets[mk])):
                markets[mk] = clean
    return sanitize_markets(markets)


# ── DOM parsing (główna metoda) ───────────────────────────────────────────────

async def _parse_dom(page, target_home: str, target_away: str) -> dict:
    """
    Parsuje rynki Betclic z DOM.
    Strategia: wyciagnij innerText każdej karty rynku osobno,
    parsuj po stronie Pythona wzorcem etykieta->kurs.
    """
    import re as _re

    def _parse_odd_val(s):
        try:
            f = float(str(s).replace(",", ".").strip())
            return round(f, 2) if 1.01 <= f <= 200 else None
        except Exception:
            return None

    def _extract_entries(text):
        raw_lines = [l.strip() for l in text.splitlines() if l.strip()]

        lines = []
        i = 0
        while i < len(raw_lines):
            line = raw_lines[i]
            if (
                _parse_odd_val(line) is None
                and len(line) < 15
                and i + 1 < len(raw_lines)
                and _parse_odd_val(raw_lines[i + 1]) is None
                and not any(x in line.lower() for x in
                            ["remis", "draw", "tak", "nie", "yes", "no",
                             "powyżej", "poniżej", "powyzej", "ponizej"])
            ):
                lines.append(line + raw_lines[i + 1])
                i += 2
            else:
                lines.append(line)
                i += 1

        entries = []
        for i in range(1, len(lines)):
            v = _parse_odd_val(lines[i])
            if v is not None:
                label = lines[i - 1]
                if label and _parse_odd_val(label) is None and len(label) < 60:
                    entries.append({"label": label, "odd": v})
        return entries

    def _extract_lines(text: str) -> list[str]:
        raw_lines = [l.strip() for l in str(text or "").splitlines() if l.strip()]
        lines = []
        i = 0
        while i < len(raw_lines):
            line = raw_lines[i]
            if (
                _parse_odd_val(line) is None
                and len(line) < 15
                and i + 1 < len(raw_lines)
                and _parse_odd_val(raw_lines[i + 1]) is None
                and not any(x in line.lower() for x in
                            ["remis", "draw", "tak", "nie", "yes", "no",
                             "powyżej", "poniżej", "powyzej", "ponizej"])
            ):
                lines.append(line + raw_lines[i + 1])
                i += 2
            else:
                lines.append(line)
                i += 1
        return lines

    try:
        cards_data = await page.evaluate("""() => {
            return Array.from(document.querySelectorAll('.marketElement')).map(card => {
                try { card.scrollIntoView({block: 'center'}); } catch(e) {}
                return {
                    title: (card.querySelector('.marketBox_headTitle') || {}).textContent || '',
                    text:  card.innerText || card.textContent || ''
                };
            });
        }""")
    except Exception as e:
        print(f"[odds/betclic] DOM collect error: {e}")
        return {}

    SKIP = {"strzelec", "zawodnik", "dokladny wynik", "handicap", "asyste",
            "ktorykolwiek", "bezpieczny", "supersub", "zdobedzie", "strzal",
            "przewaga dwom", "ktory zawodnik", "liczba celnych"}

    odds = {}
    th = norm(target_home)
    ta = norm(target_away)

    for card in (cards_data or []):
        title_raw = re.sub(r"\s+", " ", card.get("title", "")).strip()
        tn = norm(title_raw)
        if not tn:
            continue
        if any(x in tn for x in SKIP):
            continue

        entries = _extract_entries(card.get("text", ""))
        if not entries:
            continue

        # ── 1X2 ──────────────────────────────────────────────────────────
        if ("wynik meczu" in tn) and "polowa" not in tn and "liczba" not in tn:
            if "1x2" not in odds:
                out = {}
                for e in entries:
                    l = norm(e["label"])
                    if l == "1" or _team_in_label(target_home, e["label"]):
                        out["home"] = e["odd"]
                    elif l == "2" or _team_in_label(target_away, e["label"]):
                        out["away"] = e["odd"]
                    elif l in {"x", "remis", "draw"}:
                        out["draw"] = e["odd"]
                if out.get("home") and out.get("draw") and out.get("away"):
                    odds["1x2"] = out
            continue

        # ── HT 1X2 ───────────────────────────────────────────────────────
        if ("1 polowa" in tn or "polowa wynik" in tn) and "wynik" in tn and "liczba" not in tn:
            if "ht_1x2" not in odds:
                out = {}
                for e in entries:
                    l = norm(e["label"])
                    if l == "1" or _team_in_label(target_home, e["label"]):
                        out["home"] = e["odd"]
                    elif l == "2" or _team_in_label(target_away, e["label"]):
                        out["away"] = e["odd"]
                    elif l in {"x", "remis", "draw"}:
                        out["draw"] = e["odd"]
                if out.get("home") and out.get("draw") and out.get("away"):
                    odds["ht_1x2"] = out
            continue

        # ── DC ────────────────────────────────────────────────────────────
        if "podwojna szansa" in tn or "podwojny typ" in tn:
            if "dc" not in odds:
                out = {}
                for e in entries:
                    l = norm(e["label"])
                    lc = l.replace(" ", "")
                    if lc in {"1x", "10"}:
                        out["dc_1x"] = e["odd"]
                    elif lc == "12":
                        out["dc_12"] = e["odd"]
                    elif lc in {"x2", "02"}:
                        out["dc_x2"] = e["odd"]
                    else:
                        has_home = _team_in_label(target_home, e["label"])
                        has_away = _team_in_label(target_away, e["label"])
                        has_draw = "remis" in l or "draw" in l
                        if has_home and has_draw and not has_away:
                            out["dc_1x"] = e["odd"]
                        elif has_home and has_away and not has_draw:
                            out["dc_12"] = e["odd"]
                        elif has_draw and has_away and not has_home:
                            out["dc_x2"] = e["odd"]
                if out:
                    odds["dc"] = out
            continue

        # ── BTTS ─────────────────────────────────────────────────────────
        if "oba zespoly" in tn or "obie druzyny" in tn or "btts" in tn or (
                "strzela" in tn and "gola" in tn and "powyzej" not in tn):
            if "&" in title_raw or "2,5" in title_raw or "2.5" in title_raw:
                continue
            if "btts" not in odds:
                out = {}
                for e in entries:
                    l = norm(e["label"])
                    if l in {"tak", "yes", "gg"}:   out["yes"] = e["odd"]
                    elif l in {"nie", "no", "ng"}: out["no"]  = e["odd"]
                if out.get("yes") and out.get("no"):
                    odds["btts"] = out
            continue

        # ── Over/Under ────────────────────────────────────────────────────
        if "gole powyzej" in tn or "powyzej ponizej" in tn or (
                "liczba goli" in tn and th not in tn and ta not in tn):
            grouped = {}

            for e in entries:
                ln = norm(e["label"])
                label_raw = str(e["label"] or "").lower()
                is_over = ln.startswith(("powyzej", "ponad", "over"))
                is_under = ln.startswith(("ponizej", "under", "mniej"))
                if not is_over and not is_under:
                    continue
                m = _re.search(r"(\d+)[,.](\d+)", label_raw)
                if not m:
                    continue
                threshold = to_float_threshold(m.group(0))
                mk = market_key_for_threshold("ou", threshold)
                if not mk:
                    continue
                grouped.setdefault(mk, {})
                grouped[mk]["over" if is_over else "under"] = e["odd"]

            if not grouped or any(k not in grouped for k in ("ou_35", "ou_45")):
                lines = _extract_lines(card.get("text", ""))
                current_threshold = None
                for idx, line in enumerate(lines):
                    raw = str(line or "")
                    ln = norm(raw)

                    if _re.match(r"^\d+[,.]\d$", raw.strip()):
                        t = to_float_threshold(raw)
                        if t is not None:
                            current_threshold = t
                        continue

                    direction = None
                    if ln in {"powyzej", "ponad", "over"} or ln.startswith(("powyzej", "ponad", "over")):
                        direction = "over"
                    elif ln in {"ponizej", "mniej", "under"} or ln.startswith(("ponizej", "mniej", "under")):
                        direction = "under"

                    if not direction:
                        continue

                    t = to_float_threshold(raw)
                    if t is not None:
                        current_threshold = t

                    odd_val = None
                    for j in range(idx + 1, min(idx + 3, len(lines))):
                        odd_val = _parse_odd_val(lines[j])
                        if odd_val is not None:
                            break
                    if odd_val is None or current_threshold is None:
                        continue
                    mk = market_key_for_threshold("ou", current_threshold)
                    if not mk:
                        continue
                    grouped.setdefault(mk, {})
                    grouped[mk][direction] = odd_val

            for mk, v in grouped.items():
                if v.get("over") and v.get("under"):
                    odds[mk] = v
            continue

    return sanitize_markets(odds)


async def _page_info(page) -> dict:
    try:
        return await page.evaluate("""() => {
            const txt = (sel) => {
                const el = document.querySelector(sel);
                return ((el?.innerText || el?.textContent || '').replace(/[\\s]+/g, ' ').trim());
            };
            return {
                home: txt('[data-qa="contestant-1-label"]'),
                away: txt('[data-qa="contestant-2-label"]'),
                title: document.title || ''
            };
        }""")
    except Exception:
        return {"home": "", "away": "", "title": ""}


async def _validate_url(page, match_obj: dict, url: str) -> tuple[bool, dict]:
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        if resp and resp.status == 403:
            raise BetclicForbidden(f"403 for {url}")
        await click_cookies(page)
        await page.wait_for_timeout(2200)
        info = await _page_info(page)
        ok = _same_pair(match_obj["home"], match_obj["away"],
                        info.get("home", ""), info.get("away", ""))
        print(f"[betclic/check] {match_obj['home']} vs {match_obj['away']} :: "
              f"page={info.get('home','')} vs {info.get('away','')} | ok={ok}")
        return ok, info
    except Exception as e:
        print(f"[betclic/check] {url[:120]} | ERROR: {e}")
        return False, {"home": "", "away": "", "title": ""}


async def _candidates_from_listing(page, listing_url: str) -> list[dict]:
    resp = await page.goto(listing_url, wait_until="domcontentloaded", timeout=30000)
    if resp and resp.status == 403:
        raise BetclicForbidden(f"403 for {listing_url}")
    await click_cookies(page)
    for _ in range(12):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(300)
    await page.wait_for_timeout(1200)

    soup = BeautifulSoup(await page.content(), "html.parser")
    candidates, seen = [], set()

    for card in soup.select("sports-events-event-card.groupEvents_card"):
        a = card.select_one("a.cardEvent[href]")
        home_el = card.select_one('[data-qa="contestant-1-label"]')
        away_el = card.select_one('[data-qa="contestant-2-label"]')
        if not a or not home_el or not away_el:
            continue
        url = urljoin("https://www.betclic.pl", (a.get("href") or "").strip())
        if not url or url in seen:
            continue
        seen.add(url)
        home = home_el.get_text(" ", strip=True)
        away = away_el.get_text(" ", strip=True)
        if not valid_match(home, away):
            continue

        hour_el = card.select_one(".scoreboard_hour")
        comp_el = card.select_one(".breadcrumb_item.is-ellipsis .breadcrumb_itemLabel")
        dt_raw = ""
        dt_el = card.select_one("time[datetime]")
        if dt_el:
            dt_raw = (dt_el.get("datetime") or "").strip()
        if not dt_raw:
            any_dt = card.select_one("[datetime]")
            if any_dt:
                dt_raw = (any_dt.get("datetime") or "").strip()
        if not dt_raw:
            for attr in ("data-date", "data-datetime", "data-start", "data-start-date", "data-event-start"):
                if card.has_attr(attr):
                    dt_raw = str(card.get(attr) or "").strip()
                    if dt_raw:
                        break
        buttons = card.select("bcdk-bet-button-wrapper .btn")
        odds_1x2 = {}
        if len(buttons) >= 3:
            vals = []
            for btn in buttons[:3]:
                labs = btn.select("bcdk-bet-button-label.btn_label")
                odd = None
                for lab in reversed(labs):
                    odd = _parse_odd_text(lab.get_text(" ", strip=True))
                    if odd:
                        break
                vals.append(odd)
            if len(vals) == 3 and all(vals):
                odds_1x2 = {"home": vals[0], "draw": vals[1], "away": vals[2]}

        candidates.append({
            "url": url, "home": home, "away": away,
            "hour": hour_el.get_text(" ", strip=True) if hour_el else "",
            "competition": comp_el.get_text(" ", strip=True) if comp_el else "",
            "dt": dt_raw,
            "odds_1x2": odds_1x2,
        })
    return candidates


async def discover(sport: str, days: int) -> list:
    now = datetime.now()
    cutoff = day_cutoff(days)

    curl_state = betclic_storage_state_from_curl()

    async with async_playwright() as pw:
        browser = None
        _channels = ("chrome", "msedge", None) if sys.platform == "win32" else ("chrome", None)
        for ch in _channels:
            try:
                kw = {"headless": True, "args": ARGS}
                if ch:
                    kw["channel"] = ch
                browser = await pw.chromium.launch(**kw)
                break
            except Exception:
                continue
        if browser is None:
            browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser, BETCLIC_PLAYWRIGHT_HEADERS, storage_state=curl_state)
        page = await ctx.new_page()
        try:
            resp0 = await page.goto("https://www.betclic.pl", wait_until="domcontentloaded", timeout=30000)
            if resp0 and resp0.status == 403:
                raise BetclicForbidden("403 on homepage")
            await click_cookies(page)
            await page.wait_for_timeout(800)
            candidates: list[dict] = []
            if sport == "soccer":
                seen_u = set()
                for listing_url in BETCLIC_SOCCER_DISCOVERY_URLS:
                    try:
                        part = await _candidates_from_listing(page, listing_url)
                        for c in part:
                            u = c.get("url")
                            if not u or u in seen_u:
                                continue
                            if not soccer_discovery_league_allowed(c.get("competition", "")):
                                continue
                            seen_u.add(u)
                            candidates.append(c)
                    except Exception as e:
                        print(f"[discover/betclic] {listing_url[:70]}: {e}")
            else:
                candidates = await _candidates_from_listing(page, LIST_URLS["betclic"][sport])
        finally:
            await page.close()
            await ctx.close()
            await browser.close()

    matches = []
    for c in candidates:
        home = c.get("home", "")
        away = c.get("away", "")
        if not valid_match(home, away):
            continue

        dt = parse_ts(c.get("dt", ""))
        if dt and (dt < now or dt > cutoff):
            continue

        matches.append({
            "id": make_id(home, away, sport, dt),
            "home": home,
            "away": away,
            "league": c.get("competition", "") or "",
            "dt": dt.isoformat() if dt else "",
            "sport": sport,
            "hints": {
                "betclic": {"event_url": c.get("url", ""), "odds_1x2": c.get("odds_1x2", {})},
            },
        })

    deduped = {}
    for m in matches:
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
    print(f"[discover/betclic] {len(result_list)} unique matches (cutoff: days={days})")
    return result_list


def _score_candidate(match_obj: dict, cand: dict) -> float:
    score = sim(match_obj.get("home", ""), cand.get("home", "")) * 0.44
    score += sim(match_obj.get("away", ""), cand.get("away", "")) * 0.44
    m_league = _norm_league(match_obj.get("league", ""))
    c_league = _norm_league(cand.get("competition", ""))
    if m_league and c_league:
        score += sim(m_league, c_league) * 0.08
    m_hhmm = _hhmm(match_obj.get("dt", ""))
    c_hhmm = (cand.get("hour") or "").strip()
    if m_hhmm and c_hhmm and m_hhmm == c_hhmm:
        score += 0.04
    return round(score, 4)


def _best_candidate(match_obj: dict, candidates: list, sport: str) -> dict | None:
    if sport == "soccer":
        candidates = [
            c for c in candidates
            if soccer_discovery_league_allowed(c.get("competition", ""))
        ]
    ranked = sorted(
        ((_score_candidate(match_obj, c), c) for c in candidates),
        key=lambda x: x[0], reverse=True
    )
    if ranked:
        print("[betclic/candidates] top=", [
            (round(s, 3), c.get("home", ""), c.get("away", ""),
             c.get("hour", ""), c.get("url", "")[:90])
            for s, c in ranked[:8]
        ])
    if not ranked:
        return None
    best_score, best = ranked[0]
    if best_score < 0.62:
        return None
    return best


async def _collect_candidates(page, match_obj: dict, sport: str) -> tuple[list, list]:
    merged, seen = [], set()
    for listing_url in _listing_urls(match_obj, sport):
        try:
            items = await _candidates_from_listing(page, listing_url)
            for item in items:
                u = item.get("url")
                if u and u not in seen:
                    merged.append(item)
                    seen.add(u)
        except Exception as e:
            print(f"[betclic/listing] {listing_url[:100]} | ERROR: {e}")

    best = _best_candidate(match_obj, merged, sport)
    urls = []
    if best:
        urls.append(best["url"])
    for item in merged:
        u = item.get("url")
        if u and u not in urls:
            urls.append(u)
    return merged, urls[:12]


# ── Główna funkcja ────────────────────────────────────────────────────────────

async def get_odds(match_obj: dict, sport: str) -> dict:
    hint = match_obj.get("hints", {}).get("betclic", {})
    hinted_url = hint.get("event_url")

    async with async_playwright() as pw:
        curl_state = betclic_storage_state_from_curl()

        async def run_attempt(headless: bool, channel: str | None) -> dict:
            launch_kwargs = {"headless": headless, "args": ARGS}
            if channel:
                launch_kwargs["channel"] = channel

            browser = await pw.chromium.launch(**launch_kwargs)
            ctx = await make_ctx(
                browser, BETCLIC_PLAYWRIGHT_HEADERS, storage_state=curl_state
            )
            page = await ctx.new_page()
            api_responses = []
            match_url = None
            listing_fallback_1x2 = {}

            async def on_response(r):
                try:
                    ul = r.url.lower()
                    ct = (r.headers.get("content-type", "") or "").lower()
                    if not ("betclic" in ul and r.status == 200):
                        return
                    if not ("json" in ct or "/api/" in ul or "/markets" in ul or "graphql" in ul):
                        return
                    txt = await r.text()
                    if not txt or len(txt) < 30 or txt.strip()[:1] not in ("{", "["):
                        return
                    payload = safe_json_loads(txt)
                    if payload is not None:
                        api_responses.append({"url": r.url, "data": payload})
                except Exception:
                    pass

            try:
                async def warm_up():
                    resp0 = await page.goto("https://www.betclic.pl", wait_until="domcontentloaded", timeout=30000)
                    if resp0 and resp0.status == 403:
                        raise BetclicForbidden("403 on homepage")
                    await click_cookies(page)
                    await page.wait_for_timeout(900)
                    try:
                        await page.goto(LIST_URLS["betclic"][sport], wait_until="domcontentloaded", timeout=30000)
                        await click_cookies(page)
                        await page.wait_for_timeout(1200)
                        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                        await page.wait_for_timeout(900)
                    except Exception:
                        pass

                try:
                    await warm_up()
                except BetclicForbidden:
                    raise
                except Exception:
                    pass

                if hinted_url:
                    try:
                        ok, _ = await _validate_url(page, match_obj, hinted_url)
                        if ok:
                            match_url = hinted_url
                        else:
                            print("[odds/betclic] stored hint mismatch — searching again")
                    except BetclicForbidden:
                        await warm_up()
                        ok, _ = await _validate_url(page, match_obj, hinted_url)
                        if ok:
                            match_url = hinted_url
                        else:
                            print("[odds/betclic] stored hint mismatch — searching again")

                if not match_url:
                    try:
                        candidate_rows, candidate_urls = await _collect_candidates(page, match_obj, sport)
                    except BetclicForbidden:
                        await warm_up()
                        candidate_rows, candidate_urls = await _collect_candidates(page, match_obj, sport)
                    best_row = _best_candidate(match_obj, candidate_rows, sport)
                    if best_row and best_row.get("odds_1x2"):
                        listing_fallback_1x2 = best_row["odds_1x2"]

                    probe_urls = []
                    if best_row and best_row.get("url"):
                        probe_urls.append(best_row["url"])
                    for u in candidate_urls:
                        if u not in probe_urls:
                            probe_urls.append(u)

                    for u in probe_urls[:10]:
                        ok, _ = await _validate_url(page, match_obj, u)
                        if ok:
                            match_url = u
                            break

                    if match_url:
                        with _matches_lock:
                            if match_obj["id"] in _matches:
                                _matches[match_obj["id"]].setdefault("hints", {}) \
                                    .setdefault("betclic", {})["event_url"] = match_url

                if not match_url:
                    print(f"[odds/betclic] no verified URL for {match_obj['home']} vs {match_obj['away']}")
                    return {}

                print(f"[odds/betclic] → {match_url[:120]}")

                page.on("response", on_response)
                api_responses.clear()
                resp = await page.goto(match_url, wait_until="domcontentloaded", timeout=30000)
                if resp and resp.status == 403:
                    raise BetclicForbidden(f"403 for {match_url}")
                await click_cookies(page)
                await page.wait_for_timeout(3500)

                EXPAND = [".btn.is-seeMore", "[class*='seeMore']", "[class*='see-more']",
                          "button:has-text('Więcej')", "button:has-text('Rozwiń')",
                          "button:has-text('Pokaż')", "[data-testid*='expand']",
                          "button[aria-expanded='false']", "[aria-expanded='false']"]

                async def click_expand_buttons():
                    clicked = 0
                    for sel in EXPAND:
                        try:
                            for btn in (await page.query_selector_all(sel))[:50]:
                                try:
                                    if await btn.is_visible(timeout=100):
                                        await btn.scroll_into_view_if_needed()
                                        await btn.click(timeout=200)
                                        clicked += 1
                                        await page.wait_for_timeout(150)
                                except Exception:
                                    pass
                        except Exception:
                            pass
                    return clicked

                async def expand_total_goals_market():
                    """Klika przyciski 'pokaż więcej' w kartach Over/Under aby ujawnić progi 3.5 i 4.5."""
                    try:
                        for _ in range(8):
                            clicked = await page.evaluate(
                                """() => {
                                    const strip = (s) => (s || '')
                                      .toString()
                                      .normalize('NFD')
                                      .replace(/\\p{Diacritic}/gu, '')
                                      .toLowerCase()
                                      .replace(/\\s+/g, ' ')
                                      .trim();

                                    const cards = Array.from(document.querySelectorAll('.marketElement'));
                                    let clicks = 0;

                                    for (const card of cards) {
                                      const titleEl = card.querySelector('.marketBox_headTitle');
                                      const title = strip(titleEl?.textContent || card.getAttribute('data-qa') || '');
                                      if (!title) continue;

                                      const isTotalGoals =
                                        (title.includes('gole') && (title.includes('powyzej') || title.includes('ponizej'))) ||
                                        title.includes('liczba goli') ||
                                        title.includes('over under') ||
                                        title.includes('total goals');

                                      if (!isTotalGoals) continue;

                                      const txt = strip(card.innerText || card.textContent || '');
                                      // Pomiń tylko gdy OBYDWA progi są już widoczne
                                      const has35 = txt.includes('3,5') || txt.includes('3.5');
                                      const has45 = txt.includes('4,5') || txt.includes('4.5');
                                      if (has35 && has45) continue;

                                      card.scrollIntoView({block: 'center'});

                                      // Szukaj przycisku w kolejności niezawodności
                                      const EXPAND_SELS = [
                                        '.btn.is-seeMore',
                                        '[class*="seeMore"]',
                                        '[class*="see-more"]',
                                        '[class*="showMore"]',
                                        '[class*="show-more"]',
                                        '.marketBox_seeMore',
                                        'button[aria-expanded="false"]',
                                        '[aria-expanded="false"]',
                                      ];

                                      let clicked_btn = false;
                                      for (const sel of EXPAND_SELS) {
                                        const btn = card.querySelector(sel);
                                        if (btn) {
                                          try {
                                            btn.scrollIntoView({block: 'center'});
                                            btn.click();
                                            clicks++;
                                            clicked_btn = true;
                                            break;
                                          } catch(e) {}
                                        }
                                      }

                                      // Fallback: button/SVG na dole karty
                                      if (!clicked_btn) {
                                        const cardRect = card.getBoundingClientRect();
                                        const svgHosts = Array.from(card.querySelectorAll('svg'))
                                          .map(svg => svg.closest('button,[role="button"],div,span'))
                                          .filter(Boolean);
                                        const candidates = [];
                                        for (const el of svgHosts) {
                                          try {
                                            const r = el.getBoundingClientRect();
                                            const area = r.width * r.height;
                                            if (area < 36 || area > 8000) continue;
                                            const relBottom = (r.bottom - cardRect.top) / Math.max(1, cardRect.height);
                                            if (relBottom < 0.5) continue;
                                            const relCenterX = ((r.left + r.right) / 2 - cardRect.left) / Math.max(1, cardRect.width);
                                            if (relCenterX < 0.2 || relCenterX > 0.8) continue;
                                            candidates.push({el, y: r.bottom, area});
                                          } catch(e) {}
                                        }
                                        candidates.sort((a, b) => (b.y - a.y) || (b.area - a.area));
                                        if (candidates.length) {
                                          try {
                                            candidates[0].el.scrollIntoView({block: 'center'});
                                            candidates[0].el.click();
                                            clicks++;
                                          } catch(e) {}
                                        }
                                      }
                                    }
                                    return clicks;
                                }"""
                            )
                            if not clicked:
                                break
                            await page.wait_for_timeout(700)
                    except Exception:
                        return

                total_height = await page.evaluate("document.body.scrollHeight")
                scrolled = 0
                while scrolled < total_height + 3000:
                    await page.evaluate("window.scrollBy(0, 350)")
                    scrolled += 350
                    await page.wait_for_timeout(200)
                    await click_expand_buttons()
                    total_height = await page.evaluate("document.body.scrollHeight")
                    if scrolled > 12000:
                        break

                for _ in range(3):
                    if await click_expand_buttons() == 0:
                        break
                    await page.wait_for_timeout(400)

                # Pierwsze rozwijanie O/U po scrollu
                await expand_total_goals_market()
                await page.wait_for_timeout(800)

                # Drugi scroll żeby ew. nowe wiersze się załadowały
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_timeout(600)
                await page.evaluate("window.scrollTo(0, 0)")
                await page.wait_for_timeout(400)

                # Drugie rozwijanie O/U — na wypadek gdyby po doscrollowaniu pojawiły się kolejne przyciski
                await expand_total_goals_market()
                await page.wait_for_timeout(600)

                try:
                    has35 = await page.evaluate("""() => {
                        const html = document.body?.innerText || '';
                        return html.includes('3,5') || html.includes('3.5');
                    }""")
                    has45 = await page.evaluate("""() => {
                        const html = document.body?.innerText || '';
                        return html.includes('4,5') || html.includes('4.5');
                    }""")
                    print(f"[odds/betclic] totals expanded: has35={has35} has45={has45}")
                except Exception:
                    pass

                await page.evaluate("window.scrollTo(0, 0)")
                await page.wait_for_timeout(600)

                info = await _page_info(page)
                if not _same_pair(match_obj["home"], match_obj["away"],
                                  info.get("home", ""), info.get("away", "")):
                    print("[odds/betclic] final page mismatch")
                    return {}

                html = await page.content()
                if api_responses:
                    print(f"[odds/betclic] got {len(api_responses)} API responses")

                odds_api = _parse_api_responses(api_responses, match_obj["home"], match_obj["away"])
                if not odds_api:
                    embedded = _extract_embedded_json(html)
                    if embedded:
                        print(f"[odds/betclic] trying embedded JSON: {len(embedded)} candidates")
                        odds_api = _parse_api_responses(embedded, match_obj["home"], match_obj["away"])

                try:
                    n_el = await page.evaluate("document.querySelectorAll('.marketElement').length")
                    print(f"[odds/betclic] DOM: {n_el} market elements")
                except Exception:
                    pass
                odds_dom = await _parse_dom(page, match_obj["home"], match_obj["away"])
                # DOM zwykle ma pełniejsze O/U; scalenie: API + DOM (DOM nadpisuje kolizje)
                odds = {**odds_api, **odds_dom}
                if odds_api and odds_dom:
                    source = "merged"
                elif odds_dom:
                    source = "dom_structured"
                elif odds_api:
                    source = "api"
                else:
                    source = "none"

                if not odds and listing_fallback_1x2:
                    odds = {"1x2": listing_fallback_1x2}
                    source = "listing_1x2"

                if not odds:
                    print("[odds/betclic] no odds captured")
                    return {}

                print(f"[odds/betclic] source={source} | {len(odds)} markets: {list(odds.keys())}")
                return odds

            finally:
                try:
                    page.remove_listener("response", on_response)
                except Exception:
                    pass
                await page.close()
                await ctx.close()
                await browser.close()

        # Tylko headless — bez okna przeglądarki przy odświeżaniu z UI
        attempts = [(True, "chrome")]
        if sys.platform == "win32":
            attempts = [(True, "chrome"), (True, "msedge")]
        attempts += [(True, None)]

        last_err = None
        for headless, channel in attempts:
            try:
                return await run_attempt(headless=headless, channel=channel)
            except BetclicForbidden as e:
                last_err = e
                print(f"[odds/betclic] blocked: {e} | retry headless={headless} channel={channel}")
            except Exception as e:
                last_err = e
                print(f"[odds/betclic] ERROR headless={headless} channel={channel}: {e}")

        if last_err:
            print(f"[odds/betclic] giving up: {last_err}")
        return {}
