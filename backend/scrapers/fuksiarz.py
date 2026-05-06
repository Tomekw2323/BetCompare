"""
scrapers/fuksiarz.py — Fuksiarz + Etoto (oba używają API Altenar)

Discovery:   XHR interception na stronie listy meczów
Kursy:       Z cache zapisanego podczas discovery (zero dodatkowych requestów)
Format API:  Altenar — eventGames[].gameName + outcomes[].outcomeName/outcomeOdds
"""

import os
import re
from datetime import datetime
import requests
from playwright.async_api import async_playwright

from config import ARGS, LIST_URLS, SPORT_SLUG, FUKSIARZ_BAD
from browser import make_ctx, intercept_json
from utils import (
    valid_match, parse_ts, make_id, day_cutoff,
    slug_pl, first_non_empty, norm,
    canonical_outcome_key, sanitize_markets,
    to_float_threshold, market_key_for_threshold,
    parse_odd,
    soccer_discovery_league_allowed,
    soccer_standard_eight_complete,
)


def _team_side_from_gl(gl: str, home: str, away: str) -> str | None:
    nh, na = norm(home)[:6], norm(away)[:6]
    if nh and nh in gl:
        return "home"
    if na and na in gl:
        return "away"
    return None


def _htft_key_from_outcome(oname: str) -> str | None:
    t = str(oname).strip().upper().replace("–", "/")
    if "/" not in t:
        return None
    parts = [p.strip() for p in t.split("/") if p.strip()]
    if len(parts) != 2:
        return None

    def tok(x: str) -> str | None:
        x = x.upper()
        if x in ("1", "H", "HOME", "GOSPODARZ"):
            return "1"
        if x in ("2", "A", "AWAY", "GOSC", "GOŚĆ", "GOSCIE"):
            return "2"
        if x in ("X", "D", "DRAW", "REMIS", "0"):
            return "x"
        if len(x) == 1:
            if x == "X":
                return "x"
            if x in ("1", "2"):
                return x
        return None

    a, b = tok(parts[0]), tok(parts[1])
    if a and b:
        return f"htft_{a}{b}"
    return None


def _ou_pair_from_raw(raw: dict, game: dict, gl: str, game_name_raw: str) -> tuple[float | None, dict]:
    threshold = None
    arg = game.get("argument")
    if isinstance(arg, (int, float)):
        threshold = float(arg)
    elif isinstance(arg, str):
        try:
            threshold = float(arg.replace(",", "."))
        except (TypeError, ValueError):
            pass
    if threshold is None and "suma" in gl:
        threshold = to_float_threshold(game_name_raw)

    parsed: dict = {}
    for oname, price in raw.items():
        ol = norm(oname)
        olow = str(oname or "").strip().lower()
        t_ = to_float_threshold(oname)
        if (
            ol.startswith("powyzej")
            or ol.startswith("ponad")
            or ol.startswith("over")
            or olow.startswith("o ")
            or (olow.startswith("+") and t_ is not None)
        ):
            parsed["over"] = price
            if threshold is None:
                threshold = t_
        elif (
            ol.startswith("ponizej")
            or ol.startswith("mniej")
            or ol.startswith("under")
            or olow.startswith("u ")
            or (olow.startswith("-") and t_ is not None)
        ):
            parsed["under"] = price
            if threshold is None:
                threshold = t_
    return threshold, parsed


# ── Parser Altenar (wspólny dla Fuksiarz i Etoto) ─────────────────────────────

