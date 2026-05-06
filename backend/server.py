"""
server.py — Flask API
Tylko definicje tras HTTP. Logika biznesowa w osobnych modułach.

Trasy:
  GET  /api/status
  GET  /api/bookmakers
  GET  /api/matches?sport=soccer&days=1
  GET  /api/matches/<mid>
  GET  /api/matches/<mid>/odds/<bk>
  GET  /api/matches/<mid>/comparison
  POST /api/refresh  (alias: /api/matches/refresh)
  POST /api/matches/<mid>/refresh/<bk>
  GET  /api/cache/clear
  GET  /           → static frontend
"""

import os
import asyncio
import inspect
import threading
from datetime import datetime

from flask import Flask, jsonify, request
from flask_cors import CORS

from config import BOOKMAKERS, MATCH_TTL, ODDS_TTL, EMPTY_TTL, CORE_MARKETS
from store import (
    cache_get, cache_set, cache_delete, cache_clear_prefix,
    store_get, store_upsert, store_clear, store_count, store_all,
)
from markets_soccer import soccer_keep_allowed_markets
from utils import (
    sanitize_markets, parse_ts, day_cutoff, sim, norm,
    canonical_outcome_key, parse_odd, to_float_threshold, market_key_for_threshold,
    soccer_youth_academy_pair, soccer_keep_only_standard_eight,
)
from compare import build_comparison
from scrapers import SCRAPER_REGISTRY, DISCOVER_REGISTRY


app = Flask(
    __name__,
    static_folder=os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"),
    static_url_path="",
)
CORS(app)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _in_date_range(dt_iso: str, now: datetime, cutoff: datetime) -> bool:
    """Czy mecz mieści się w przedziale [now, cutoff]."""
    if not dt_iso:
        return False
    dt = parse_ts(dt_iso)
    return dt is not None and now <= dt <= cutoff


_EPL_TEAM_HINTS = (
    "arsenal", "aston villa", "bournemouth", "brentford", "brighton",
    "chelsea", "crystal palace", "everton", "fulham", "ipswich",
    "leicester", "liverpool", "manchester city", "manchester united",
    "newcastle", "nottingham forest", "southampton", "tottenham",
    "west ham", "wolves", "wolverhampton",
)


def _is_epl_team(name: str) -> bool:
    n = norm(name or "")
    if not n:
        return False
    for hint in _EPL_TEAM_HINTS:
        if hint in n or n in hint:
            return True
    return False


def _soccer_target_scope_allowed(league: str, home: str = "", away: str = "") -> bool:
    """
    Zakres UI: tylko Top5 + Liga Mistrzów (bez sezonówek).
    """
    raw = str(league or "").strip()
    if not raw:
        return False
    n = norm(raw)
    if any(x in n for x in ("zakl sezon", "zak sezon", "zaklady sezonowe", "outright", "dlugoterminow")):
        return False
    if "liga mistrzow" in n or "champions league" in n:
        return True
    if "premier league" in n:
        if any(x in n for x in ("egypt", "egipt", "israel", "izrael", "scottish", "szkoc")):
            return False
        if "anglia" in n or "england" in n:
            return True
        # Gdy źródło daje tylko "Premier League" bez kraju, użyj nazw drużyn.
        return _is_epl_team(home) and _is_epl_team(away)
    if "bundesliga" in n:
        if any(x in n for x in ("2 bundes", "druga", "zweite", "austria", "szwajc", "swiss")):
            return False
        return ("niemc" in n or "germany" in n or n.strip() == "bundesliga")
    if "la liga" in n and "segunda" not in n:
        return True
    if "serie a" in n:
        if "serie b" in n or "serie c" in n:
            return False
        if any(x in n for x in ("brazyl", "argent", "ecuador", "peru", "urug", "chile", "paragu", "colombi", "carioca", "paulista", "liga premier")):
            return False
        return ("wloch" in n or "ital" in n or n.strip() == "serie a")
    if "ligue 1" in n and ("france" in n or "franc" in n or "uber eats" in n):
        return True
    return False


