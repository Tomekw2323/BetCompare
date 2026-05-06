"""
test_betclic_parser.py — testuje nowy parser na zapisanym betclic_match_page.html

Uruchom w backend/:
    python test_betclic_parser.py

Wymaga pliku betclic_match_page.html (wygenerowanego przez test_betclic_dom.py)
"""
import asyncio
import re
import sys
import os

# Dodaj backend do path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from playwright.async_api import async_playwright
from config import ARGS
from browser import make_ctx, click_cookies

# Skopiuj JS i funkcje parsowania z nowego betclic.py
_DOM_EXTRACT_JS = """
() => {
    const results = [];
    const marketEls = document.querySelectorAll(
        'sports-markets-single-market, sports-simple-markets'
    );

    marketEls.forEach(marketEl => {
        const headEl = marketEl.querySelector('.marketBox_headTitle, .marketBox_head');
        const marketName = headEl ? headEl.textContent.trim() : '';
        const items = marketEl.querySelectorAll('.marketBox_item');
        const buttons = [];

        items.forEach(item => {
            const labelEl = item.querySelector('.marketBox_lineSelection');
            const label = labelEl ? labelEl.textContent.trim() : '';
            const oddEl = item.querySelector('bcdk-bet-button-label, .bet-button-label');
            let oddText = oddEl ? oddEl.textContent.trim() : '';
            if (!oddText) {
                const full = item.textContent || '';
                const m = full.match(/\\b(\\d+[.,]\\d{2})\\b/);
                if (m) oddText = m[1];
            }
            if (label || oddText) buttons.push({ label, odd: oddText });
        });

        if (buttons.length === 0) {
            const wrappers = marketEl.querySelectorAll('bcdk-bet-button-wrapper');
            wrappers.forEach(w => {
                const labelEl = w.closest('.marketBox_item')
                    ? w.closest('.marketBox_item').querySelector('.marketBox_lineSelection')
                    : null;
                const label = labelEl ? labelEl.textContent.trim() : '';
                const oddEl = w.querySelector('bcdk-bet-button-label');
                const oddText = oddEl ? oddEl.textContent.trim() : '';
                if (oddText) buttons.push({ label, odd: oddText });
            });
        }

        if (buttons.length >= 2) results.push({ marketName, buttons });
    });
    return results;
}
"""

MATCH_URL = "https://www.betclic.pl/pilka-nozna-sfootball/ms-eliminacje-europa-c2010/polska-albania-m955383883948032"
HOME = "Polska"
AWAY = "Albania"


def _parse_odd_val(s):
    try:
        f = float(str(s).replace(",", ".").strip())
        return round(f, 2) if 1.01 <= f <= 200 else None
    except Exception:
        return None


async def main():
    import os
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe"),
    ]
    chrome_exe = next((p for p in chrome_paths if os.path.exists(p)), None)

    launch_kwargs = {"headless": True, "args": ARGS}
    if chrome_exe:
        launch_kwargs["executable_path"] = chrome_exe
        print(f"Używam Chrome: {chrome_exe}")
    else:
        print("Chrome nie znaleziony — używam Playwright Chromium")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**launch_kwargs)
        ctx = await make_ctx(browser)
        page = await ctx.new_page()

        print(f"\nWchodzę na: {MATCH_URL}")
        try:
            await page.goto(MATCH_URL, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            print(f"Błąd goto: {e}")
            await browser.close()
            return

        await click_cookies(page)
        await page.wait_for_timeout(4000)

        # Czekaj na Web Components
        try:
            await page.wait_for_selector(
                "sports-markets-single-market, sports-simple-markets, .marketBox_item",
                timeout=8000,
            )
            print("✓ Znaleziono elementy rynków")
        except Exception:
            print("✗ Timeout czekając na elementy rynków")

        await page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
        await page.wait_for_timeout(1000)

        # Sprawdź co jest w DOM
        counts = await page.evaluate("""
            () => ({
                singleMarket: document.querySelectorAll('sports-markets-single-market').length,
                simpleMarkets: document.querySelectorAll('sports-simple-markets').length,
                marketBoxItem: document.querySelectorAll('.marketBox_item').length,
                bcdkLabel: document.querySelectorAll('bcdk-bet-button-label').length,
                bcdkWrapper: document.querySelectorAll('bcdk-bet-button-wrapper').length,
                marketBoxHead: document.querySelectorAll('.marketBox_headTitle').length,
            })
        """)
        print(f"\n--- Liczba elementów w DOM ---")
        for k, v in counts.items():
            print(f"  {k}: {v}")

        # Uruchom ekstrakcję
        print(f"\n--- Ekstrakcja kursów ---")
        raw_markets = await page.evaluate(_DOM_EXTRACT_JS)
        print(f"Znaleziono {len(raw_markets)} rynków\n")

        for rm in raw_markets:
            print(f"  Rynek: '{rm['marketName']}'")
            for b in rm['buttons']:
                odd = _parse_odd_val(b.get('odd', ''))
                marker = "✓" if odd else "✗"
                print(f"    {marker} label='{b['label']}'  odd='{b['odd']}'  → {odd}")
            print()

        # Jeśli brak rynków — debug
        if not raw_markets:
            print("BRAK RYNKÓW — sprawdzam alternately...")

            # Sprawdź innerText całej strony
            sample = await page.evaluate("""
                () => {
                    const el = document.querySelector('sports-match-markets');
                    return el ? el.innerText.substring(0, 2000) : 'sports-match-markets NOT FOUND';
                }
            """)
            print(f"\nsports-match-markets innerText:\n{sample}")

            # Sprawdź pierwszy bcdk-bet-button-label
            first_label = await page.evaluate("""
                () => {
                    const els = document.querySelectorAll('bcdk-bet-button-label');
                    return [...els].slice(0, 10).map(e => ({
                        text: e.textContent.trim(),
                        parent: e.parentElement ? e.parentElement.tagName : '',
                        grandparent: e.parentElement && e.parentElement.parentElement
                            ? e.parentElement.parentElement.className
                            : ''
                    }));
                }
            """)
            print(f"\nPierwsze bcdk-bet-button-label:")
            for fl in first_label:
                print(f"  text='{fl['text']}'  parent={fl['parent']}  gp_class='{fl['grandparent']}'")

        await browser.close()
        print("\nGotowe.")

asyncio.run(main())
