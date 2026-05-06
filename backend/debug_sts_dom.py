"""
debug_sts_dom.py — szuka danych pre-match STS w HTML strony (Next.js, SSR, window vars)
python debug_sts_dom.py
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from config import ARGS
from browser import make_ctx
from utils import safe_json_loads
from playwright.async_api import async_playwright


URL = "https://www.sts.pl/zaklady-bukmacherskie/pilka-nozna/"


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()

        # Zbierz ALL JSON responses
        all_responses = []
        async def on_resp(r):
            try:
                if r.status != 200:
                    return
                ct = (r.headers.get("content-type", "") or "").lower()
                if "json" not in ct:
                    return
                body = await r.body()
                if not body or len(body) < 100:
                    return
                payload = safe_json_loads(body.decode("utf-8", "ignore"))
                if payload is not None:
                    all_responses.append({"url": r.url, "data": payload, "size": len(body)})
            except Exception:
                pass

        page.on("response", on_resp)
        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(10000)

        # 1. __NEXT_DATA__
        next_data = await page.evaluate("""
            () => {
                const el = document.getElementById('__NEXT_DATA__');
                return el ? el.textContent : null;
            }
        """)

        # 2. window.__INITIAL_STATE__ lub podobne
        window_vars = await page.evaluate("""
            () => {
                const vars = {};
                for (const k of ['__INITIAL_STATE__', '__APP_STATE__', '__REDUX_STATE__',
                                  '__DATA__', '__STS_DATA__', 'initialData', 'appData']) {
                    if (window[k]) vars[k] = JSON.stringify(window[k]).slice(0, 500);
                }
                return vars;
            }
        """)

        # 3. Wszystkie <script type="application/json"> tagi
        json_scripts = await page.evaluate("""
            () => {
                const scripts = document.querySelectorAll('script[type="application/json"]');
                return Array.from(scripts).map(s => s.textContent.slice(0, 300));
            }
        """)

        # 4. Próba direct fetch do znanych endpointów
        api_candidates = [
            "https://offerer.sts.pl/v1/upcoming/?lang=pl&sportCode=soccer",
            "https://offerer.sts.pl/v1/prematch/?lang=pl&sportCode=soccer",
            "https://offerer.sts.pl/v1/schedule/?lang=pl&sportCode=soccer",
            "https://api.sts.pl/offer?sport=soccer&lang=pl",
            "https://api.sts.pl/prematch?sport=soccer&lang=pl",
            "https://api.sts.pl/events?sport=soccer&lang=pl",
            "https://sbk.sts.pl/sbk/prematch/soccer",
            "https://sbk.sts.pl/sbk/offer",
        ]
        api_results = {}
        for api_url in api_candidates:
            result = await page.evaluate(f"""
                async () => {{
                    try {{
                        const r = await fetch('{api_url}', {{
                            method: 'GET',
                            headers: {{'Accept': 'application/json'}},
                            credentials: 'include',
                        }});
                        const body = await r.text();
                        return {{ status: r.status, size: body.length, preview: body.slice(0,200) }};
                    }} catch(e) {{
                        return {{ error: e.toString() }};
                    }}
                }}
            """)
            api_results[api_url] = result
            print(f"  {result.get('status','ERR'):3} {result.get('size',0):8}B  {api_url}")

        await page.close()
        await ctx.close()
        await browser.close()

    # Wyniki
    print(f"\n=== XHR responses captured: {len(all_responses)} ===")
    for r in all_responses:
        print(f"  {r['size']:8}B  {r['url'][:90]}")

    print(f"\n=== __NEXT_DATA__ ===")
    if next_data:
        nd = safe_json_loads(next_data)
        if nd:
            print(f"  keys: {list(nd.keys())[:10]}")
            props = nd.get("props", {})
            page_props = props.get("pageProps", {})
            print(f"  props.pageProps keys: {list(page_props.keys())[:15]}")
            # Szukaj eventów
            for k, v in page_props.items():
                if isinstance(v, list) and len(v) > 0:
                    print(f"    pageProps.{k}: list[{len(v)}] first_keys={list(v[0].keys())[:8] if isinstance(v[0], dict) else '?'}")
                elif isinstance(v, dict):
                    print(f"    pageProps.{k}: dict keys={list(v.keys())[:8]}")
        else:
            print(f"  (not valid JSON, raw[:200]: {next_data[:200]})")
    else:
        print("  NOT FOUND")

    print(f"\n=== window vars ===")
    for k, v in window_vars.items():
        print(f"  {k}: {v[:200]}")
    if not window_vars:
        print("  none")

    print(f"\n=== <script type=application/json> tags ===")
    for i, s in enumerate(json_scripts[:5]):
        print(f"  #{i+1}: {s[:200]}")
    if not json_scripts:
        print("  none")

    # Zapisz full next_data do pliku
    if next_data:
        out = os.path.join(os.path.dirname(__file__), "debug_sts_nextdata.json")
        with open(out, "w", encoding="utf-8") as f:
            f.write(next_data)
        print(f"\n  → saved __NEXT_DATA__ to {out}")


if __name__ == "__main__":
    asyncio.run(main())
