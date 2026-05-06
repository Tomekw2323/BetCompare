"""
config.py — stałe konfiguracyjne
Dodając nowego bukmachera: uzupełnij BOOKMAKERS, LIST_URLS, SPORT_SLUG.
"""

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36"
)

ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--disable-extensions",
    "--disable-popup-blocking",
    "--profile-directory=Default",
    "--ignore-certificate-errors",
    "--disable-features=IsolateOrigins,site-per-process",
    "--flag-switches-begin",
    "--disable-site-isolation-trials",
    "--flag-switches-end",
    "--lang=pl-PL",
    "--window-size=1366,900",
]

# ── Bukmacherzy ───────────────────────────────────────────────────────────────
# Żeby dodać nowego: dopisz tu wpis, potem stwórz scrapers/<nazwa>.py
BOOKMAKERS = {
    "fuksiarz": {"name": "Fuksiarz", "color": "#2e7d32"},
    "efortuna": {"name": "eFortuna", "color": "#f5a623"},
    "betclic":  {"name": "Betclic",  "color": "#0097a7"},
    "etoto":    {"name": "Etoto",    "color": "#0277bd"},
    "sts":      {"name": "STS",      "color": "#d32f2f"},
    "superbet": {"name": "Superbet", "color": "#ffcc00"},
    "lvbet":    {"name": "LVBet",    "color": "#111827"},
    "betfan":   {"name": "Betfan",   "color": "#7b1fa2"},
    "totalbet": {"name": "TOTALbet", "color": "#0d9488"},
}

# ── URL-e list meczów ─────────────────────────────────────────────────────────
LIST_URLS = {
    "fuksiarz": {
        "soccer":     "https://www.fuksiarz.pl/zaklady-bukmacherskie/pilka-nozna/",
        "basketball": "https://www.fuksiarz.pl/zaklady-bukmacherskie/koszykowka/",
        "tennis":     "https://www.fuksiarz.pl/zaklady-bukmacherskie/tenis/",
    },
    "efortuna": {
        "soccer":     "https://www.efortuna.pl/zaklady-bukmacherskie/pilka-nozna",
        "basketball": "https://www.efortuna.pl/zaklady-bukmacherskie/koszykowka",
        "tennis":     "https://www.efortuna.pl/zaklady-bukmacherskie/tenis",
    },
    "betclic": {
        "soccer":     "https://www.betclic.pl/pilka-nozna-s1",
        "basketball": "https://www.betclic.pl/koszykowka-s4",
        "tennis":     "https://www.betclic.pl/tenis-s2",
    },
    "etoto": {
        "soccer":     "https://www.etoto.pl/pilka-nozna/",
        "basketball": "https://www.etoto.pl/koszykowka/",
        "tennis":     "https://www.etoto.pl/tenis/",
    },
    "sts": {
        "soccer":     "https://www.sts.pl/zaklady-bukmacherskie/pilka-nozna/",
        "basketball": "https://www.sts.pl/zaklady-bukmacherskie/koszykowka/",
        "tennis":     "https://www.sts.pl/zaklady-bukmacherskie/tenis/",
    },
    "superbet": {
        "soccer":     "https://superbet.pl/zaklady-bukmacherskie/pilka-nozna/",
        "basketball": "https://superbet.pl/zaklady-bukmacherskie/koszykowka/",
        "tennis":     "https://superbet.pl/zaklady-bukmacherskie/tenis/",
    },
    "lvbet": {
        "soccer":     "https://lvbet.pl/pl/pre-matches",
        "basketball": "https://lvbet.pl/pl/pre-matches",
        "tennis":     "https://lvbet.pl/pl/pre-matches",
    },
    "betfan": {
        "soccer":     "https://www.betfan.pl/zaklady-bukmacherskie/pilka-nozna/",
        "basketball": "https://www.betfan.pl/zaklady-bukmacherskie/koszykowka/",
        "tennis":     "https://www.betfan.pl/zaklady-bukmacherskie/tenis/",
    },
    "totalbet": {
        "soccer":     "https://www.totalbet.pl/",
        "basketball": "https://www.totalbet.pl/",
        "tennis":     "https://www.totalbet.pl/",
    },
}

# ── Filtrowanie discovery (piłka) — tylko Top5 + Liga Mistrzów ──
FILTER_SOCCER_DISCOVERY = True

# Betfan: tylko regiony (poziom 2) odpowiadające Top5 + Międzynarodowe (LM)
BETFAN_SOCCER_REGION_NAMES = frozenset({
    "anglia", "niemcy", "hiszpania", "wlochy", "francja", "miedzynarodowe",
})

# Betclic: strony discovery dla Top5 + fallback globalny dla LM
BETCLIC_SOCCER_DISCOVERY_URLS = [
    "https://www.betclic.pl/pilka-nozna-sfootball/premier-league-c3",
    "https://www.betclic.pl/pilka-nozna-sfootball/bundesliga-c5",
    "https://www.betclic.pl/pilka-nozna-sfootball/la-liga-c7",
    "https://www.betclic.pl/pilka-nozna-sfootball/ligue-1-c4",
    "https://www.betclic.pl/pilka-nozna-sfootball/serie-a-c6",
    "https://www.betclic.pl/pilka-nozna-s1",
]

