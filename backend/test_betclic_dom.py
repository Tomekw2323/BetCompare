"""
test_betclic_dom.py — diagnostyka aktualnej struktury DOM Betclic
Uruchom: python test_betclic_dom.py
Wklej wynik do chatu.
"""
import asyncio
import re
from playwright.async_api import async_playwright

# URL meczu który widziałeś w logach
MATCH_URL = "https://www.betclic.pl/pilka-nozna-sfootball/ms-eliminacje-europa-c2010/polska-albania-m955383883948032"

# Fallback — strona główna piłki
LIST_URL = "https://www.betclic.pl/pilka-nozna-s1"

ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--lang=pl-PL",
    "--window-size=1366,900",
]

async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=ARGS)
        ctx = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36",
            locale="pl-PL",
            viewport={"width": 1366, "height": 900},
        )
        await ctx.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            window.chrome = {runtime: {}};
        """)

        page = await ctx.new_page()

        # Przechwytuj XHR/fetch żeby zobaczyć co Betclic odpytuje
        api_calls = []
        async def on_response(r):
            url = r.url
            if any(x in url for x in ["api", "graphql", "json", "market", "event", "sport"]):
                if "betclic" in url or "sbtech" in url or "softswiss" in url:
                    ct = r.headers.get("content-type", "")
                    if "json" in ct:
                        try:
                            body = await r.body()
                            api_calls.append({"url": url, "size": len(body), "preview": body[:200].decode("utf-8", "ignore")})
                        except:
                            api_calls.append({"url": url, "size": 0, "preview": ""})

        page.on("response", on_response)

        print(f"\n{'='*60}")
        print(f"Wchodzę na stronę meczu: {MATCH_URL}")
        print('='*60)

        try:
            await page.goto(MATCH_URL, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(5000)
        except Exception as e:
            print(f"Błąd goto: {e}")

        content = await page.content()
        print(f"Długość HTML: {len(content)}")
        print(f"Tytuł: {await page.title()}")

        # Szukaj klas CSS które mogą zawierać kursy
        print("\n--- Klasy CSS zawierające 'market' lub 'odd' lub 'bet' ---")
        classes = re.findall(r'class="([^"]*(?:market|odd|bet|sport|event|group|accordion)[^"]*)"', content, re.IGNORECASE)
        unique_classes = list(set(classes))[:30]
        for c in unique_classes:
            print(f"  {c}")

        # Szukaj data-* atrybutów z kursami
        print("\n--- Atrybuty data-* ---")
        data_attrs = re.findall(r'data-[\w-]+=["\']([\d.]+)["\']', content)
        odds_like = [x for x in data_attrs if 1.01 < float(x) < 50 if re.match(r'^\d+\.\d+$', x)]
        print(f"  Wartości podobne do kursów: {odds_like[:20]}")

        # Sprawdź czy są kursy jako liczby w HTML
        print("\n--- Szukam kursów (liczby 1.xx - 20.xx) w HTML ---")
        odds_in_html = re.findall(r'\b([1-9]\d?\.\d{2})\b', content)
        likely_odds = [x for x in odds_in_html if 1.01 <= float(x) <= 30]
        print(f"  Znalezione: {list(set(likely_odds))[:30]}")

        # Sprawdź strukturę DOM przez evaluate
        print("\n--- Struktura DOM (querySelector) ---")
        selectors_to_check = [
            "betclic-event-main-v2",
            "betclic-market-group",
            "betclic-sport-market",
            "betclic-odds-button",
            "[class*='market']",
            "[class*='odd']",
            "[class*='Market']",
            "[class*='Odd']",
            "sports-market",
            "odds-button",
            "[data-testid]",
        ]
        for sel in selectors_to_check:
            try:
                count = await page.evaluate(f"document.querySelectorAll('{sel}').length")
                if count > 0:
                    print(f"  ✓ '{sel}': {count} elementów")
                    # Pokaż przykład
                    sample = await page.evaluate(f"""
                        (() => {{
                            const el = document.querySelector('{sel}');
                            return el ? el.outerHTML.substring(0, 300) : null;
                        }})()
                    """)
                    if sample:
                        print(f"    Przykład: {sample[:200]}")
            except Exception as e:
                pass

        # Sprawdź custom elements (Web Components)
        print("\n--- Custom Elements (Web Components) ---")
        custom_els = await page.evaluate("""
            () => {
                const tags = new Set();
                document.querySelectorAll('*').forEach(el => {
                    if (el.tagName.includes('-')) tags.add(el.tagName.toLowerCase());
                });
                return [...tags].slice(0, 40);
            }
        """)
        for el in custom_els:
            print(f"  <{el}>")

        # Sprawdź data-testid
        print("\n--- Elementy z data-testid ---")
        testids = await page.evaluate("""
            () => {
                const els = document.querySelectorAll('[data-testid]');
                const ids = new Set();
                els.forEach(el => ids.add(el.getAttribute('data-testid')));
                return [...ids].slice(0, 30);
            }
        """)
        for tid in testids:
            print(f"  data-testid='{tid}'")

        # API calls przechwycone
        print(f"\n--- Przechwycone API calle ({len(api_calls)}) ---")
        for call in api_calls[:15]:
            print(f"  URL: {call['url'][:100]}")
            print(f"  Size: {call['size']}B  Preview: {call['preview'][:100]}")
            print()

        # Zapisz HTML do pliku do analizy
        with open("betclic_match_page.html", "w", encoding="utf-8") as f:
            f.write(content)
        print(f"\nHTML zapisany do betclic_match_page.html ({len(content)} znaków)")

        await browser.close()

asyncio.run(main())
