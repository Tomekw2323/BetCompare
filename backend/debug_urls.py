"""
debug_urls.py — pokazuje listę URL-i ze wszystkich zebranych payloadów.
python debug_urls.py sts
python debug_urls.py superbet
python debug_urls.py lvbet
"""
import json, sys, os

bk = sys.argv[1] if len(sys.argv) > 1 else "sts"
path = os.path.join(os.path.dirname(__file__), f"debug_{bk}.json")

with open(path, encoding="utf-8") as f:
    data = json.load(f)

print(f"\n=== {bk.upper()}: {len(data)} payloads ===")
for i, item in enumerate(data):
    url = item.get("url", "?")
    d = item.get("data")
    if isinstance(d, dict):
        shape = f"dict keys={list(d.keys())[:8]}"
    elif isinstance(d, list):
        shape = f"list[{len(d)}]"
        if d and isinstance(d[0], dict):
            shape += f" item_keys={list(d[0].keys())[:8]}"
    else:
        shape = str(type(d).__name__)
    print(f"  #{i+1:02d}  {url[:100]}")
    print(f"        {shape}")
