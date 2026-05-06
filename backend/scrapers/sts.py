"""
scrapers/sts.py — STS Zakłady Bukmacherskie

Dane pre-match STS dostarczane są przez WebSocket wss://www.sts.pl/sbk/api/sbk
w formacie dwuliniowym:
  Linia 1: {"s":"<subscription_id>","n":<timestamp>,"f":1}
  Linia 2: JSON z polami B (bundle/fixtures) i/lub P (prices)

Odkrycie meczów:
  1. recommendationws.sts.pl → czyste dane z czasem startu (featured matches)
  2. sbk/api/sbk → bundle B.S.{sport_id}.C.*.T.*.FX.* → nazwy drużyn dla wszystkich
  3. Scalenie po fid: featured matches z czasem z recommendations

Kursy (get_odds):
  1. Przechwytuj ramki sbk/api/sbk na stronie piłki nożnej
  2. Znajdź f_f{fid}_pl (pełne dane fixture)
  3. Parsuj ceny z P.{market_id}.m.1.l.1.o (market 1 = 1x2)
  4. Cross-reference przez fixture.a (mapping fixture→P klucze)
"""
from datetime import datetime

from playwright.async_api import async_playwright

from browser import make_ctx, click_cookies
from config import ARGS, LIST_URLS
from utils import (
    valid_match,
    parse_ts,
    make_id,
    day_cutoff,
    parse_odd,
    sanitize_markets,
    to_float_threshold,
    market_key_for_threshold,
    safe_json_loads,
    canonical_outcome_key,
    soccer_discovery_league_allowed,
    norm,
    sim,
)

# STS sport_id w WebSocket
_SPORT_IDS = {"soccer": "1", "basketball": "2", "tennis": "6"}

# Mapowanie market_id STS → canonical market key
# market 1 = 1x2, outcomes: 1=home, 2=draw, 3=away
# market 10 = DC, outcomes: 10=1X, 11=12, 12=X2
# market 43 = BTTS, outcomes: 26=yes(tak), 27=no(nie)
# market 25 = O/U goli (threshold z outcome name), outcomes: 12=over, 13=under
_MARKET_ID_MAP = {
    "1":  "1x2",
    "10": "dc",
    "43": "btts",
    "25": "ou",   # wymaga analizy progu
}

_OUTCOME_MAP_1X2  = {"1": "home", "2": "draw", "3": "away"}
_OUTCOME_MAP_DC   = {"10": "dc_1x", "11": "dc_12", "9": "dc_x2", "12": "dc_x2"}
_OUTCOME_MAP_BTTS = {"26": "yes", "27": "no"}
_OUTCOME_MAP_OU   = {"12": "over", "13": "under"}


def _sts_team_match(a: str, b: str) -> bool:
    na = norm(a)
    nb = norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if sim(na, nb) >= 0.62:
        return True
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 4 and (f" {short} " in f" {long_} "):
        return True
    tokens = [t for t in long_.split() if t]
    if 2 <= len(short) <= 5 and len(tokens) >= 2:
        initials = "".join(t[0] for t in tokens if t and t[0].isalnum())
        if initials == short:
            return True
    return False


