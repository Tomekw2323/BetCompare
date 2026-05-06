import { CanonicalMatch, BookmakerOdds, Comparison } from '../types';
import { getPublicBackendOrigin } from '@/lib/public-api-base';

const BASE = `${getPublicBackendOrigin()}/api`;

// ── Match list ─────────────────────────────────────────
export async function fetchMatches(sport: string, days: number = 1): Promise<CanonicalMatch[]> {
  const res = await fetch(`${BASE}/matches?sport=${sport}&days=${days}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return data.matches || [];
}

// ── Odds per bookmaker ─────────────────────────────────
export async function fetchBookmakerOdds(matchId: string, bookmaker: string): Promise<BookmakerOdds> {
  const res = await fetch(`${BASE}/matches/${matchId}/odds/${bookmaker}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ── Comparison (after odds are cached) ────────────────
export async function fetchComparison(matchId: string, options?: { full?: boolean }): Promise<Comparison> {
  const full = options?.full ?? true;
  const res = await fetch(`${BASE}/matches/${matchId}/comparison?full=${full ? '1' : '0'}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ── Refresh ────────────────────────────────────────────
export async function refreshMatches(sport: string): Promise<void> {
  await fetch(`${BASE}/matches/refresh`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sport }),
  });
}

export async function refreshBookmaker(matchId: string, bookmaker: string): Promise<void> {
  await fetch(`${BASE}/matches/${matchId}/refresh/${bookmaker}`, { method: 'POST' });
}

// ── Preload ─────────────────────────────────────────────
export async function startPreload(sport: string, days: number): Promise<{ ok: boolean; reason?: string; total?: number }> {
  const res = await fetch(`${BASE}/preload`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sport, days }),
  });
  return res.json();
}

export interface PreloadStatus {
  running: boolean;
  done:    number;
  total:   number;
  errors:  number;
  current: string;
}

export async function fetchPreloadStatus(): Promise<PreloadStatus> {
  const res = await fetch(`${BASE}/preload/status`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ── Helpers ────────────────────────────────────────────
export const BK_NAMES: Record<string, string> = {
  fuksiarz: 'Fuksiarz',
  efortuna: 'eFortuna',
  betclic:  'Betclic',
  etoto:    'Etoto',
  sts:      'STS',
  superbet: 'Superbet',
  lvbet:    'LVBet',
  betfan:   'Betfan',
  totalbet: 'TOTALbet',
};

/** Kolejność bukmacherów w UI — zsynchronizowana z backendem (BOOKMAKERS). */
export const BOOKMAKERS = [
  'fuksiarz', 'efortuna', 'betclic', 'etoto', 'sts', 'superbet', 'lvbet', 'betfan',
  'totalbet',
];

/** Pobiera aktualną listę bukmacherów z API (żeby UI nie zostawał w tyle po zmianie backendu). */
export async function fetchBookmakersFromApi(): Promise<{
  order: string[];
  names: Record<string, string>;
}> {
  try {
    const res = await fetch(`${BASE}/bookmakers`);
    if (!res.ok) throw new Error('bookmakers');
    const data = await res.json();
    const order = Object.keys(data);
    const names: Record<string, string> = {};
    for (const k of order) {
      const n = data[k]?.name;
      names[k] = typeof n === 'string' ? n : BK_NAMES[k] || k;
    }
    return { order, names };
  } catch {
    return { order: [...BOOKMAKERS], names: { ...BK_NAMES } };
  }
}

/**
 * Kolejność bukmacherów na stronie meczu: najpierw z /api/bookmakers, potem doklejone
 * `availableBookmakers` i `hintsReady` z obiektu meczu (tak jak chipy na liście).
 * Dzięki temu Betfan / TOTALbet widać nawet gdy fetch /bookmakers się nie uda lub bundel był stary.
 */
export function mergeBookmakerOrder(
  apiOrder: string[],
  match: { availableBookmakers?: string[]; hintsReady?: string[] },
): string[] {
  const tail = [...(match.availableBookmakers ?? []), ...(match.hintsReady ?? [])];
  const seen = new Set<string>();
  const out: string[] = [];
  const push = (bk: string) => {
    const k = String(bk || '').trim();
    if (!k) return;
    const lk = k.toLowerCase();
    if (seen.has(lk)) return;
    seen.add(lk);
    out.push(k);
  };
  for (const bk of apiOrder) push(bk);
  for (const bk of tail) push(bk);
  return out;
}