def extract_altenar_odds(games: list, home: str, away: str) -> dict:
    """
    Parsuje listę eventGames z API Altenar.
    Zwraca ujednolicony słownik rynków.
    """
    markets = {}

    for game in games:
        if not isinstance(game, dict):
            continue

        gl = norm(str(game.get("gameName", "")))

        raw = {}
        for outcome in game.get("outcomes") or []:
            oname = str(outcome.get("outcomeName", "")).strip()
            price = parse_odd(outcome.get("outcomeOdds"))
            if oname and price is not None:
                raw[oname] = price

        if len(raw) < 2:
            continue

        # Debug: pokaż wszystkie nazwy gier gdy brakuje 1x2
        # print(f"  [altenar] gl='{gl}' outcomes={list(raw.keys())[:3]}")

        gn_lower = str(game.get("gameName", "") or "").lower()
        if not any([gl in {"1x2", "mecz"},
                   "podwojna" in gl, "double chance" in gl,
                   "obie" in gl, "strzela" in gl, "btts" in gl,
                   "liczba goli" in gl, "liczba bramek" in gl,
                   "total goals" in gl, "number of goals" in gl, "gole" == gl,
                   "suma" in gl,  # Etoto: "suma 2.5 goli"
                   ("total" in gl and ("gol" in gl or "goal" in gl or "bram" in gl)),
                   ("goal" in gl and "match" in gl),
                   gn_lower.startswith("total") and "suma" in gn_lower,
                   "over/under" in gn_lower.replace(" ", "") or " over under" in f" {gn_lower} ",
                   ("ponizej" in gl and "powyzej" in gl and "gol" in gl),
                   ("poniżej" in gn_lower and "powyżej" in gn_lower and "gol" in gn_lower),
                   "1 polowa" in gl, "half" in gl, "polowa" in gl,
                   "rzutow roznych" in gl, "corner" in gl,
                   "handicap" in gl, "wygra do zera" in gl,
                   "remis" in gl, "zwrot" in gl,
                   "strzeli gola" in gl,
                   "awans" in gl, "qualify" in gn_lower, "kwalifik" in gl,
                   "przedzial" in gl, "przedzia" in gl,
                   "faul" in gl, "spalon" in gl, "odbior" in gl,
                   "celn" in gl, "either half" in gn_lower, "both half" in gn_lower]):
            if os.environ.get("ALTENAR_PRINT_UNKNOWN", "").lower() in ("1", "true", "yes"):
                print(f"  [altenar/unknown] gl='{gl}' outcomes={list(raw.keys())[:3]}")
        if gl in {"1x2", "mecz"} or gl in {"match result", "full time result", "result",
                                   "wynik meczu", "wynik", "kto wygra", "who will win",
                                   "match winner", "1x2 90 min", "mecz wynik"}:
            if "1x2" not in markets:  # weź tylko pierwszy (cały mecz)
                parsed = {
                    canonical_outcome_key(on, home, away): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on, home, away) in {"home", "draw", "away"}
                }
                if {"home", "away"} <= set(parsed):
                    markets["1x2"] = parsed
            continue

        if "podwojna szansa" in gl or "double chance" in gl:
            if "dc" not in markets:  # weź tylko pierwszy (cały mecz, nie połowy)
                parsed = {
                    canonical_outcome_key(on): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on) in {"dc_1x", "dc_12", "dc_x2"}
                }
                if parsed:
                    markets["dc"] = parsed
            continue

        if ("obie" in gl or "strzela" in gl or "btts" in gl) and "polowa" not in gl:
            if "&" in str(game.get("gameName", "") or ""):
                continue  # zakłady łączone (BTTS & O/U) — pomiń
            if "btts" not in markets:  # weź tylko pierwszy (cały mecz)
                parsed = {
                    canonical_outcome_key(on): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on) in {"yes", "no"}
                }
                if {"yes", "no"} <= set(parsed):
                    markets["btts"] = parsed
            continue

        game_name_raw = str(game.get("gameName", ""))

        # Zakład bez remisu
        if (
            ("remis" in gl and "zwrot" in gl)
            or "bez remisu" in gn_lower
            or "draw no bet" in gn_lower
        ) and "polowa" not in gl:
            if "dnb" not in markets:
                parsed = {
                    canonical_outcome_key(on, home, away): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on, home, away) in {"home", "away"}
                }
                if {"home", "away"} <= set(parsed):
                    markets["dnb"] = parsed
            continue

        # Awans (kto awansuje)
        if (
            ("awans" in gl or "to qualify" in gn_lower or "kwalifik" in gl)
            and "sposob" not in gl
            and "method" not in gn_lower
            and "polowa" not in gl
        ):
            if "qualify" not in markets:
                parsed = {
                    canonical_outcome_key(on, home, away): p
                    for on, p in raw.items()
                    if canonical_outcome_key(on, home, away) in {"home", "away"}
                }
                if {"home", "away"} <= set(parsed):
                    markets["qualify"] = parsed
            continue

        # 1. połowa / mecz (HT/FT) — wyniki typu 1/X, 2/2
        _htft_ctx = (
            (("połow" in gn_lower or "polow" in gl) and "mecz" in gn_lower)
            or "half time full time" in gn_lower
            or ("half time" in gn_lower and "full time" in gn_lower)
        )
        if (
            any("/" in str(k) for k in raw.keys())
            and _htft_ctx
            and "podwojna" not in gl
        ):
            if "ht_ft" not in markets:
                sub = {}
                for on, p in raw.items():
                    hk = _htft_key_from_outcome(on)
                    if hk:
                        sub[hk] = p
                if len(sub) >= 2:
                    markets["ht_ft"] = sub
            continue

        # Przedział liczby goli
        if (
            ("przedzial" in gl or "przedzia" in gl or "exact goals" in gn_lower)
            and ("gol" in gl or "bram" in gl or "goal" in gl)
            and "zawod" not in gl
            and "polowa" not in gl
        ):
            if "goal_range" not in markets:
                gr = {}
                for on, p in raw.items():
                    key = "gr_" + re.sub(r"[^a-z0-9]+", "_", norm(str(on))).strip("_")
                    if len(key) > 3:
                        gr[key] = p
                if len(gr) >= 2:
                    markets["goal_range"] = gr
            continue

        # Wygra obie połowy / min. jedną połowę
        if (
            ("obie" in gl and "polow" in gl and "wygra" in gl)
            or "both half" in gn_lower
        ) and "zawod" not in gl:
            side = _team_side_from_gl(gl, home, away)
            if side:
                mkw = f"win_both_halves_{side}"
                if mkw not in markets:
                    parsed = {
                        canonical_outcome_key(on): p
                        for on, p in raw.items()
                        if canonical_outcome_key(on) in {"yes", "no"}
                    }
                    if {"yes", "no"} <= set(parsed):
                        markets[mkw] = parsed
            continue

        if (
            ("przynajmniej" in gl and "polow" in gl and "wygra" in gl)
            or "either half" in gn_lower
        ) and "zawod" not in gl:
            side = _team_side_from_gl(gl, home, away)
            if side:
                mkw = f"win_either_half_{side}"
                if mkw not in markets:
                    parsed = {
                        canonical_outcome_key(on): p
                        for on, p in raw.items()
                        if canonical_outcome_key(on) in {"yes", "no"}
                    }
                    if {"yes", "no"} <= set(parsed):
                        markets[mkw] = parsed
            continue

        # Rzuty rożne O/U (mecz / drużyna)
        is_corners = (
            ("roznych" in gl or "corner" in gl or gl.endswith("rozne"))
            and "gol" not in gl
            and "zawod" not in gl
            and "polowa" not in gl
        )
        if is_corners:
            side = _team_side_from_gl(gl, home, away)
            if side == "home":
                pfx = "team_corners_ou_home_"
            elif side == "away":
                pfx = "team_corners_ou_away_"
            else:
                pfx = "corners_ou_"
            thr, parsed = _ou_pair_from_raw(raw, game, gl, game_name_raw)
            mk = f"{pfx}{str(thr).replace('.', '')}" if thr is not None else None
            if mk and {"over", "under"} <= set(parsed) and mk not in markets:
                markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
            continue

        # Kartki O/U
        if (
            ("kartk" in gl or "yellow card" in gn_lower or "cards shown" in gn_lower)
            and "zawod" not in gl
            and "polowa" not in gl
        ):
            side = _team_side_from_gl(gl, home, away)
            if side == "home":
                pfx = "team_cards_ou_home_"
            elif side == "away":
                pfx = "team_cards_ou_away_"
            else:
                pfx = "cards_ou_"
            thr, parsed = _ou_pair_from_raw(raw, game, gl, game_name_raw)
            mk = f"{pfx}{str(thr).replace('.', '')}" if thr is not None else None
            if mk and {"over", "under"} <= set(parsed) and mk not in markets:
                markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
            continue

        # Strzały / strzały celne
        if (
            ("strzal" in gl or "shot" in gl)
            and "zawod" not in gl
            and "polowa" not in gl
        ):
            sot = "celn" in gl or "on target" in gn_lower or "celnych" in gn_lower
            side = _team_side_from_gl(gl, home, away)
            if sot:
                if side == "home":
                    pfx = "team_shots_on_target_ou_home_"
                elif side == "away":
                    pfx = "team_shots_on_target_ou_away_"
                else:
                    pfx = "shots_on_target_ou_"
            else:
                if side == "home":
                    pfx = "team_shots_ou_home_"
                elif side == "away":
                    pfx = "team_shots_ou_away_"
                else:
                    pfx = "shots_ou_"
            thr, parsed = _ou_pair_from_raw(raw, game, gl, game_name_raw)
            mk = f"{pfx}{str(thr).replace('.', '')}" if thr is not None else None
            if mk and {"over", "under"} <= set(parsed) and mk not in markets:
                markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
            continue

        # Faule, spalone, odbiory (O/U)
        if "faul" in gl and "zawod" not in gl and "polowa" not in gl:
            side = _team_side_from_gl(gl, home, away)
            pfx = (
                "team_fouls_ou_home_" if side == "home"
                else "team_fouls_ou_away_" if side == "away"
                else "fouls_ou_"
            )
            thr, parsed = _ou_pair_from_raw(raw, game, gl, game_name_raw)
            mk = f"{pfx}{str(thr).replace('.', '')}" if thr is not None else None
            if mk and {"over", "under"} <= set(parsed) and mk not in markets:
                markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
            continue

        if ("spalon" in gl or "offsides" in gn_lower) and "zawod" not in gl and "polowa" not in gl:
            side = _team_side_from_gl(gl, home, away)
            pfx = (
                "team_offsides_ou_home_" if side == "home"
                else "team_offsides_ou_away_" if side == "away"
                else "offsides_ou_"
            )
            thr, parsed = _ou_pair_from_raw(raw, game, gl, game_name_raw)
            mk = f"{pfx}{str(thr).replace('.', '')}" if thr is not None else None
            if mk and {"over", "under"} <= set(parsed) and mk not in markets:
                markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
            continue

        if ("odbior" in gl or "tackle" in gn_lower) and "zawod" not in gl and "polowa" not in gl:
            side = _team_side_from_gl(gl, home, away)
            pfx = (
                "team_tackles_ou_home_" if side == "home"
                else "team_tackles_ou_away_" if side == "away"
                else "tackles_ou_"
            )
            thr, parsed = _ou_pair_from_raw(raw, game, gl, game_name_raw)
            mk = f"{pfx}{str(thr).replace('.', '')}" if thr is not None else None
            if mk and {"over", "under"} <= set(parsed) and mk not in markets:
                markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
            continue

        # Etoto: gameName='Suma 2.5 goli'; inne Altenar: „Łączna liczba goli”, „Total (suma)” itd.
        is_total = (
            gl in {"liczba goli", "total goals", "gole", "goals", "goal"}
            or "liczba goli" in gl
            or "liczba bramek" in gl
            or "number of goals" in gl
            or gl.startswith("suma ")
            or ("suma" in gl and "goli" in gl)
            or ("total" in gl and ("gol" in gl or "goal" in gl or "bram" in gl))
            or ("goal" in gl and "match" in gl)
            or (gn_lower.startswith("total") and "suma" in gn_lower)
            or "over/under" in gn_lower.replace(" ", "")
            or " over under" in f" {gn_lower} "
            or ("ponizej" in gl and "powyzej" in gl and "gol" in gl)
            or ("poniżej" in gn_lower and "powyżej" in gn_lower and "gol" in gn_lower)
        )
        # Tylko cały mecz — nie połowy ani „gole w 1. połowie”
        half_total = (
            "1 polowa" in gl
            or "2 polowa" in gl
            or "pierwsza pol" in gl
            or "druga pol" in gl
            or ("polowa" in gl and "goli" in gl)
        )
        if is_total and not half_total:
            team_slugs = {norm(home)[:6], norm(away)[:6]} - {""}
            team_hit = any(ts and ts in gl for ts in team_slugs)
            side = _team_side_from_gl(gl, home, away) if team_hit else None

            threshold, parsed = _ou_pair_from_raw(raw, game, gl, game_name_raw)

            if team_hit and side:
                pfx = "team_ou_home_" if side == "home" else "team_ou_away_"
                mk = f"{pfx}{str(threshold).replace('.', '')}" if threshold is not None else None
                if mk and {"over", "under"} <= set(parsed) and mk not in markets:
                    markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
                continue

            if team_hit and not side:
                continue

            mk = market_key_for_threshold("ou", threshold)
            if mk and {"over", "under"} <= set(parsed):
                if mk not in markets:
                    markets[mk] = {"over": parsed["over"], "under": parsed["under"]}
            continue

        if ("1 polowa" in gl or "half" in gl) and "1x2" in gl:
            parsed = {
                canonical_outcome_key(on, home, away): p
                for on, p in raw.items()
                if canonical_outcome_key(on, home, away) in {"home", "draw", "away"}
            }
            if {"home", "away"} <= set(parsed):
                markets["ht_1x2"] = parsed
            continue

        # ── Koszykówka ────────────────────────────────────────────────────────

        # Moneyline (zwycięzca bez dogrywki lub z dogrywką)
        if gl in {"zwyciezca", "moneyline", "zwyciesca meczu"} or (
            "zwyciezca" in gl and ("dogrywk" in gl or gl == "zwyciezca")
        ):
            if "ml" not in markets:
                parsed = {}
                for on, p in raw.items():
                    ok = canonical_outcome_key(on, home, away)
                    if ok in {"home", "away"}:
                        parsed[ok] = p
                if {"home", "away"} <= set(parsed):
                    markets["ml"] = parsed
            continue

        # Liczba punktów O/U (koszykówka) — gameName zawiera "liczba punktow"
        # outcomeName: "poniżej 220.5", "powyżej 220.5"
        if ("liczba punktow" in gl or "total points" in gl or "punktow" in gl) and (
            "polowa" not in gl and "kwarta" not in gl
            and norm(home)[:5] not in gl and norm(away)[:5] not in gl
        ):
            threshold, parsed = None, {}
            for oname, price in raw.items():
                ol = norm(oname)
                t = to_float_threshold(oname)
                if ol.startswith("powyzej") or ol.startswith("ponad") or ol.startswith("over"):
                    parsed["over"] = price
                    if t is not None:
                        threshold = t
                elif ol.startswith("ponizej") or ol.startswith("mniej") or ol.startswith("under"):
                    parsed["under"] = price
                    if t is not None and threshold is None:
                        threshold = t
            if threshold and {"over", "under"} <= set(parsed):
                mk = f"pts_ou_{str(threshold).replace('.', '')}"
                if mk not in markets:
                    markets[mk] = {"over": parsed["over"], "under": parsed["under"],
                                   "threshold": threshold}
            continue

        # Handicap punktowy
        if "handicap" in gl and (
            "polowa" not in gl and "kwarta" not in gl
            and norm(home)[:5] not in gl and norm(away)[:5] not in gl
        ):
            threshold, parsed = None, {}
            for oname, price in raw.items():
                ok = canonical_outcome_key(oname, home, away)
                if ok in {"home", "away"}:
                    parsed[ok] = price
                    if threshold is None:
                        threshold = to_float_threshold(oname)
            if threshold is not None and {"home", "away"} <= set(parsed):
                mk = f"hcp_{str(threshold).replace('.', '').replace('-', 'm')}"
                if mk not in markets:
                    markets[mk] = {**parsed, "threshold": threshold}
            continue

    return sanitize_markets(markets)