def _parse_sts_prices(p_data: dict, fixture_a: dict) -> dict:
    """
    Parsuje kursy z P (prices) używając mapowania fixture.a → P klucze.
    p_data: dict z kluczami jak '1m61301167' → {m: {market_id: {l: {line_id: {o: {outcome_id: {O: price}}}}}}}
    fixture_a: dict z fixture['a'] np. {'1m61301167': 1, '25m123': 1, ...}
    """
    markets: dict[str, dict] = {}

    # Zbierz wszystkie P klucze pasujące do fixture
    relevant_keys = set(fixture_a.keys()) if fixture_a else set(p_data.keys())

    for pk in relevant_keys:
        pd = p_data.get(pk)
        if not isinstance(pd, dict):
            continue
        m_data = pd.get("m") or {}
        for mid_str, mval in m_data.items():
            if not isinstance(mval, dict):
                continue
            base_mk = _MARKET_ID_MAP.get(mid_str)
            if base_mk is None:
                continue

            # Pobierz outcomes z pierwszej linii (l.1)
            l_data = mval.get("l") or {}
            line_data = l_data.get("1") or next(iter(l_data.values()), {}) if l_data else {}
            if not isinstance(line_data, dict):
                continue
            outcomes_raw = line_data.get("o") or {}
            if not isinstance(outcomes_raw, dict):
                continue

            if base_mk == "ou":
                # Wszystkie standardowe progi O/U goli (0.5–4.5)
                ou_want = {0.5, 1.5, 2.5, 3.5, 4.5}
                for lid, lval in (mval.get("l") or {}).items():
                    if not isinstance(lval, dict):
                        continue
                    threshold = None
                    sp = lval.get("SP") or {}
                    st = sp.get("St") if isinstance(sp, dict) else None
                    try:
                        stf = float(st) if st is not None and st != "" else None
                    except (TypeError, ValueError):
                        stf = None
                    if stf is not None:
                        for t in ou_want:
                            if abs(stf - t) < 1e-6:
                                threshold = t
                                break
                    if threshold is None:
                        ln = str(lval.get("n", "") or "")
                        threshold = to_float_threshold(ln)
                        if threshold not in ou_want:
                            threshold = None
                    if threshold is None:
                        for oid, oval in (lval.get("o") or {}).items():
                            if isinstance(oval, dict):
                                on = str(oval.get("n", "") or "")
                                t2 = to_float_threshold(on)
                                if t2 in ou_want:
                                    threshold = t2
                                    break
                    if threshold not in ou_want:
                        continue
                    mk_ou = market_key_for_threshold("ou", threshold)
                    if mk_ou is None or mk_ou in markets:
                        continue
                    out_map: dict[str, float] = {}
                    for oid_str, oval in (lval.get("o") or {}).items():
                        ok = _OUTCOME_MAP_OU.get(oid_str)
                        if ok is None and isinstance(oval, dict):
                            ok = canonical_outcome_key(str(oval.get("n", "") or ""))
                        if ok not in ("over", "under"):
                            continue
                        price = parse_odd(oval.get("O") if isinstance(oval, dict) else oval)
                        if price is not None:
                            out_map[ok] = price
                    if {"over", "under"} <= set(out_map):
                        markets[mk_ou] = {"over": out_map["over"], "under": out_map["under"]}
                continue  # skip default flow for ou

            elif base_mk == "1x2":
                mk = "1x2"
                outcome_map_local = _OUTCOME_MAP_1X2
            elif base_mk == "dc":
                mk = "dc"
                outcome_map_local = _OUTCOME_MAP_DC
            elif base_mk == "btts":
                mk = "btts"
                outcome_map_local = _OUTCOME_MAP_BTTS
            else:
                continue

            if mk in markets:
                continue

            # Dla DC zbierz outcomes ze wszystkich linii (niektórzy dostawcy nie dają X2 w l.1).
            source_outcomes = []
            if mk == "dc":
                for _lid, _lval in (mval.get("l") or {}).items():
                    if isinstance(_lval, dict):
                        _outs = _lval.get("o") or {}
                        if isinstance(_outs, dict):
                            source_outcomes.append(_outs)
            else:
                source_outcomes.append(outcomes_raw)

            out_map: dict[str, float] = {}
            for outs in source_outcomes:
                for oid_str, oval in outs.items():
                    ok = outcome_map_local.get(oid_str)
                    if ok is None and isinstance(oval, dict):
                        ok = canonical_outcome_key(str(oval.get("n", "") or ""))
                    if ok is None:
                        continue
                    if isinstance(oval, dict):
                        price = parse_odd(oval.get("O"))
                    else:
                        price = parse_odd(oval)
                    if price is not None:
                        out_map[ok] = price

            if out_map:
                markets[mk] = out_map

    return sanitize_markets(markets)


