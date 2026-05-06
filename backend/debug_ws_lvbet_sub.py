"""
debug_ws_lvbet_sub.py — przechwytuje WYSŁANE i odebrane ramki WS z LVBet
python debug_ws_lvbet_sub.py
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

URL = "https://lvbet.pl/pl/pre-matches"
WAIT_MS = 15000


async def main():
    sent_frames = []
    recv_frames = []

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()

        def on_ws(ws):
            ws_url = ws.url
            print(f"[WS] OPEN: {ws_url[:100]}")

            def on_recv(payload):
                if isinstance(payload, (bytes, bytearray)):
                    payload = payload.decode("utf-8", "ignore")
                p = str(payload)
                recv_frames.append({"url": ws_url, "payload": p})
                print(f"  [RECV] ({len(p)}B): {p[:150]}")

            def on_sent(payload):
                if isinstance(payload, (bytes, bytearray)):
                    payload = payload.decode("utf-8", "ignore")
                p = str(payload)
                sent_frames.append({"url": ws_url, "payload": p})
                print(f"  [SENT] ({len(p)}B): {p[:150]}")

            def on_close():
                print(f"[WS] CLOSE: {ws_url[:80]}")

            ws.on("framereceived", lambda f: on_recv(f["payload"] if isinstance(f, dict) else f))
            ws.on("framesent",     lambda f: on_sent(f["payload"] if isinstance(f, dict) else f))
            ws.on("close", on_close)

        page.on("websocket", on_ws)

        print(f"[debug] navigating to {URL}")
        try:
            await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
            await click_cookies(page)
            print(f"[debug] waiting {WAIT_MS}ms...")
            await page.wait_for_timeout(WAIT_MS)
        except Exception as e:
            print(f"[debug] error: {e}")

        await page.close()
        await ctx.close()
        await browser.close()

    print(f"\n=== SENT frames: {len(sent_frames)} ===")
    for i, f in enumerate(sent_frames):
        parsed = safe_json_loads(f["payload"])
        print(f"  #{i+1:02d} url={f['url'][:60]}")
        if parsed:
            print(f"       parsed: {json.dumps(parsed)[:200]}")
        else:
            print(f"       raw: {f['payload'][:200]}")

    print(f"\n=== RECV frames: {len(recv_frames)} ===")
    for i, f in enumerate(recv_frames[:30]):
        parsed = safe_json_loads(f["payload"])
        print(f"  #{i+1:02d} url={f['url'][:60]}")
        if parsed:
            shape = list(parsed.keys())[:6] if isinstance(parsed, dict) else f"list[{len(parsed)}]"
            print(f"       parsed: {shape}")
        else:
            print(f"       raw: {f['payload'][:150]}")

    # Zapisz do pliku
    out = os.path.join(os.path.dirname(__file__), "debug_ws_lvbet_sub.json")
    with open(out, "w", encoding="utf-8") as fp:
        json.dump({"sent": sent_frames, "recv": recv_frames}, fp, ensure_ascii=False, indent=2)
    print(f"\n  → saved to {out}")


if __name__ == "__main__":
    asyncio.run(main())