# ── Discovery (Fuksiarz jako źródło listy meczów) ─────────────────────────────

def _parse_fuksiarz_response(responses: list, now: datetime, cutoff: datetime, sport: str) -> list:
    matches = []
    for resp in responses:
        if "fuksiarz.pl" not in resp.get("url", ""):
            continue
        data = resp.get("data")
        if not isinstance(data, dict):
            continue
        events = data.get("data", [])
        if not isinstance(events, list):
            continue

        for ev in events:
            if not isinstance(ev, dict):
                continue
            cat1 = str(ev.get("category1Name", "")).lower()
            if any(bad in cat1 for bad in FUKSIARZ_BAD):
                continue

            participants = sorted(ev.get("participants", []), key=lambda x: x.get("number", 0))
            home, away = "", ""
            if len(participants) >= 2:
                home = str(participants[0].get("name", "")).strip()
                away = str(participants[1].get("name", "")).strip()
            if not home:
                name = str(ev.get("eventName", ""))
                for sep in [" - ", " vs ", " – "]:
                    if sep in name:
                        home, away = [x.strip() for x in name.split(sep, 1)]
                        break

            if not valid_match(home, away):
                continue
            dt = parse_ts(ev.get("eventStart"))
            if dt and (dt < now or dt > cutoff):
                continue

            league = first_non_empty(ev.get("category3Name"), ev.get("category2Name"), "")
            if sport == "soccer" and not soccer_discovery_league_allowed(league):
                continue

            matches.append({
                "id":     make_id(home, away, sport, dt),
                "home":   home,
                "away":   away,
                "league": league,
                "dt":     dt.isoformat() if dt else "",
                "sport":  sport,
                "hints": {
                    "fuksiarz": {
                        "external_id": str(ev.get("eventId", "")),
                        "slug": f"{slug_pl(home)}-{slug_pl(away)}-{ev.get('eventId','')}",
                        "sport_slug": SPORT_SLUG["fuksiarz"].get(sport, "pilka-nozna"),
                        "games_cache": ev.get("eventGames", []),
                    }
                },
            })
    return matches