def _parse_sts_bundle(body: dict, sport_id: str) -> list[dict]:
    """
    Wyciąga fixtures z bundle: B.S.{sport_id}.C.*.T.*.FX.*
    Zwraca listę dicts z fid, home, away, tour_name, (opcjonalnie) scheduled_ts, a_mapping
    """
    fixtures = []
    b = body.get("B") or {}
    s = b.get("S") or {}
    sport_data = s.get(sport_id)
    if not isinstance(sport_data, dict):
        return fixtures

    c = sport_data.get("C") or {}
    for cat_id, cat_data in c.items():
        if not isinstance(cat_data, dict):
            continue
        t_data = cat_data.get("T") or {}
        for tour_id, tour_val in t_data.items():
            if not isinstance(tour_val, dict):
                continue
            tour_name = str(tour_val.get("n", "") or "").strip()
            fx = tour_val.get("FX") or {}
            for fid, fix in fx.items():
                if fix is None:
                    continue
                if not isinstance(fix, dict):
                    continue
                # Tylko mecze (ft="m") — live/pre-match rozróżniamy po czasie startu
                if fix.get("ft") != "m":
                    continue
                h = fix.get("H") or {}
                a = fix.get("A") or {}
                home = str(h.get("n", "") or "").strip()
                away = str(a.get("n", "") or "").strip()
                if not home or not away:
                    continue

                # Czas startu: pole "t" (ISO UTC) lub inne
                dt = None
                for tf in ("t", "sp", "sd", "st", "ss", "gsp", "scheduledStart", "startTime", "start"):
                    v = fix.get(tf)
                    if v:
                        dt = parse_ts(v)
                        if dt:
                            break

                fixtures.append({
                    "fid": fid,
                    "home": home,
                    "away": away,
                    "tour_name": tour_name,
                    "dt": dt,
                    "a_mapping": fix.get("a") or {},
                })

    return fixtures


def _parse_ws_frames(ws_frames: list[dict], sport_id: str) -> tuple[dict, dict, dict]:
    """
    Parsuje przechwycone ramki WS.
    Zwraca:
      recom_by_fid: {fid: {home, away, dt, league}}  — z recommendations
      fixtures_by_fid: {fid: {home, away, tour_name, dt, a_mapping}}  — z sbk bundle
      p_data: {P_key: {...}}  — wszystkie ceny z sbk
    """
    recom_by_fid: dict = {}
    fixtures_by_fid: dict = {}
    p_data: dict = {}

    for frame in ws_frames:
        url = frame.get("url", "")
        payload = str(frame.get("payload", ""))

        # Recommendations WS
        if "recommendationws" in url:
            data = safe_json_loads(payload)
            if not isinstance(data, dict):
                continue
            if data.get("data_type") != "recommendations":
                continue
            items = (data.get("payload") or {}).get("items") or []
            for item in items:
                if str(item.get("sport_id", "")) != sport_id:
                    continue
                fid = str(item.get("fid", "") or "").strip()
                if not fid or fid in recom_by_fid:
                    continue
                home = str(item.get("home_name", "") or "").strip()
                away = str(item.get("away_name", "") or "").strip()
                dt = parse_ts(item.get("scheduled_start"))
                tour = str(item.get("tournament_name", "") or "").strip()
                cat = str(item.get("category_name", "") or "").strip()
                league = f"{cat} - {tour}" if cat and tour else (tour or cat)
                if home and away:
                    recom_by_fid[fid] = {"home": home, "away": away, "dt": dt, "league": league}
            continue

        # sbk/api/sbk WS — format dwuliniowy
        if "sbk/api/sbk" not in url:
            continue
        if "\n" not in payload:
            continue

        nl_pos = payload.index("\n")
        header_str = payload[:nl_pos]
        body_str = payload[nl_pos + 1:]

        body = safe_json_loads(body_str)
        if not isinstance(body, dict):
            continue

        # Zbierz P (prices)
        p_section = body.get("P")
        if isinstance(p_section, dict):
            p_data.update(p_section)

        # Zbierz B (bundle fixtures)
        if "B" not in body:
            continue
        for fix_info in _parse_sts_bundle(body, sport_id):
            fid = fix_info["fid"]
            if fid not in fixtures_by_fid:
                fixtures_by_fid[fid] = fix_info
            else:
                # Scal a_mapping z kolejnych ramek WS (pierwsza często tylko 1x2)
                existing = fixtures_by_fid[fid]
                new_am = fix_info.get("a_mapping") or {}
                if new_am:
                    merged = dict(existing.get("a_mapping") or {})
                    merged.update(new_am)
                    existing["a_mapping"] = merged
                if fix_info.get("dt") and not existing.get("dt"):
                    existing["dt"] = fix_info["dt"]

    return recom_by_fid, fixtures_by_fid, p_data