# ── Slug sportów (fragment URL) ───────────────────────────────────────────────
SPORT_SLUG = {
    "fuksiarz": {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
    "efortuna": {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
    "betclic":  {"soccer": "sfootball",    "basketball": "sbasketball", "tennis": "stennis"},
    "etoto":    {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
    "sts":      {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
    "superbet": {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
    "lvbet":    {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
    "betfan":   {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
    "totalbet": {"soccer": "pilka-nozna",  "basketball": "koszykowka", "tennis": "tenis"},
}

# ── Rynki core per sport ───────────────────────────────────────────────────────
CORE_MARKETS = {
    "soccer":     {"1x2", "dc", "btts", "ou_25"},
    "basketball": {"ml"},
    "tennis":     set(),
}

# ── URL-e lig Betclic (discovery po lidze) ────────────────────────────────────
BETCLIC_LEAGUE_URLS = {
    "premier league": "https://www.betclic.pl/pilka-nozna-sfootball/premier-league-c3",
    "bundesliga":     "https://www.betclic.pl/pilka-nozna-sfootball/bundesliga-c5",
    "la liga":        "https://www.betclic.pl/pilka-nozna-sfootball/la-liga-c7",
    "laliga":         "https://www.betclic.pl/pilka-nozna-sfootball/la-liga-c7",
    "ligue 1":        "https://www.betclic.pl/pilka-nozna-sfootball/ligue-1-c4",
    "serie a":        "https://www.betclic.pl/pilka-nozna-sfootball/serie-a-c6",
    # Betclic czasem zmienia slug Ligi Mistrzów; listing globalny jest najstabilniejszym fallbackiem
    "liga mistrzow": "https://www.betclic.pl/pilka-nozna-s1",
    "uefa champions league": "https://www.betclic.pl/pilka-nozna-s1",
    "champions league": "https://www.betclic.pl/pilka-nozna-s1",
}

# ── Domeny do pominięcia przy intercept_json ──────────────────────────────────
SKIP_DOMAINS = [
    "google", "facebook", "analytics", "gtm", "sentry", "hotjar",
    "cookiebot", "onetrust", "launchdarkly", "scorealarm", "survicate",
    "usercentrics", "bloomreach", "clarity.ms", "dam.begmedia",
    "translations", "cms-client", "campaigns", "optimove",
]

# ── Kategorie Fuksiarz do pominięcia ─────────────────────────────────────────
FUKSIARZ_BAD = {
    "boost", "specjalne", "specials", "wirtualne",
    "virtual", "esport", "politics", "rozrywka",
    "outright", "dlugoterminowe", "long term", "longterm",
    "winner", "zwyciezca turnieju",
}

# ── TTL cache (sekundy) ───────────────────────────────────────────────────────
MATCH_TTL = 300   # 5 min
ODDS_TTL  = 120   # 2 min
EMPTY_TTL = 20    # 20 s

# ── Rynki ─────────────────────────────────────────────────────────────────────
# Klucze dozwolone w sanitize_markets — dodaj tu nowy rynek gdy go implementujesz
ALLOWED_MARKETS = {
    # Piłka nożna
    "1x2", "dc", "btts", "dnb", "qualify", "ht_ft", "goal_range",
    "ou_05", "ou_15", "ou_25", "ou_35", "ou_45",
    # Koszykówka — wynik
    "ml",          # moneyline (1/2, bez remisu)
    # Koszykówka — O/U punktów (całe mecze NBA mają progi ~200-230)
    "pts_ou",      # over/under punktów (dynamiczny próg)
    # Handicap punktowy
    "hcp",         # handicap (dynamiczny)
}

MARKET_META = {
    "1x2":   {"name": "Wynik meczu (1X2)",          "outcomes": {"home": "1",    "draw": "X",     "away": "2"}},
    "dc":    {"name": "Podwojna szansa",             "outcomes": {"dc_1x": "1X",  "dc_12": "12",   "dc_x2": "X2"}},
    "btts":  {"name": "Obie druzyny strzelą (BTTS)", "outcomes": {"yes": "TAK",   "no": "NIE"}},
    "dnb":   {"name": "Zakład bez remisu",           "outcomes": {"home": "1",    "away": "2"}},
    "qualify": {"name": "Awans",                     "outcomes": {"home": "1",    "away": "2"}},
    "ht_ft": {"name": "1. połowa / mecz",            "outcomes": {}},
    "goal_range": {"name": "Przedział liczby goli",  "outcomes": {}},
    "ou_05": {"name": "Liczba goli (powyżej/poniżej 0.5)", "outcomes": {"over": "Powyżej", "under": "Poniżej"}},
    "ou_15": {"name": "Liczba goli (powyżej/poniżej 1.5)", "outcomes": {"over": "Powyżej", "under": "Poniżej"}},
    "ou_25": {"name": "Liczba goli (powyżej/poniżej 2.5)", "outcomes": {"over": "Powyżej", "under": "Poniżej"}},
    "ou_35": {"name": "Liczba goli (powyżej/poniżej 3.5)", "outcomes": {"over": "Powyżej", "under": "Poniżej"}},
    "ou_45": {"name": "Liczba goli (powyżej/poniżej 4.5)", "outcomes": {"over": "Powyżej", "under": "Poniżej"}},
    # Koszykówka
    "ml":    {"name": "Zwycięzca meczu",             "outcomes": {"home": "1",    "away": "2"}},
    "pts_ou":{"name": "Liczba punktów (O/U)",        "outcomes": {"over": "Ponad", "under": "Poniżej"}},
    "hcp":   {"name": "Handicap",                   "outcomes": {"home": "1",    "away": "2"}},
}

MARKET_ORDER = [
    "1x2", "dnb", "dc", "btts", "qualify",
    "ht_1x2", "ht_ft", "goal_range",
    "win_both_halves_home", "win_both_halves_away",
    "win_either_half_home", "win_either_half_away",
    "ml", "hcp", "pts_ou",
    "ou_05", "ou_15", "ou_25", "ou_35", "ou_45",
]
