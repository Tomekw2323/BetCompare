"""
debug_websocket.py — przechwytuje WebSocket frames z STS i LVBet
python debug_websocket.py sts
python debug_websocket.py lvbet
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from config import ARGS
from browser import make_ctx, click_cookies
from utils import safe_json_loads
from playwright.async_api import async_playwright

URLS = {
    "sts":    "https://www.sts.pl/zaklady-bukmacherskie/pilka-nozna/",
    "lvbet":  "https://lvbet.pl/pl/pre-matches",
    "superbet": "https://superbet.pl/zaklady-bukmacherskie/pilka-nozna/dzisiaj",
}

WAIT_MS = {"sts": 12000, "lvbet": 12000, "superbet": 10000}


async def main(bk: str):
    url = URLS[bk]
    wait_ms = WAIT_MS.get(bk, 10000)

    ws_connections = []
    ws_messages = []

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()

        def on_ws(ws):
            ws_connections.append(ws.url)
            print(f"[WS] OPEN: {ws.url[:100]}")

            def on_msg(payload):
                ws_messages.append({"url": ws.url, "payload": payload})
                # Pokaż tylko pierwsze 200 znaków
                preview = str(payload)[:200]
                print(f"[WS] MSG ({len(str(payload))}B): {preview}")

            def on_close():
                print(f"[WS] CLOSE: {ws.url[:80]}")

            ws.on("framereceived", lambda f: on_msg(f["payload"] if isinstance(f, dict) else f))
            ws.on("close", on_close)

        page.on("websocket", on_ws)

        print(f"[debug/{bk}] navigating to {url}")
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await click_cookies(page)
            print(f"[debug/{bk}] waiting {wait_ms}ms for WS messages...")
            await page.wait_for_timeout(wait_ms)
        except Exception as e:
            print(f"[debug/{bk}] error: {e}")

        await page.close()
        await ctx.close()
        await browser.close()

    print(f"\n=== WebSocket connections: {len(ws_connections)} ===")
    for u in ws_connections:
        print(f"  {u}")

    print(f"\n=== WebSocket messages: {len(ws_messages)} ===")

    # Zapisz do pliku
    out_path = os.path.join(os.path.dirname(__file__), f"debug_ws_{bk}.json")
    saved = []
    for m in ws_messages:
        payload = m["payload"]
        parsed = None
        if isinstance(payload, str):
            parsed = safe_json_loads(payload)
        elif isinstance(payload, (bytes, bytearray)):
            parsed = safe_json_loads(payload.decode("utf-8", "ignore"))
        saved.append({
            "url": m["url"],
            "raw_preview": str(payload)[:300],
            "parsed": parsed,
        })

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(saved, f, ensure_ascii=False, indent=2, default=str)
    print(f"  → saved to {out_path}")

    # Podsumowanie co jest w WS
    print("\n=== Message analysis ===")
    for i, s in enumerate(saved[:20]):
        parsed = s.get("parsed")
        if isinstance(parsed, dict):
            shape = f"dict keys={list(parsed.keys())[:8]}"
        elif isinstance(parsed, list):
            shape = f"list[{len(parsed)}]"
            if parsed and isinstance(parsed[0], dict):
                shape += f" keys={list(parsed[0].keys())[:6]}"
        else:
            shape = f"raw: {s['raw_preview'][:100]}"
        print(f"  #{i+1:02d}  {shape}")


if __name__ == "__main__":
    bk = sys.argv[1] if len(sys.argv) > 1 else "sts"
    asyncio.run(main(bk))
