"""
store.py — pamięć podręczna i przechowywanie meczów w RAM
"""

import threading
import time

from config import MATCH_TTL, ODDS_TTL, EMPTY_TTL  # noqa: F401 (re-eksport dla wygody)

_cache_lock   = threading.Lock()
_cache: dict  = {}

_matches_lock = threading.Lock()
_matches: dict = {}


# ── Cache ogólny ──────────────────────────────────────────────────────────────

def cache_get(key: str, ttl: int):
    with _cache_lock:
        if key in _cache:
            ts, val = _cache[key]
            if time.time() - ts < ttl:
                return val
    return None


def cache_set(key: str, val) -> None:
    with _cache_lock:
        _cache[key] = (time.time(), val)


def cache_get_ts(key: str) -> float | None:
    with _cache_lock:
        if key in _cache:
            ts, _ = _cache[key]
            return ts
    return None


def cache_delete(key: str) -> None:
    with _cache_lock:
        _cache.pop(key, None)


def cache_clear_prefix(prefix: str) -> None:
    with _cache_lock:
        for k in [k for k in _cache if k.startswith(prefix)]:
            del _cache[k]


# ── Store meczów ──────────────────────────────────────────────────────────────

def store_get(mid: str):
    with _matches_lock:
        return _matches.get(mid)


def store_upsert(match_obj: dict) -> None:
    mid = match_obj["id"]
    with _matches_lock:
        if mid in _matches:
            existing = _matches[mid]
            existing.setdefault("hints", {})
            for bk, hint in match_obj.get("hints", {}).items():
                prev = existing["hints"].get(bk)
                if isinstance(prev, dict) and isinstance(hint, dict):
                    merged = dict(prev)
                    merged.update(hint)
                    existing["hints"][bk] = merged
                else:
                    existing["hints"][bk] = hint
            if not existing.get("league") and match_obj.get("league"):
                existing["league"] = match_obj["league"]
            if not existing.get("dt") and match_obj.get("dt"):
                existing["dt"] = match_obj["dt"]
        else:
            _matches[mid] = match_obj


def store_all() -> list:
    with _matches_lock:
        return list(_matches.values())


def store_clear() -> None:
    with _matches_lock:
        _matches.clear()


def store_count() -> int:
    with _matches_lock:
        return len(_matches)
