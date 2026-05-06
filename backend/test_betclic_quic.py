# test_betclic_quick.py
import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.goto("https://www.betclic.pl/pilka-nozna-s1", 
                       wait_until="domcontentloaded", timeout=30000)
        title = await page.title()
        content = await page.content()
        print(f"Title: {title}")
        print(f"Page length: {len(content)}")
        print(f"Has 'blocked': {'blocked' in content.lower()}")
        print(f"Has 'cloudflare': {'cloudflare' in content.lower()}")
        print(f"Has 'eventCard': {'eventCard' in content}")
        print(f"Has 'scoreboardData': {'scoreboardData' in content}")
        # Pokaż pierwsze 2000 znaków HTML
        print(f"\n--- Pierwsze 2000 znaków ---")
        print(content[:2000])
        await browser.close()

asyncio.run(main())