def _quick_altenar_1x2(games: list, home: str, away: str) -> dict | None:
    """Wyciąga kursy 1X2 z games_cache Fuksiarz/Etoto (zero scrapowania)."""
    if not games:
        return None
    for game in games:
        if not isinstance(game, dict):
            continue
        gl = norm(str(game.get("gameName", "")))
        if gl not in {
            "1x2", "match result", "full time result", "result",
            "wynik meczu", "wynik", "kto wygra", "who will win",
            "match winner", "1x2 90 min", "mecz wynik",
        }:
            continue
        parsed = {}
        for outcome in game.get("outcomes") or []:
            if not isinstance(outcome, dict):
                continue
            oname = str(outcome.get("outcomeName", "")).strip()
            price = parse_odd(outcome.get("outcomeOdds"))
            if not oname or price is None:
                continue
            ok = canonical_outcome_key(oname, home, away)
            if ok in {"home", "draw", "away"}:
                parsed[ok] = price
        if {"home", "away"} <= set(parsed):
            return parsed
    return None


def _quick_altenar_core(games: list, home: str, away: str, sport: str) -> dict:
    """Wyciąga core rynki z games_cache (Fuksiarz/Etoto) bez scrapowania."""
    core = CORE_MARKETS.get(sport, set()) or set()
    if not core or not games:
        return {}

    out = {}
    for game in games:
        if not isinstance(game, dict):
            continue
        gl = norm(str(game.get("gameName", "")))

        if "1x2" in core and gl in {
            "1x2", "match result", "full time result", "result",
            "wynik meczu", "wynik", "kto wygra", "who will win",
            "match winner", "1x2 90 min", "mecz wynik",
        } and "1x2" not in out:
            parsed = {}
            for outcome in game.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                oname = str(outcome.get("outcomeName", "")).strip()
                price = parse_odd(outcome.get("outcomeOdds"))
                if not oname or price is None:
                    continue
                ok = canonical_outcome_key(oname, home, away)
                if ok in {"home", "draw", "away"}:
                    parsed[ok] = price
            if {"home", "away"} <= set(parsed):
                out["1x2"] = parsed
            continue

        if "dc" in core and ("podwojna szansa" in gl or "double chance" in gl) and "dc" not in out:
            parsed = {}
            for outcome in game.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                oname = str(outcome.get("outcomeName", "")).strip()
                price = parse_odd(outcome.get("outcomeOdds"))
                if not oname or price is None:
                    continue
                ok = canonical_outcome_key(oname)
                if ok in {"dc_1x", "dc_12", "dc_x2"}:
                    parsed[ok] = price
            if parsed:
                out["dc"] = parsed
            continue

        if "btts" in core and ("obie" in gl or "strzela" in gl or "btts" in gl) and "polowa" not in gl and "btts" not in out:
            parsed = {}
            for outcome in game.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                oname = str(outcome.get("outcomeName", "")).strip()
                price = parse_odd(outcome.get("outcomeOdds"))
                if not oname or price is None:
                    continue
                ok = canonical_outcome_key(oname)
                if ok in {"yes", "no"}:
                    parsed[ok] = price
            if {"yes", "no"} <= set(parsed):
                out["btts"] = {"yes": parsed["yes"], "no": parsed["no"]}
            continue

        if "ou_25" in core:
            is_total = (
                gl in {"liczba goli", "total goals", "gole"}
                or gl.startswith("suma ")
                or ("suma" in gl and "goli" in gl)
            )
            if is_total and "polowa" not in gl:
                threshold = to_float_threshold(str(game.get("gameName", "")))
                if threshold is None:
                    for outcome in game.get("outcomes") or []:
                        if not isinstance(outcome, dict):
                            continue
                        threshold = to_float_threshold(str(outcome.get("outcomeName", "")))
                        if threshold is not None:
                            break
                mk = market_key_for_threshold("ou", threshold)
                if mk != "ou_25":
                    continue
                parsed = {}
                for outcome in game.get("outcomes") or []:
                    if not isinstance(outcome, dict):
                        continue
                    oname = str(outcome.get("outcomeName", "")).strip()
                    price = parse_odd(outcome.get("outcomeOdds"))
                    if not oname or price is None:
                        continue
                    ok = canonical_outcome_key(oname)
                    if ok in {"over", "under"}:
                        parsed[ok] = price
                if {"over", "under"} <= set(parsed):
                    out["ou_25"] = {"over": parsed["over"], "under": parsed["under"]}
                continue

    return sanitize_markets(out)


