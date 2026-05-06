"""
Sesja Betclic przez curl_cffi (TLS jak Chrome) → storage_state dla Playwright.
Omija część blokad 403 na „gołym” Chromium.
"""

from __future__ import annotations


def betclic_storage_state_from_curl() -> dict | None:
    try:
        from curl_cffi.requests import Session
    except ImportError:
        return None

    s = Session(impersonate="chrome131")
    s.headers.update(
        {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
        }
    )
    try:
        r = s.get("https://www.betclic.pl/", timeout=45, allow_redirects=True)
    except Exception as e:
        print(f"[betclic/curl] session GET failed: {e}")
        return None
    if r.status_code == 403:
        print("[betclic/curl] homepage 403 after TLS impersonation")
        return None
    if r.status_code >= 400:
        print(f"[betclic/curl] homepage HTTP {r.status_code}")
        return None

    cookies: list[dict] = []
    # curl_cffi: session.cookies zwykle dict-like name -> value
    items = getattr(s.cookies, "items", None)
    if callable(items):
        for name, value in s.cookies.items():
            cookies.append(
                {
                    "name": str(name),
                    "value": str(value),
                    "domain": ".betclic.pl",
                    "path": "/",
                    "expires": -1,
                    "httpOnly": False,
                    "secure": True,
                    "sameSite": "Lax",
                }
            )

    if not cookies:
        print("[betclic/curl] brak ciasteczek po GET")
        return None
    print(f"[betclic/curl] pobrano {len(cookies)} ciasteczek (curl_cffi)")
    return {"cookies": cookies}