async def discover(sport: str, days: int) -> list:
    """Pobiera listę meczów z Fuksiarz. Zwraca listę match_obj."""
    now = datetime.now()
    cutoff = day_cutoff(days)
    url = LIST_URLS["fuksiarz"][sport]

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()
        try:
            responses = await intercept_json(page, url, wait_ms=8000)
            print(f"[discover] {len(responses)} responses from Fuksiarz")
        finally:
            await page.close()
            await ctx.close()
            await browser.close()

    matches = _parse_fuksiarz_response(responses, now, cutoff, sport)

    deduped = {}
    for m in matches:
        mid = m["id"]
        if mid in deduped:
            old = deduped[mid]["hints"]["fuksiarz"].get("games_cache", [])
            new = m["hints"]["fuksiarz"].get("games_cache", [])
            if len(new) > len(old):
                deduped[mid]["hints"]["fuksiarz"]["games_cache"] = new
        else:
            deduped[mid] = m

    result = sorted(deduped.values(), key=lambda x: x.get("dt", ""))
    print(f"[discover] {len(result)} unique matches (cutoff: days={days})")
    return result


# ── Kursy Fuksiarz ────────────────────────────────────────────────────────────

def get_odds(match_obj: dict, sport: str) -> dict:
    """Zwraca kursy z cache Fuksiarz (zapisanego przy discovery)."""
    hint = (match_obj.get("hints") or {}).get("fuksiarz") or {}
    games = hint.get("games_cache", []) or []
    event_id = str(hint.get("external_id", "") or "").strip()
    home = match_obj.get("home", "")
    away = match_obj.get("away", "")

    odds_cache = extract_altenar_odds(games, home, away) if games else {}
    if odds_cache:
        print(f"[odds/fuksiarz] {len(odds_cache)} markets from cache: {list(odds_cache.keys())}")
        if sport != "soccer":
            return odds_cache
        if soccer_standard_eight_complete(odds_cache):
            return odds_cache

    # Fallback: listing cache bywa ucięty (np. bez O/U 0.5 i 1.5), dociągnij pełny event.
    if event_id:
        try:
            url = f"https://fuksiarz.pl/rest/market/events/{event_id}"
            r = requests.get(url, timeout=35)
            if r.status_code == 200:
                payload = r.json()
                data = payload.get("data", payload)
                if isinstance(data, list) and data:
                    data = data[0]
                games_full = data.get("eventGames") if isinstance(data, dict) else []
                if isinstance(games_full, list) and games_full:
                    odds_full = extract_altenar_odds(games_full, home, away)
                    if odds_full:
                        print(f"[odds/fuksiarz] {len(odds_full)} markets from /events/{event_id}")
                        return odds_full
        except Exception as e:
            print(f"[odds/fuksiarz] /events/{event_id} error: {e}")

    if not odds_cache:
        print(f"[odds/fuksiarz] no odds for {home} vs {away}")
    return odds_cache