def _quick_1x2_odds(match_obj: dict) -> dict:
    """Zwraca kursy 1x2 dostępne od razu z hints (bez dodatkowego scrapowania)."""
    home = match_obj.get("home", "")
    away = match_obj.get("away", "")
    hints = match_obj.get("hints", {}) or {}
    quick = {}

    f_games = (hints.get("fuksiarz") or {}).get("games_cache", [])
    f_1x2 = _quick_altenar_1x2(f_games, home, away)
    if f_1x2:
        quick["fuksiarz"] = {"1x2": f_1x2}

    e_games = (hints.get("etoto") or {}).get("games_cache", [])
    e_1x2 = _quick_altenar_1x2(e_games, home, away)
    if e_1x2:
        quick["etoto"] = {"1x2": e_1x2}

    b_hint = hints.get("betclic") or {}
    b_1x2 = b_hint.get("odds_1x2")
    if isinstance(b_1x2, dict):
        parsed = {k: parse_odd(v) for k, v in b_1x2.items() if k in {"home", "draw", "away"}}
        if {"home", "draw", "away"} <= set(parsed):
            quick["betclic"] = {"1x2": parsed}

    for bk, odds in list(quick.items()):
        quick[bk] = _swap_odds_if_needed(match_obj, bk, odds)
    return quick


def _betclic_hint_1x2(match_obj: dict) -> dict:
    """Lekki fallback 1x2 z hintu discovery Betclic (gdy anti-bot blokuje pełny scrape)."""
    b_hint = (match_obj.get("hints") or {}).get("betclic") or {}
    b_1x2 = b_hint.get("odds_1x2")
    if not isinstance(b_1x2, dict):
        return {}
    parsed = {k: parse_odd(v) for k, v in b_1x2.items() if k in {"home", "draw", "away"}}
    if {"home", "draw", "away"} <= set(parsed):
        return {"1x2": parsed}
    return {}


# ── Discovery wszystkich bukmacherów (równolegle) ─────────────────────────────

def _hint_swapped(match_obj: dict, bk: str) -> bool:
    hint = (match_obj.get("hints") or {}).get(bk) or {}
    return bool(hint.get("_swapped") or hint.get("swapped"))


def _swap_market_key(mk: str) -> str:
    if mk.startswith("team_ou_home_"):
        return "team_ou_away_" + mk[len("team_ou_home_"):]
    if mk.startswith("team_ou_away_"):
        return "team_ou_home_" + mk[len("team_ou_away_"):]
    if mk.startswith("team_corners_ou_home_"):
        return "team_corners_ou_away_" + mk[len("team_corners_ou_home_"):]
    if mk.startswith("team_corners_ou_away_"):
        return "team_corners_ou_home_" + mk[len("team_corners_ou_away_"):]
    if mk.startswith("team_cards_ou_home_"):
        return "team_cards_ou_away_" + mk[len("team_cards_ou_home_"):]
    if mk.startswith("team_cards_ou_away_"):
        return "team_cards_ou_home_" + mk[len("team_cards_ou_away_"):]
    if mk.startswith("team_shots_ou_home_"):
        return "team_shots_ou_away_" + mk[len("team_shots_ou_home_"):]
    if mk.startswith("team_shots_ou_away_"):
        return "team_shots_ou_home_" + mk[len("team_shots_ou_away_"):]
    if mk.startswith("team_shots_on_target_ou_home_"):
        return "team_shots_on_target_ou_away_" + mk[len("team_shots_on_target_ou_home_"):]
    if mk.startswith("team_shots_on_target_ou_away_"):
        return "team_shots_on_target_ou_home_" + mk[len("team_shots_on_target_ou_away_"):]
    if mk.startswith("team_fouls_ou_home_"):
        return "team_fouls_ou_away_" + mk[len("team_fouls_ou_home_"):]
    if mk.startswith("team_fouls_ou_away_"):
        return "team_fouls_ou_home_" + mk[len("team_fouls_ou_away_"):]
    if mk.startswith("team_offsides_ou_home_"):
        return "team_offsides_ou_away_" + mk[len("team_offsides_ou_home_"):]
    if mk.startswith("team_offsides_ou_away_"):
        return "team_offsides_ou_home_" + mk[len("team_offsides_ou_away_"):]
    if mk.startswith("team_tackles_ou_home_"):
        return "team_tackles_ou_away_" + mk[len("team_tackles_ou_home_"):]
    if mk.startswith("team_tackles_ou_away_"):
        return "team_tackles_ou_home_" + mk[len("team_tackles_ou_away_"):]
    if mk == "win_both_halves_home":
        return "win_both_halves_away"
    if mk == "win_both_halves_away":
        return "win_both_halves_home"
    if mk == "win_either_half_home":
        return "win_either_half_away"
    if mk == "win_either_half_away":
        return "win_either_half_home"
    return mk