async def _capture_ws(url: str, wait_ms: int = 10000) -> list[dict]:
    """Przechwytuje ramki WebSocket podczas wizyty na stronie."""
    ws_frames = []

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()

        def on_ws(ws):
            ws_url = ws.url

            def on_frame(payload):
                if isinstance(payload, (bytes, bytearray)):
                    payload = payload.decode("utf-8", "ignore")
                ws_frames.append({"url": ws_url, "payload": str(payload)})

            ws.on("framereceived",
                  lambda f: on_frame(f["payload"] if isinstance(f, dict) else f))

        page.on("websocket", on_ws)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await click_cookies(page)
            await page.wait_for_timeout(wait_ms)
        except Exception as e:
            print(f"[sts/ws] navigation error: {e}")
        finally:
            await page.close()
            await ctx.close()
            await browser.close()

    return ws_frames


async def discover(sport: str, days: int) -> list:
    now = datetime.now()
    cutoff = day_cutoff(days)
    url = LIST_URLS["sts"][sport]
    sport_id = _SPORT_IDS.get(sport, "1")

    print(f"[discover/sts] loading {url}")
    ws_frames = await _capture_ws(url, wait_ms=10000)
    print(f"[discover/sts] captured {len(ws_frames)} WS frames")

    recom_by_fid, fixtures_by_fid, _ = _parse_ws_frames(ws_frames, sport_id)
    print(f"[discover/sts] {len(recom_by_fid)} recommended, {len(fixtures_by_fid)} from bundle")

    # Scal fixtures z recommendations i bundle
    all_fids = set(recom_by_fid) | set(fixtures_by_fid)
    events = []

    for fid in all_fids:
        rec = recom_by_fid.get(fid)
        fix = fixtures_by_fid.get(fid)

        # Nazwy drużyn — preferuj bundle (pełniejsze), fallback na recommendations
        if fix:
            home, away = fix["home"], fix["away"]
        elif rec:
            home, away = rec["home"], rec["away"]
        else:
            continue

        # Czas startu — preferuj recommendations (ISO string ze strefy czasowej)
        dt = None
        if rec:
            dt = rec.get("dt")
        if dt is None and fix:
            dt = fix.get("dt")

        if dt is None:
            continue  # brak czasu → pomiń
        if dt < now or dt > cutoff:
            continue
        if not valid_match(home, away):
            continue

        league = ""
        if rec:
            league = rec.get("league", "")
        elif fix:
            league = fix.get("tour_name", "")

        if sport == "soccer" and not soccer_discovery_league_allowed(league):
            continue

        mid = make_id(home, away, sport, dt)
        events.append({
            "id":     mid,
            "home":   home,
            "away":   away,
            "league": league,
            "dt":     dt.isoformat(),
            "sport":  sport,
            "hints": {"sts": {"fid": fid}},
        })

    # Deduplikacja
    dedup: dict[str, dict] = {}
    for e in events:
        mid = e["id"]
        if mid not in dedup:
            dedup[mid] = e
        else:
            if not dedup[mid]["league"] and e["league"]:
                dedup[mid]["league"] = e["league"]

    result = sorted(dedup.values(), key=lambda x: x["dt"])
    print(f"[discover/sts] {len(result)} unique matches (cutoff: days={days})")
    return result


