"""
scrapers/__init__.py — rejestr scraperów

Żeby dodać nowego bukmachera:
1. Stwórz plik scrapers/<nazwa>.py z funkcją get_odds(match_obj, sport) -> dict
2. Zaimportuj go tu i dodaj do SCRAPER_REGISTRY i DISCOVER_REGISTRY
3. Uzupełnij config.py (BOOKMAKERS, LIST_URLS, SPORT_SLUG)
"""

from scrapers.fuksiarz import discover as discover_fuksiarz, get_odds as get_odds_fuksiarz
from scrapers.efortuna import discover as discover_efortuna, get_odds as get_odds_efortuna
from scrapers.betclic  import discover as discover_betclic,  get_odds as get_odds_betclic
from scrapers.etoto    import discover as discover_etoto,    get_odds as get_odds_etoto
from scrapers.sts      import discover as discover_sts,      get_odds as get_odds_sts
from scrapers.superbet import discover as discover_superbet, get_odds as get_odds_superbet
from scrapers.lvbet    import discover as discover_lvbet,    get_odds as get_odds_lvbet
from scrapers.betfan   import discover as discover_betfan,   get_odds as get_odds_betfan
from scrapers.totalbet import discover as discover_totalbet, get_odds as get_odds_totalbet

# Mapa: nazwa_bukmachera → funkcja zwracająca kursy
# get_odds(match_obj: dict, sport: str) -> dict
SCRAPER_REGISTRY = {
    "fuksiarz": get_odds_fuksiarz,
    "efortuna": get_odds_efortuna,
    "betclic":  get_odds_betclic,
    "etoto":    get_odds_etoto,
    "sts":      get_odds_sts,
    "superbet": get_odds_superbet,
    "lvbet":    get_odds_lvbet,
    "betfan":   get_odds_betfan,
    "totalbet": get_odds_totalbet,
}

# Mapa: nazwa_bukmachera → funkcja odkrywająca mecze
# discover(sport: str, days: int) -> list
DISCOVER_REGISTRY = {
    "fuksiarz": discover_fuksiarz,
    "efortuna": discover_efortuna,
    "betclic":  discover_betclic,
    "etoto":    discover_etoto,
    "sts":      discover_sts,
    "superbet": discover_superbet,
    "lvbet":    discover_lvbet,
    "betfan":   discover_betfan,
    "totalbet": discover_totalbet,
}