def _swap_market_outcomes(outs: dict) -> dict:
    if not isinstance(outs, dict):
        return {}
    swapped = dict(outs)
    if "home" in swapped or "away" in swapped:
        swapped["home"], swapped["away"] = swapped.get("away"), swapped.get("home")
    if "dc_1x" in swapped or "dc_x2" in swapped:
        swapped["dc_1x"], swapped["dc_x2"] = swapped.get("dc_x2"), swapped.get("dc_1x")
    return {k: v for k, v in swapped.items() if v is not None}


def _swap_odds_if_needed(match_obj: dict, bk: str, odds: dict | None) -> dict:
    if not odds or not isinstance(odds, dict):
        return {}
    if not _hint_swapped(match_obj, bk):
        return odds

    out = {}
    for mk, outs in odds.items():
        if not isinstance(outs, dict):
            continue
        swapped_mk = _swap_market_key(mk)
        swapped_outs = _swap_market_outcomes(outs)
        if not swapped_outs:
            continue
        if swapped_mk in out:
            out[swapped_mk].update(swapped_outs)
        else:
            out[swapped_mk] = swapped_outs
    return sanitize_markets(out)


def _merge_hints(target: dict, incoming: dict, mark_swapped: bool) -> None:
    if not isinstance(incoming, dict):
        return
    for bk, hint in incoming.items():
        current = target.get(bk)
        if isinstance(current, dict):
            merged = dict(current)
        else:
            merged = {}
        if isinstance(hint, dict):
            merged.update(hint)
        if mark_swapped:
            merged["_swapped"] = True
        else:
            merged.setdefault("_swapped", False)
        target[bk] = merged

DISCOVER_TIMEOUT_SEC = 75


def _run_discover_job(fn, sport: str, days: int):
    """
    Uruchamia discover bukmachera w wątku:
    - funkcje async przez run_async
    - funkcje sync bezpośrednio
    """
    if inspect.iscoroutinefunction(fn):
        return run_async(fn(sport, days))
    res = fn(sport, days)
    if inspect.isawaitable(res):
        return run_async(res)
    return res