async def get_odds(match_obj: dict, sport: str) -> dict:
    hint = (match_obj.get("hints") or {}).get("sts") or {}
    fid = str(hint.get("fid", "") or "").strip()
    if not fid:
        # Fallback: gdy hint STS zniknął po merge meczu, spróbuj odszukać fid przez discover.
        try:
            fresh = await discover(sport, days=1)
            best = None
            best_score = 0.0
            target_dt = parse_ts(match_obj.get("dt"))
            for m in fresh:
                h = m.get("home", "")
                a = m.get("away", "")
                d = sim(match_obj.get("home", ""), h) * 0.5 + sim(match_obj.get("away", ""), a) * 0.5
                s = sim(match_obj.get("home", ""), a) * 0.5 + sim(match_obj.get("away", ""), h) * 0.5
                pair_score = max(d, s)
                if not (
                    (_sts_team_match(match_obj.get("home", ""), h) and _sts_team_match(match_obj.get("away", ""), a))
                    or (_sts_team_match(match_obj.get("home", ""), a) and _sts_team_match(match_obj.get("away", ""), h))
                    or pair_score >= 0.60
                ):
                    continue
                score = pair_score
                mdt = parse_ts(m.get("dt"))
                if target_dt and mdt:
                    minutes = abs((target_dt - mdt).total_seconds()) / 60.0
                    if minutes <= 180:
                        score += 0.20
                    elif minutes <= 360:
                        score += 0.10
                if score > best_score:
                    best = m
                    best_score = score
            if best:
                fid = str(((best.get("hints") or {}).get("sts") or {}).get("fid", "") or "").strip()
                if fid:
                    print(f"[odds/sts] fallback matched fid={fid} score={best_score:.2f}")
        except Exception as e:
            print(f"[odds/sts] fallback discover error: {e}")
    if not fid:
        return {}

    url = LIST_URLS["sts"][sport]
    sport_id = _SPORT_IDS.get(sport, "1")
    home = match_obj.get("home", "")
    away = match_obj.get("away", "")

    print(f"[odds/sts] fetching odds for fid={fid} ({home} vs {away})")
    ws_frames = await _capture_ws(url, wait_ms=14000)

    _, fixtures_by_fid, p_data = _parse_ws_frames(ws_frames, sport_id)

    fix = fixtures_by_fid.get(fid)
    if not fix and fixtures_by_fid:
        # Gdy fid jest nieaktualny, dobierz najbliższy fixture po nazwach drużyn.
        best_fix = None
        best_score = 0.0
        for cand in fixtures_by_fid.values():
            if not isinstance(cand, dict):
                continue
            h = cand.get("home", "")
            a = cand.get("away", "")
            d = sim(match_obj.get("home", ""), h) * 0.5 + sim(match_obj.get("away", ""), a) * 0.5
            s = sim(match_obj.get("home", ""), a) * 0.5 + sim(match_obj.get("away", ""), h) * 0.5
            pair_score = max(d, s)
            if pair_score > best_score and (
                (_sts_team_match(match_obj.get("home", ""), h) and _sts_team_match(match_obj.get("away", ""), a))
                or (_sts_team_match(match_obj.get("home", ""), a) and _sts_team_match(match_obj.get("away", ""), h))
                or pair_score >= 0.60
            ):
                best_score = pair_score
                best_fix = cand
        if best_fix:
            fix = best_fix
            print(f"[odds/sts] fallback fixture by teams score={best_score:.2f}")
    if not fix:
        print(f"[odds/sts] fixture {fid} not found in WS frames")
        return {}

    a_mapping = fix.get("a_mapping") or {}
    markets = _parse_sts_prices(p_data, a_mapping)

    print(f"[odds/sts] {len(markets)} markets for {home} vs {away}")
    return markets
