"""
debug_api_probe.py — testuje API STS i LVBet bezpośrednio z Pythona (bez CORS).
python debug_api_probe.py
"""
import requests
import json

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json, */*",
    "Accept-Language": "pl-PL,pl;q=0.9",
    "Referer": "https://www.sts.pl/",
    "Origin": "https://www.sts.pl",
}

STS_ENDPOINTS = [
    "https://api.sts.pl/offer?sport=soccer&lang=pl",
    "https://api.sts.pl/prematch?sport=soccer&lang=pl",
    "https://api.sts.pl/events?sport=soccer&lang=pl",
    "https://api.sts.pl/v1/offer?sport=soccer&lang=pl",
    "https://api.sts.pl/v1/events?sport=soccer&lang=pl",
    "https://offerer.sts.pl/v1/offer/?lang=pl&sportCode=soccer",
    "https://offerer.sts.pl/v1/offer/tournament/?lang=pl&sportCode=soccer",
    "https://offerer.sts.pl/v1/prematch/?lang=pl&sportCode=soccer",
    "https://sbk.sts.pl/sbk/offer",
    "https://sbk.sts.pl/sbk/offer?sport=soccer",
    "https://sbk.sts.pl/sbk/prematch/soccer",
    "https://sbk.sts.pl/sbk/events?sport=soccer",
    "https://sbk.sts.pl/sbk/prematch",
    "https://sbk.sts.pl/sbk/schedule?sport=soccer",
]

LVBET_ENDPOINTS = [
    "https://api.lvbet.pl/v1/events?sport=soccer",
    "https://api.lvbet.pl/v1/prematch?sport=soccer",
    "https://feed.lvbet.pl/v1/events?sport=soccer",
    "https://feed.lvbet.pl/events?sport=soccer",
    "https://sportsbook.lvbet.pl/api/events?sport=soccer",
    "https://prematch.lvbet.pl/events?sport=soccer",
    "https://offer.lvbet.pl/events?sport=soccer",
]


def probe(endpoints, label, referer=None):
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
        headers["Origin"] = referer.rstrip("/")

    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")
    for url in endpoints:
        try:
            r = requests.get(url, headers=headers, timeout=8, allow_redirects=True)
            ct = r.headers.get("content-type", "")
            size = len(r.content)
            try:
                data = r.json()
                if isinstance(data, list):
                    shape = f"list[{len(data)}]"
                    if data and isinstance(data[0], dict):
                        shape += f" keys={list(data[0].keys())[:8]}"
                elif isinstance(data, dict):
                    shape = f"dict keys={list(data.keys())[:8]}"
                else:
                    shape = type(data).__name__
            except Exception:
                shape = f"non-JSON ({ct[:30]})"
            print(f"  {r.status_code:3}  {size:8}B  {shape[:60]}")
            print(f"         {url}")
        except requests.exceptions.ConnectionError:
            print(f"  ERR           (connection refused/no such host)")
            print(f"         {url}")
        except Exception as e:
            print(f"  ERR           ({type(e).__name__}: {str(e)[:50]})")
            print(f"         {url}")


probe(STS_ENDPOINTS, "STS", referer="https://www.sts.pl/")
probe(LVBET_ENDPOINTS, "LVBet", referer="https://lvbet.pl/")