async def _discover_all(sport: str, days: int) -> list:
    # Limit równoległości — max 3 przeglądarki jednocześnie
    sem = asyncio.Semaphore(3)

    async def _safe_call(bk: str, fn):
        async with sem:
            try:
                print(f"[discover/{bk}] start")
                res = await asyncio.wait_for(
                    asyncio.to_thread(_run_discover_job, fn, sport, days),
                    timeout=DISCOVER_TIMEOUT_SEC,
                )
                print(f"[discover/{bk}] done: {len(res) if isinstance(res, list) else '?'} matches")
                return res if isinstance(res, list) else []
            except asyncio.TimeoutError:
                print(f"[discover/{bk}] timeout after {DISCOVER_TIMEOUT_SEC}s")
                return []
            except Exception as e:
                print(f"[discover/{bk}] error: {e}")
                return []

    items = [(bk, fn) for bk, fn in DISCOVER_REGISTRY.items() if fn is not None]
    results = await asyncio.gather(*[_safe_call(bk, fn) for bk, fn in items])

    merged = []
    for batch in results:
        if isinstance(batch, list):
            merged.extend(batch)

    def _dt(m: dict):
        return parse_ts(m.get("dt", "")) if isinstance(m, dict) else None

    def _team_same(a_name: str, b_name: str) -> bool:
        na = norm(a_name or "")
        nb = norm(b_name or "")
        if not na or not nb:
            return False
        if na == nb:
            return True
        if sim(na, nb) > 0.72:
            return True
        short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
        if len(short) >= 6 and (f" {short} " in f" {long_} "):
            return True
        s_tokens = [t for t in short.split() if len(t) >= 3]
        l_tokens = set(long_.split())
        if len(s_tokens) >= 2 and all(t in l_tokens for t in s_tokens):
            return True
        # Skróty typu PSG <-> Paris Saint Germain, OM <-> Olympique Marseille.
        long_tokens = [t for t in long_.split() if t]
        if 2 <= len(short) <= 5 and len(long_tokens) >= 2:
            initials = "".join(t[0] for t in long_tokens if t and t[0].isalnum())
            if initials == short:
                return True
        return False

    def _match_orientation(a: dict, b: dict) -> str | None:
        if a.get("sport") != b.get("sport"):
            return None
        ah, aa = (a.get("home", "") or ""), (a.get("away", "") or "")
        bh, ba = (b.get("home", "") or ""), (b.get("away", "") or "")
        if not ah or not aa or not bh or not ba:
            return None
        adt, bdt = _dt(a), _dt(b)
        if adt and bdt:
            if abs((adt - bdt).total_seconds()) > 3 * 60 * 60:
                return None
        direct  = _team_same(ah, bh) and _team_same(aa, ba)
        swapped = _team_same(ah, ba) and _team_same(aa, bh)
        if direct:
            return "direct"
        if swapped:
            return "swapped"
        return None

    merged_matches = []
    for m in merged:
        if not isinstance(m, dict):
            continue
        if m.get("sport") != sport:
            m["sport"] = sport
        if not m.get("home") or not m.get("away"):
            continue
        if sport == "soccer" and soccer_youth_academy_pair(m.get("home", ""), m.get("away", "")):
            continue
        hints = m.setdefault("hints", {})
        for bk, hint in list(hints.items()):
            if isinstance(hint, dict):
                hint.setdefault("_swapped", False)
            else:
                hints[bk] = {"_swapped": False}

        hit = None
        orientation = None
        for existing in merged_matches:
            orientation = _match_orientation(existing, m)
            if orientation:
                hit = existing
                break

        if not hit:
            merged_matches.append(m)
            continue

        _merge_hints(hit.setdefault("hints", {}), m.get("hints", {}), mark_swapped=(orientation == "swapped"))
        if not hit.get("league") and m.get("league"):
            hit["league"] = m["league"]
        if not hit.get("dt") and m.get("dt"):
            hit["dt"] = m["dt"]

    by_id = {}
    for m in merged_matches:
        mid = m.get("id")
        if not mid:
            continue
        if mid not in by_id:
            by_id[mid] = m
        else:
            _merge_hints(by_id[mid].setdefault("hints", {}), m.get("hints", {}), mark_swapped=False)
            if not by_id[mid].get("league") and m.get("league"):
                by_id[mid]["league"] = m["league"]

    return list(by_id.values())


# ── Preload wszystkich kursów ──────────────────────────────────────────────────

_preload_lock  = threading.Lock()
_preload_state = {
    "running": False,
    "done":    0,
    "total":   0,
    "errors":  0,
    "current": "",
}


