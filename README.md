# BETCOMPARE · Odds Comparison Platform

Full-stack **soccer odds** aggregation: a **Python / Flask** API that discovers matches and scrapes prices from multiple bookmaker sources, plus a **Next.js (App Router)** frontend for comparison-first browsing.

Focused on **Top 5 European leagues** and **UEFA Champions League**, with a **canonical market model** so bookmakers line up in one UI.

---

## Highlights

| Area | What it does |
|------|----------------|
| **Aggregation** | Parallel discovery + per-bookmaker adapters in `backend/scrapers/` |
| **Normalization** | Shared keys: `1x2`, `dc`, `btts`, `ou_05` … `ou_45` |
| **Matching** | Dedup across naming differences (aliases, order swaps, fuzzy team match) |
| **UI** | React + TypeScript; dark theme, league filters, full bookmaker rows per outcome |
| **Resilience** | Timeouts, caches, fallbacks when a site blocks or omits lines |
| **LLM-ready** | `frontend/src/lib/odds-llm-prompt.ts` — prompt scaffolding (optional; not wired to UI) |

---

## Tech Stack

| Layer | Stack |
|-------|--------|
| **API** | Python 3, **Flask**, **Flask-CORS** |
| **Scraping** | **Playwright** (Chromium), **requests**, **curl_cffi**, **BeautifulSoup** (per bookmaker) |
| **Concurrency** | asyncio, threading (orchestration in `server.py`) |
| **UI** | **Next.js 15** (App Router), **React 19**, **TypeScript** |
| **Styling** | **Tailwind CSS v4** (`@tailwindcss/postcss`) |
| **Motion** | Motion (`motion/react`) |

---

## Repository Structure

```text
.
├── backend/
│   ├── server.py           # Flask entrypoint, routes, orchestration
│   ├── config.py           # Bookmakers list, market metadata, constants
│   ├── utils.py            # Normalization, IDs, league filters, team matching
│   ├── compare.py          # Builds comparison payloads
│   ├── store.py            # In-memory matches + odds cache
│   ├── markets_soccer.py   # Soccer market rules / labels
│   ├── browser.py          # Shared Playwright helpers
│   ├── requirements.txt
│   └── scrapers/           # discover + get_odds per bookmaker
│
├── frontend/
│   ├── src/
│   │   ├── app/            # Next.js: layout.tsx, page.tsx, globals.css
│   │   ├── components/    # EventCard, MatchDetails
│   │   ├── services/      # api.ts → REST client for Flask
│   │   ├── lib/           # public-api-base, odds-llm-prompt
│   │   ├── App.tsx        # Main client app shell
│   │   └── types.ts       # TypeScript shapes for API JSON
│   ├── next.config.ts
│   ├── postcss.config.mjs
│   ├── package.json
│   └── .env.example        # Copy → .env.local (see below)
│
├── README.md
└── LICENSE
```

Generated / local-only (not committed — see `.gitignore`): `frontend/node_modules/`, `frontend/.next/`, Python `__pycache__/`, `.venv/`, `frontend/.env.local`.

---

## Prerequisites

- **Python** 3.10+ (virtualenv recommended)
- **Node.js** 20+ (LTS) and **npm**
- **Chromium** for Playwright (installed via CLI below)

---

## Quick Start

### 1. Backend (Flask — port `5000`)

```bash
cd backend
python -m venv .venv

# Windows:
.venv\Scripts\activate
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
python -m playwright install chromium
python server.py
```

API base: `http://127.0.0.1:5000` (same as `http://localhost:5000` for the browser).

### 2. Frontend (Next.js — port `3000`)

```bash
cd frontend
npm install

# Optional: if Flask is not on localhost:5000 — copy and edit
copy .env.example .env.local       # Windows
# cp .env.example .env.local       # macOS / Linux

npm run dev
```

Open **`http://localhost:3000`** — the UI calls the backend using `NEXT_PUBLIC_BACKEND_URL` (default `http://localhost:5000`).

### Production build (frontend)

```bash
cd frontend
npm run build
npm run start          # serves on port 3000 (see package.json)
```

---

## Environment Variables

| Variable | Where | Purpose |
|----------|--------|---------|
| `NEXT_PUBLIC_BACKEND_URL` | `frontend/.env.local` | Origin of Flask API **without** trailing `/api` (default: `http://localhost:5000`). |

Only variables prefixed with `NEXT_PUBLIC_` are exposed to browser code. Do **not** commit `.env.local`; use `.env.example` as documentation.

---

## REST API (Flask)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/status` | Health check |
| GET | `/api/bookmakers` | Display names + discovery order |
| GET | `/api/matches?sport=soccer&days=1` | Canonical match list |
| GET | `/api/matches/<id>` | Single match |
| GET | `/api/matches/<id>/odds/<bookmaker>` | Raw odds for one bookmaker |
| GET | `/api/matches/<id>/comparison?full=1` | Aggregated comparison |
| POST | `/api/matches/refresh` | Body: `{ "sport": "soccer" }` — refresh discovery |
| POST | `/api/matches/<id>/refresh/<bookmaker>` | Refresh one bookmaker for a match |
| POST | `/api/preload` | Body: `{ "sport", "days" }` — background odds preload |
| GET | `/api/preload/status` | Preload progress |
| GET | `/api/cache/clear` | Clear server cache (dev) |

---

## Data & Market Model (soccer)

Normalized keys for cross-bookmaker tables:

- `1x2`, `dc`, `btts`, `ou_05`, `ou_15`, `ou_25`, `ou_35`, `ou_45`

If a bookmaker does not publish a line (e.g. some events have no `ou_05`), that cell is empty — not always a parser bug.

---

## Troubleshooting

| Symptom | Likely cause |
|---------|----------------|
| **Betclic empty / 403** | Anti-bot; backend may fall back to discovery hints only for 1X2 |
| **One bookmaker missing a line** | Operator does not offer that market on that event |
| **List loads forever** | Slow/hung scrapers; discovery uses timeouts — wait or reduce `days` |
| **UI “no server”** | Flask not running or wrong `NEXT_PUBLIC_BACKEND_URL` |

---

## Development Notes

- Scrapers break when sites change; prefer defensive parsing and logging.
- After changing env vars, restart `next dev`.
- Delete `frontend/.next` if Next cache acts strange.

---

## Publishing on GitHub

1. Create an empty repository (no README if you already have this one).
2. `git init` → `git add` → `git commit` → add `origin` → `git push`.
3. In **Repository → About → Settings (gear)**:
   - Paste **Description** and **Topics** from the block below (English is standard for discoverability).

### Suggested repository description (copy-paste)

```text
Soccer odds comparison: Flask API + multi-bookmaker scrapers (Playwright/HTTP), canonical markets, Next.js 15 + React + TypeScript UI. Educational — respect ToS and local law.
```

Shorter alternative:

```text
Full-stack soccer odds aggregator: Python/Flask scraping API + Next.js comparison UI. Not affiliated with any bookmaker.
```

### Suggested topics / tags (add one by one in GitHub Topics)

```text
python flask nextjs react typescript tailwindcss soccer football odds-comparison web-scraping playwright rest-api sports-betting poland open-source
```

---

## License

See [LICENSE](LICENSE) (MIT).

---

## Disclaimer

This project is for **educational and technical comparison** only.  
Use it responsibly and in compliance with **local law**, **bookmaker terms of use**, and **platform policies**. No affiliation with any betting operator.
