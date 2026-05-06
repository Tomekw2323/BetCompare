"""
Sprawdza jakie rynki (gameName) zwraca Fuksiarz dla koszykówki.
Uruchom w backend/: python check_basketball.py
"""
import asyncio, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scrapers.fuksiarz import discover
from scrapers.fuksiarz import extract_altenar_odds

async def main():
    print("Pobieranie meczów koszykówki z Fuksiarz...")
    matches = await discover("basketball", 3)
    print(f"Znaleziono {len(matches)} meczów\n")

    # Weź pierwszy mecz z games_cache
    target = None
    for m in matches:
        games = m.get("hints", {}).get("fuksiarz", {}).get("games_cache", [])
        if len(games) > 5:
            target = m
            break

    if not target:
        print("Brak meczu z games_cache")
        return

    games = target["hints"]["fuksiarz"]["games_cache"]
    print(f"Mecz: {target['home']} vs {target['away']} | {target.get('league','')} | {len(games)} gier\n")

    for g in games:
        gname = g.get('gameName', '')
        outcomes = g.get('outcomes', [])
        print(f"  gameName='{gname}'")
        for o in outcomes[:3]:
            print(f"    '{o.get('outcomeName','')}' = {o.get('outcomeOdds','')}")
        print()

asyncio.run(main())