def _do_preload(matches: list, sport: str):
    """Ładuje kursy dla wszystkich meczów × bukmacherów w tle."""
    bookmakers = list(BOOKMAKERS.keys())
    total = len(matches) * len(bookmakers)
    with _preload_lock:
        _preload_state.update(running=True, done=0, total=total, errors=0, current="")

    _do_preload_inner(matches, sport, bookmakers)


def _do_preload_inner(matches: list, sport: str, bookmakers: list):
    for match_obj in matches:
        label = f"{match_obj.get('home','')} vs {match_obj.get('away','')}"
        for bk in bookmakers:
            with _preload_lock:
                _preload_state["current"] = f"{label} [{bk}]"

            ck = f"odds_{match_obj['id']}_{bk}"
            if cache_get(ck, ODDS_TTL) is not None:
                with _preload_lock:
                    _preload_state["done"] += 1
                continue
            if cache_get(f"{ck}__empty", EMPTY_TTL) is not None:
                with _preload_lock:
                    _preload_state["done"] += 1
                continue

            scraper = SCRAPER_REGISTRY.get(bk)
            if not scraper:
                with _preload_lock:
                    _preload_state["done"] += 1
                continue

            try:
                if inspect.iscoroutinefunction(scraper):
                    odds = run_async(scraper(match_obj, sport))
                else:
                    odds = scraper(match_obj, sport)
                odds = _finalize_match_odds(odds, sport)
                odds = _swap_odds_if_needed(match_obj, bk, odds)
                if odds:
                    cache_set(ck, odds)
                else:
                    cache_set(f"{ck}__empty", True)
                print(f"[preload] {label} | {bk}: {len(odds)} markets")
            except Exception as e:
                print(f"[preload] {label} | {bk}: ERROR {e}")
                with _preload_lock:
                    _preload_state["errors"] += 1
            finally:
                with _preload_lock:
                    _preload_state["done"] += 1

    with _preload_lock:
        _preload_state.update(running=False, current="")


# ── Async runner ──────────────────────────────────────────────────────────────

def run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        asyncio.set_event_loop(None)
        loop.close()


def _call_scraper_odds(scraper, match_obj: dict, sport: str):
    """Wywołuje get_odds bukmachera (sync lub async)."""
    if scraper is None:
        return None
    if inspect.iscoroutinefunction(scraper):
        return run_async(scraper(match_obj, sport))
    return scraper(match_obj, sport)


def _finalize_match_odds(odds: dict | None, sport: str) -> dict:
    """Sanityzacja + dla piłki twardo 8 kanonicznych rynków (spójnie między BK)."""
    o = sanitize_markets(odds or {})
    if sport == "soccer":
        return soccer_keep_only_standard_eight(soccer_keep_allowed_markets(o))
    return o


# ── Serializacja meczu do API ─────────────────────────────────────────────────

def to_api(match_obj: dict) -> dict:
    return {
        "id":                 match_obj["id"],
        "sport":              match_obj.get("sport", "soccer"),
        "homeTeam":           match_obj["home"],
        "awayTeam":           match_obj["away"],
        "league":             match_obj.get("league", ""),
        "commenceTime":       match_obj.get("dt", ""),
        "hintsReady": [
            bk for bk in match_obj.get("hints", {})
            if bk not in {"fuksiarz", "etoto", "betfan"}
            or match_obj["hints"][bk].get("games_cache")
        ],
        "availableBookmakers": list(BOOKMAKERS.keys()),
    }


# ── Trasy ─────────────────────────────────────────────────────────────────────

@app.route("/api/status")
def api_status():
    return jsonify({
        "status":  "ok",
        "version": "v23",
        "matches": store_count(),
        "time":    datetime.now().isoformat(),
    })


@app.route("/api/bookmakers")
def api_bookmakers():
    return jsonify(BOOKMAKERS)


