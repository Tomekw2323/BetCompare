"""
debug_scraper.py — uruchom z katalogu backend:
  python debug_scraper.py sts
  python debug_scraper.py superbet
  python debug_scraper.py lvbet

Zapisuje do debug_<bk>.json surowe przechwycone payloady.
"""
import asyncio
import json
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from config import ARGS, LIST_URLS
from browser import make_ctx, intercept_json, click_cookies
from playwright.async_api import async_playwright


WAIT_MS = {
    "sts": 9000,
    "superbet": 7000,
    "lvbet": 8000,
}


async def dump(bk: str):
    sport = "soccer"
    url = LIST_URLS[bk][sport]
    wait_ms = WAIT_MS.get(bk, 7000)
    print(f"[debug/{bk}] opening: {url}")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()
        try:
            collected = await intercept_json(page, url, wait_ms=wait_ms)
        finally:
            await page.close()
            await ctx.close()
            await browser.close()

    print(f"[debug/{bk}] captured {len(collected)} JSON payloads")

    out_path = os.path.join(os.path.dirname(__file__), f"debug_{bk}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(collected, f, ensure_ascii=False, indent=2, default=str)

    print(f"[debug/{bk}] saved to {out_path}")

    # Wydrukuj podgląd pierwszych 3 payloadów
    for i, item in enumerate(collected[:3]):
        url_str = item.get("url", "")
        data = item.get("data")
        print(f"\n--- Payload #{i+1}: {url_str[:80]} ---")
        if isinstance(data, dict):
            print("  keys:", list(data.keys())[:15])
        elif isinstance(data, list):
            print(f"  list of {len(data)}, first item keys:", list(data[0].keys())[:15] if data and isinstance(data[0], dict) else "?")
        else:
            print("  type:", type(data).__name__)


if __name__ == "__main__":
    bk = sys.argv[1] if len(sys.argv) > 1 else "sts"
    if bk not in ("sts", "superbet", "lvbet"):
        print("Usage: python debug_scraper.py [sts|superbet|lvbet]")
        sys.exit(1)
    asyncio.run(dump(bk))
