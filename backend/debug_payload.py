"""
debug_payload.py — pokazuje zawartość konkretnego payloadu po fragmencie URL
python debug_payload.py superbet events/by-date
python debug_payload.py superbet top-list
python debug_payload.py sts offer
"""
import json, sys, os

bk = sys.argv[1] if len(sys.argv) > 1 else "superbet"
needle = sys.argv[2] if len(sys.argv) > 2 else "events"
extra = sys.argv[3] if len(sys.argv) > 3 else ""  # "markets" — dumps all unique marketNames

path = os.path.join(os.path.dirname(__file__), f"debug_{bk}.json")
with open(path, encoding="utf-8") as f:
    data = json.load(f)

for item in data:
    url = item.get("url", "")
    if needle.lower() not in url.lower():
        continue

    d = item.get("data")

    if extra == "markets":
        # Zbierz unikalne nazwy rynków z płaskiej listy odds
        event_list = d.get("data", []) if isinstance(d, dict) else (d if isinstance(d, list) else [])
        market_names = {}
        for ev in event_list[:5]:  # pierwsze 5 meczów
            for o in (ev.get("odds") or []):
                mn = o.get("marketName", "")
                code = o.get("code", "")
                name = o.get("name", "")
                k = mn
                if k not in market_names:
                    market_names[k] = []
                market_names[k].append(f"code={code!r} name={name!r}")
        print(f"\n=== {url[:80]} — MARKET NAMES ===")
        for mn, samples in sorted(market_names.items()):
            print(f"  {mn!r:40s} → {samples[:3]}")
        continue

    print(f"\n=== {url} ===")
    snippet = json.dumps(d, ensure_ascii=False, indent=2, default=str)
    lines = snippet.splitlines()
    for line in lines[:80]:
        print(line)
    if len(lines) > 80:
        print(f"  ... ({len(lines)-80} more lines)")
    print()