@app.route("/api/matches")
def api_matches():
    sport = request.args.get("sport", "soccer")
    try:
        days = max(1, min(int(request.args.get("days", "1")), 7))
    except Exception:
        days = 1

    ck = f"matches_{sport}_{days}"
    cached = cache_get(ck, MATCH_TTL)
    if cached is not None:
        if store_count() == 0 and cached:
            raw_refill = run_async(_discover_all(sport, days))
            for m in raw_refill:
                store_upsert(m)
        return jsonify({"matches": cached, "cached": True, "count": len(cached)})

    raw = run_async(_discover_all(sport, days))
    for m in raw:
        store_upsert(m)

    now_dt    = datetime.now()
    cutoff_dt = day_cutoff(days)
    all_stored = store_all()
    api_list = []
    for m in all_stored:
        if m.get("sport") != sport:
            continue
        if not _in_date_range(m.get("dt", ""), now_dt, cutoff_dt):
            continue
        if sport == "soccer" and not _soccer_target_scope_allowed(
            m.get("league", ""),
            m.get("home", ""),
            m.get("away", ""),
        ):
            continue
        payload = to_api(m)
        quick = _quick_1x2_odds(m)
        if quick:
            payload["quickComparison"] = build_comparison(quick)
        api_list.append(payload)
    cache_set(ck, api_list)
    return jsonify({"matches": api_list, "cached": False, "count": len(api_list)})


@app.route("/api/matches/<mid>")
def api_match(mid):
    match_obj = store_get(mid)
    if not match_obj:
        return jsonify({"error": "not found"}), 404
    return jsonify(to_api(match_obj))


@app.route("/api/matches/<mid>/odds/<bk>")
def api_odds(mid, bk):
    match_obj = store_get(mid)
    if not match_obj:
        return jsonify({"error": "match not found"}), 404
    if bk not in BOOKMAKERS:
        return jsonify({"error": f"unknown bookmaker: {bk}"}), 400

    sport = match_obj.get("sport", "soccer")
    ck = f"odds_{mid}_{bk}"
    cached = cache_get(ck, ODDS_TTL)
    if cached is not None:
        markets = _swap_odds_if_needed(match_obj, bk, _finalize_match_odds(cached, sport))
        return jsonify({
            "bookmaker": bk,
            "markets": markets,
            "cached": True,
        })
    cached_empty = cache_get(f"{ck}__empty", EMPTY_TTL)
    if cached_empty is not None:
        return jsonify({"bookmaker": bk, "markets": {}, "cached": True})

    scraper = SCRAPER_REGISTRY.get(bk)
    if not scraper:
        return jsonify({"bookmaker": bk, "markets": {}, "cached": False})

    try:
        if inspect.iscoroutinefunction(scraper):
            odds = run_async(scraper(match_obj, sport))
        else:
            odds = scraper(match_obj, sport)
    except Exception as e:
        print(f"[api/odds/{bk}] {e}")
        return jsonify({"bookmaker": bk, "markets": {}, "error": str(e), "cached": False}), 500

    odds = _finalize_match_odds(odds, sport)
    odds = _swap_odds_if_needed(match_obj, bk, odds)
    if not odds and bk == "betclic":
        hint_odds = _swap_odds_if_needed(match_obj, bk, _finalize_match_odds(_betclic_hint_1x2(match_obj), sport))
        if hint_odds:
            odds = hint_odds
    if odds:
        cache_set(ck, odds)
        cache_delete(f"{ck}__empty")
    else:
        cache_set(f"{ck}__empty", True)
        cache_delete(ck)
    return jsonify({"bookmaker": bk, "markets": odds, "cached": False})


