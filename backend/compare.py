"""
compare.py — budowanie porównania kursów między bukmacherami
"""

from config import BOOKMAKERS, MARKET_META, MARKET_ORDER
from markets_soccer import soccer_market_title, htft_outcome_label
from utils import parse_odd, sanitize_markets


def build_comparison(all_odds: dict) -> dict:
    """
    Scala kursy ze wszystkich bukmacherów w jeden słownik porównawczy.

    all_odds: {bk_name: {market_key: {outcome_key: price}}}
    Zwraca:   {market_key: {name, outcomes: {ok: {label, prices, best_bk, ...}}}}
    """
    unified: dict = {}

    for bk, markets in all_odds.items():
        if not isinstance(markets, dict):
            continue
        for mk, outs in sanitize_markets(markets).items():
            for ok, price in outs.items():
                unified.setdefault(mk, {}).setdefault(ok, {})[bk] = price

    result = {}
    for mk, outcomes in unified.items():
        meta = MARKET_META.get(mk, {})
        base_name = meta.get("name") or soccer_market_title(mk)
        out_labels = dict(meta.get("outcomes", {}))
        rendered_market = {}

        for ok, bk_prices in outcomes.items():
            valid = {
                bk: parse_odd(price)
                for bk, price in bk_prices.items()
                if parse_odd(price) is not None
            }
            if not valid:
                continue

            values = list(valid.values())
            best_bk  = max(valid, key=valid.get)
            worst_bk = min(valid, key=valid.get)
            spread = (
                round((max(values) - min(values)) / min(values) * 100, 2)
                if len(values) > 1 else 0.0
            )

            olabel = out_labels.get(ok)
            if olabel is None and mk == "ht_ft":
                olabel = htft_outcome_label(ok)
            if olabel is None and mk == "goal_range" and str(ok).startswith("gr_"):
                olabel = str(ok)[3:].replace("_", "–")
            if olabel is None:
                olabel = ok
            rendered_market[ok] = {
                "label":       olabel,
                "prices":      valid,
                "best_bk":     best_bk,
                "best_price":  valid[best_bk],
                "worst_bk":    worst_bk,
                "worst_price": valid[worst_bk],
                "spread_pct":  spread,
            }

        if rendered_market:
            result[mk] = {"name": base_name, "outcomes": rendered_market}

    # Posortuj zgodnie z MARKET_ORDER
    ordered = {key: result[key] for key in MARKET_ORDER if key in result}
    for key, val in result.items():
        if key not in ordered:
            ordered[key] = val
    return ordered