@app.route("/api/matches/<mid>/comparison")
def api_comparison(mid):
    match_obj = store_get(mid)
    if not match_obj:
        # Frontend może pytać o stare ID (np. U21) — 200 + puste zamiast lawiny 404 w logach
        return jsonify({
            "match_id": mid,
            "home_team": "",
            "away_team": "",
            "comparison": {},
            "bookmakers_loaded": [],
            "stale": True,
        })

    full = str(request.args.get("full", "1")).lower() not in {"0", "false", "no", "off"}
    sport = match_obj.get("sport", "soccer")
    all_odds = {}

    for bk in BOOKMAKERS:
        ck = f"odds_{mid}_{bk}"
        cached = cache_get(ck, ODDS_TTL)
        if cached is not None:
            odds = _swap_odds_if_needed(match_obj, bk, _finalize_match_odds(cached, sport))
            if odds:
                all_odds[bk] = odds
            continue

        if cache_get(f"{ck}__empty", EMPTY_TTL) is not None:
            continue

        if not full:
            continue

        scraper = SCRAPER_REGISTRY.get(bk)
        if not scraper:
            continue
        try:
            odds = _call_scraper_odds(scraper, match_obj, sport)
            odds = _swap_odds_if_needed(match_obj, bk, _finalize_match_odds(odds, sport))
            if not odds and bk == "betclic":
                odds = _swap_odds_if_needed(match_obj, bk, _finalize_match_odds(_betclic_hint_1x2(match_obj), sport))
            if odds:
                all_odds[bk] = odds
                cache_set(ck, odds)
                cache_delete(f"{ck}__empty")
            else:
                cache_set(f"{ck}__empty", True)
        except Exception:
            cache_set(f"{ck}__empty", True)

    # Lekki fallback pod szybki podgląd kart (gdy full=0 i brak cache)
    if not full and "betclic" not in all_odds:
        try:
            b_1x2 = match_obj.get("hints", {}).get("betclic", {}).get("odds_1x2")
            if isinstance(b_1x2, dict):
                parsed = {k: parse_odd(v) for k, v in b_1x2.items() if k in {"home", "draw", "away"}}
                if {"home", "draw", "away"} <= set(parsed):
                    all_odds["betclic"] = _swap_odds_if_needed(
                        match_obj,
                        "betclic",
                        {"1x2": {k: v for k, v in parsed.items() if v is not None}},
                    )
        except Exception:
            pass

    return jsonify({
        "match_id":          mid,
        "home_team":         match_obj["home"],
        "away_team":         match_obj["away"],
        "comparison":        build_comparison(all_odds),
        "bookmakers_loaded": list(all_odds.keys()),
    })


@app.route("/api/refresh", methods=["POST"])
@app.route("/api/matches/refresh", methods=["POST"])
def api_refresh():
    sport = (request.json or {}).get("sport", "soccer")
    cache_clear_prefix(f"matches_{sport}")
    cache_clear_prefix(f"odds_")
    return jsonify({"ok": True})


@app.route("/api/matches/<mid>/refresh/<bk>", methods=["POST"])
def api_refresh_bk(mid, bk):
    cache_delete(f"odds_{mid}_{bk}")
    cache_delete(f"odds_{mid}_{bk}__empty")
    return jsonify({"ok": True})


@app.route("/api/cache/clear")
def api_cache_clear():
    cache_clear_prefix("")
    return jsonify({"ok": True})


@app.route("/api/preload", methods=["POST"])
def api_preload():
    with _preload_lock:
        if _preload_state["running"]:
            return jsonify({"ok": False, "reason": "already running"})

    body      = request.json or {}
    sport     = body.get("sport", "soccer")
    days      = int(body.get("days", 1))
    match_ids = body.get("match_ids")

    all_stored = store_all()

    if match_ids:
        id_set  = set(match_ids)
        matches = [m for m in all_stored if m["id"] in id_set]
    else:
        now_dt    = datetime.now()
        cutoff_dt = day_cutoff(days)
        matches   = [
            m for m in all_stored
            if m.get("sport") == sport
            and _in_date_range(m.get("dt", ""), now_dt, cutoff_dt)
        ]

    if not matches:
        return jsonify({"ok": False, "reason": "no matches in store — load matches first"})

    t = threading.Thread(target=_do_preload, args=(matches, sport), daemon=True)
    t.start()
    return jsonify({"ok": True, "total": len(matches) * len(BOOKMAKERS)})


@app.route("/api/preload/status")
def api_preload_status():
    with _preload_lock:
        return jsonify(dict(_preload_state))


@app.route("/")
def index():
    return app.send_static_file("index.html")


if __name__ == "__main__":
    print("=" * 55)
    print("  BetCompare — Real Scraping v18")
    print("  http://localhost:5000")
    print("=" * 55)
    app.run(debug=False, port=5000, threaded=True)
