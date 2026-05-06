import React, { useEffect, useState, useCallback } from 'react';
import { CanonicalMatch } from './types';
import { fetchMatches, refreshMatches, startPreload, fetchPreloadStatus, type PreloadStatus } from './services/api';
import { EventCard } from './components/EventCard';
import { MatchDetails } from './components/MatchDetails';
import { Search, RefreshCw, Calendar, ChevronLeft, ChevronRight, Trophy, AlertCircle, TrendingUp, Zap, CheckCircle2 } from 'lucide-react';
import { motion, AnimatePresence } from 'motion/react';
import { cn } from './utils';
import { getPublicBackendOrigin } from '@/lib/public-api-base';

const SPORT_SOCCER = 'soccer';

const LEAGUES: { label: string; exact: string[]; pair?: [string, string] }[] = [
  { label: 'Premier League', exact: ['Premier League'], pair: ['Premier League', 'Anglia'] },
  { label: 'Bundesliga',     exact: ['Bundesliga'],     pair: ['Bundesliga', 'Niemcy'] },
  { label: 'LaLiga',         exact: ['LaLiga', 'La Liga'], pair: ['LaLiga', 'Hiszpania'] },
  { label: 'Ligue 1',        exact: ['Ligue 1'],        pair: ['Ligue 1', 'Francja'] },
  { label: 'Serie A',        exact: ['Serie A'],        pair: ['Serie A', 'Włochy'] },
  {
    label: 'Liga Mistrzów',
    exact: ['Liga Mistrzów', 'Liga Mistrzow', 'UEFA Champions League', 'Champions League'],
    pair: ['Liga Mistrzów', 'UEFA'],
  },
];

const EPL_TEAM_HINTS = [
  'arsenal', 'aston villa', 'bournemouth', 'brentford', 'brighton',
  'chelsea', 'crystal palace', 'everton', 'fulham', 'ipswich',
  'leicester', 'liverpool', 'manchester city', 'manchester united',
  'newcastle', 'nottingham forest', 'southampton', 'tottenham',
  'west ham', 'wolves', 'wolverhampton',
];

function isEplTeam(name: string): boolean {
  const n = (name || '').toLowerCase().trim();
  if (!n) return false;
  return EPL_TEAM_HINTS.some(h => n.includes(h) || h.includes(n));
}

function canonicalLeague(league: string, homeTeam: string = '', awayTeam: string = ''): string | null {
  const l = league.trim();
  if (!l) return null;
  for (const lg of LEAGUES) {
    if (lg.exact.some(e => e.toLowerCase() === l.toLowerCase())) return lg.label;
  }
  const lLow = l.toLowerCase();
  if (
    lLow.includes('zakł. sezon') || lLow.includes('zakl sezon')
    || lLow.includes('zak sezon')
    || lLow.includes('outright') || lLow.includes('long term')
    || lLow.includes('długotermin')
  ) return null;

  if (lLow.includes('liga mistrz') || lLow.includes('champions league')) return 'Liga Mistrzów';

  if (lLow.includes('premier league')) {
    if (lLow.includes('anglia') || lLow.includes('england')) return 'Premier League';
    if (
      lLow.includes('egypt') || lLow.includes('egipt')
      || lLow.includes('israel') || lLow.includes('izrael')
      || lLow.includes('scottish') || lLow.includes('szkoc')
      || lLow.includes('northern ireland') || lLow.includes('irlandia')
      || lLow.includes('jamaj') || lLow.includes('jamaica')
    ) return null;
    if (!(isEplTeam(homeTeam) && isEplTeam(awayTeam))) return null;
    return 'Premier League';
  }
  if (
    lLow.includes('bundesliga')
    && !lLow.includes('2. bundes') && !lLow.includes('druga')
    && !lLow.includes('austria')
  ) return 'Bundesliga';
  if (lLow.includes('la liga') && !lLow.includes('segunda')) return 'LaLiga';
  if (
    lLow.includes('serie a')
    && !lLow.includes('serie b') && !lLow.includes('serie c')
    && !lLow.includes('brazyl') && !lLow.includes('argent')
    && !lLow.includes('carioca') && !lLow.includes('paulista')
    && !lLow.includes('liga premier')
  ) return 'Serie A';
  if (lLow.includes('ligue 1')) {
    if (lLow.includes('francja') || lLow.includes('france') || lLow.includes('uber eats')) return 'Ligue 1';
    return null;
  }
  return null;
}

export default function App() {
  const [allMatches, setAllMatches]         = useState<CanonicalMatch[]>([]);
  const [loading, setLoading]               = useState(false);
  const [error, setError]                   = useState<string | null>(null);
  const [days, setDays]                     = useState(1);
  const [searchQuery, setSearchQuery]       = useState('');
  const [selectedLeague, setSelectedLeague] = useState<string | null>(null);
  const [selectedMatch, setSelectedMatch]   = useState<CanonicalMatch | null>(null);
  const [serverOk, setServerOk]             = useState<boolean | null>(null);
  const [preload, setPreload]               = useState<PreloadStatus | null>(null);
  const [preloadDoneAt, setPreloadDoneAt]   = useState(0);

  useEffect(() => {
    const origin = getPublicBackendOrigin();
    const check = () =>
      fetch(`${origin}/api/status`, { signal: AbortSignal.timeout(3000) })
        .then(r => setServerOk(r.ok))
        .catch(() => setServerOk(false));
    check();
    const id = setInterval(check, 15000);
    return () => clearInterval(id);
  }, []);

  const loadMatches = useCallback(async (forceRefresh = false) => {
    setLoading(true); setError(null);
    try {
      if (forceRefresh) await refreshMatches(SPORT_SOCCER);
      const data = await fetchMatches(SPORT_SOCCER, days);
      setAllMatches(data);
    } catch (e: any) {
      const msg = e.message || '';
      setError(msg.includes('Failed to fetch') || msg.includes('ERR_CONNECTION')
        ? `Nie można połączyć się z serwerem. Upewnij się, że backend (Flask) działa (${getPublicBackendOrigin()}).`
        : `Błąd: ${msg}`);
    } finally { setLoading(false); }
  }, [days]);

  useEffect(() => { loadMatches(); }, [loadMatches]);

  // Polling statusu preloadu gdy działa
  useEffect(() => {
    if (!preload?.running) return;
    const id = setInterval(async () => {
      try {
        const status = await fetchPreloadStatus();
        setPreload(status);
        if (!status.running) {
          setPreloadDoneAt(Date.now());
          clearInterval(id);
        }
      } catch { clearInterval(id); }
    }, 1500);
    return () => clearInterval(id);
  }, [preload?.running]);

  const handlePreload = async () => {
    if (preload?.running) return;
    const res = await startPreload(SPORT_SOCCER, days);
    if (res.ok) {
      setPreload({ running: true, done: 0, total: res.total ?? 0, errors: 0, current: 'Startowanie…' });
    }
  };

  const inScope: CanonicalMatch[] = allMatches.filter(
    m => canonicalLeague(m.league || '', m.homeTeam, m.awayTeam) !== null,
  );

  const getLabel = (m: CanonicalMatch): string =>
    canonicalLeague(m.league || '', m.homeTeam, m.awayTeam) || m.league;

  const presentLabels: string[] = LEAGUES.map(l => l.label).filter(label =>
    inScope.some(m => canonicalLeague(m.league || '', m.homeTeam, m.awayTeam) === label),
  );

  const filtered = inScope.filter(m => {
    const q = searchQuery.toLowerCase();
    const okSearch = !q
      || m.homeTeam.toLowerCase().includes(q)
      || m.awayTeam.toLowerCase().includes(q)
      || (m.league || '').toLowerCase().includes(q);
    const okLeague = !selectedLeague || getLabel(m) === selectedLeague;
    return okSearch && okLeague;
  });

  return (
    <div className="min-h-screen bg-[#050505] text-white font-sans selection:bg-emerald-500/30 selection:text-emerald-200">

      {/* ── Header ── */}
      <header className="sticky top-0 z-50 bg-black/80 backdrop-blur-xl border-b border-white/5 px-4 py-4">
        <div className="max-w-7xl mx-auto flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex items-center gap-3 cursor-pointer"
            onClick={() => { setSelectedMatch(null); setSelectedLeague(null); }}>
            <div className="w-10 h-10 bg-emerald-500 rounded-lg flex items-center justify-center shadow-[0_0_20px_rgba(16,185,129,0.3)]">
              <TrendingUp className="text-black" size={24} strokeWidth={3} />
            </div>
            <div>
              <h1 className="text-xl font-black tracking-tighter text-white uppercase font-display">
                BET<span className="text-emerald-500">COMPARE</span>
              </h1>
            </div>
          </div>

          {!selectedMatch && (
            <div className="flex items-center gap-2">
              <div className={cn(
                'hidden md:flex items-center gap-2 px-3 py-1.5 rounded-xl text-[10px] font-bold uppercase tracking-widest border',
                serverOk === true  ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-400' :
                serverOk === false ? 'bg-rose-500/10 border-rose-500/20 text-rose-400' :
                                     'bg-zinc-800 border-white/5 text-zinc-500'
              )}>
                <div className={cn('w-1.5 h-1.5 rounded-full',
                  serverOk ? 'bg-emerald-500 animate-pulse' : 'bg-rose-500')} />
                {serverOk ? 'Serwer OK' : serverOk === false ? 'Brak serwera' : '…'}
              </div>
              <div className="relative flex-1 md:w-72">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-zinc-500" size={16} />
                <input type="text" placeholder="Szukaj drużyny…"
                  className="w-full pl-10 pr-4 py-2 bg-zinc-900/50 border border-white/5 focus:bg-zinc-900 focus:border-emerald-500/50 rounded-xl text-sm transition-all outline-none text-white placeholder:text-zinc-600"
                  value={searchQuery} onChange={e => setSearchQuery(e.target.value)} />
              </div>
              <button onClick={() => loadMatches(true)} disabled={loading}
                className="p-2 text-zinc-500 hover:text-emerald-400 hover:bg-white/5 rounded-xl transition-all disabled:opacity-50">
                <RefreshCw className={cn('w-5 h-5', loading && 'animate-spin')} />
              </button>
              <button
                onClick={handlePreload}
                disabled={preload?.running || loading || allMatches.length === 0}
                title="Załaduj wszystkie kursy dla wszystkich meczów"
                className={cn(
                  'flex items-center gap-2 px-3 py-2 rounded-xl text-[10px] font-black uppercase tracking-widest border transition-all',
                  preload?.running
                    ? 'bg-amber-500/10 border-amber-500/30 text-amber-400 cursor-not-allowed'
                    : preload && !preload.running && preload.done > 0
                    ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                    : 'bg-zinc-900 border-white/10 text-zinc-400 hover:border-emerald-500/40 hover:text-emerald-400'
                )}
              >
                {preload?.running
                  ? <><RefreshCw size={13} className="animate-spin" /> {preload.done}/{preload.total}</>
                  : preload && !preload.running && preload.done > 0
                  ? <><CheckCircle2 size={13} /> Kursy OK</>
                  : <><Zap size={13} /> Załaduj kursy</>
                }
              </button>
            </div>
          )}
        </div>
      </header>

      {/* ── Main ── */}
      <main className="max-w-7xl mx-auto px-4 py-8">
        <AnimatePresence mode="wait">

          {selectedMatch ? (
            <MatchDetails key={selectedMatch.id} match={selectedMatch} onBack={() => setSelectedMatch(null)} />
          ) : (
            <motion.div key="list" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>

              {/* Filtry */}
              <div className="flex flex-col gap-4 mb-8">
                <div className="flex flex-col md:flex-row md:items-center md:justify-end gap-4">

                  {/* max 7 dni zgodnie z backendem */}
                  <div className="flex items-center gap-1 bg-zinc-900/50 p-1.5 rounded-2xl border border-white/5">
                    <button onClick={() => setDays(d => Math.max(1, d - 1))}
                      className="p-2 hover:bg-white/5 rounded-xl text-zinc-600 hover:text-white transition-all">
                      <ChevronLeft size={18} />
                    </button>
                    <div className="flex items-center gap-2 px-3 font-bold text-xs text-zinc-300 font-display tracking-widest uppercase whitespace-nowrap">
                      <Calendar size={13} className="text-emerald-500" />
                      {days === 1 ? 'Dziś' : `Dziś + ${days - 1} ${days === 2 ? 'dzień' : days <= 4 ? 'dni' : 'dni'}`}
                    </div>
                    <button onClick={() => setDays(d => Math.min(7, d + 1))}
                      className="p-2 hover:bg-white/5 rounded-xl text-zinc-600 hover:text-white transition-all">
                      <ChevronRight size={18} />
                    </button>
                  </div>
                </div>

                {/* Filtry lig */}
                {presentLabels.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 p-2 bg-zinc-900/30 rounded-2xl border border-white/5">
                    <div className="flex items-center gap-2 px-2 text-zinc-600 border-r border-white/5 mr-1">
                      <Trophy size={13} />
                      <span className="text-[9px] font-bold uppercase tracking-widest">Ligi</span>
                    </div>
                    <button onClick={() => setSelectedLeague(null)}
                      className={cn('px-3 py-1 rounded-lg text-[9px] font-bold uppercase tracking-widest transition-all border',
                        !selectedLeague
                          ? 'bg-emerald-500 text-black border-emerald-500'
                          : 'bg-transparent text-zinc-500 border-white/5 hover:border-white/10 hover:text-zinc-400')}>
                      Wszystkie ({inScope.length})
                    </button>
                    {presentLabels.map(label => {
                      const count = inScope.filter(m => getLabel(m) === label).length;
                      return (
                        <button key={label}
                          onClick={() => setSelectedLeague(selectedLeague === label ? null : label)}
                          className={cn('px-3 py-1 rounded-lg text-[9px] font-bold uppercase tracking-widest transition-all border',
                            selectedLeague === label
                              ? 'bg-emerald-500 text-black border-emerald-500'
                              : 'bg-transparent text-zinc-500 border-white/5 hover:border-white/10 hover:text-zinc-400')}>
                          {label} ({count})
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Pasek postępu preloadu */}
              {preload && (preload.running || (preload.done > 0 && !preload.running)) && (
                <div className={cn(
                  'p-4 rounded-2xl border flex flex-col gap-2',
                  preload.running
                    ? 'bg-amber-500/5 border-amber-500/20'
                    : preload.errors > 0
                    ? 'bg-emerald-500/5 border-emerald-500/20'
                    : 'bg-emerald-500/5 border-emerald-500/20'
                )}>
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      {preload.running
                        ? <RefreshCw size={14} className="text-amber-400 animate-spin" />
                        : <CheckCircle2 size={14} className="text-emerald-400" />
                      }
                      <span className={cn('text-[11px] font-bold uppercase tracking-widest',
                        preload.running ? 'text-amber-400' : 'text-emerald-400')}>
                        {preload.running
                          ? `Ładowanie kursów… ${preload.done} / ${preload.total}`
                          : `Kursy załadowane — ${preload.done} / ${preload.total}${preload.errors > 0 ? ` (${preload.errors} błędów)` : ''}`
                        }
                      </span>
                    </div>
                    <span className="text-[10px] text-zinc-600 font-mono">
                      {preload.total > 0 ? Math.round(preload.done / preload.total * 100) : 0}%
                    </span>
                  </div>
                  {/* Progress bar */}
                  <div className="w-full bg-zinc-800 rounded-full h-1.5 overflow-hidden">
                    <div
                      className={cn('h-full rounded-full transition-all duration-500',
                        preload.running ? 'bg-amber-500' : 'bg-emerald-500')}
                      style={{ width: `${preload.total > 0 ? (preload.done / preload.total * 100) : 0}%` }}
                    />
                  </div>
                  {preload.running && preload.current && (
                    <p className="text-[9px] text-zinc-500 font-mono truncate">{preload.current}</p>
                  )}
                </div>
              )}

              {/* Error */}
              {error && (
                <div className="mb-6 p-4 bg-rose-500/10 border border-rose-500/20 rounded-2xl flex items-center gap-3 text-rose-400">
                  <AlertCircle className="shrink-0" size={18} />
                  <p className="text-sm font-medium flex-1">{error}</p>
                  <button onClick={() => loadMatches()}
                    className="px-4 py-1.5 bg-rose-500 text-white rounded-lg text-[10px] font-bold uppercase tracking-widest hover:bg-rose-600 shrink-0">
                    Ponów
                  </button>
                </div>
              )}

              {/* Loading */}
              {loading ? (
                <div className="flex flex-col items-center justify-center py-32 gap-6">
                  <div className="relative">
                    <div className="w-16 h-16 border-2 border-emerald-500/20 border-t-emerald-500 rounded-full animate-spin" />
                    <div className="absolute inset-0 flex items-center justify-center">
                      <div className="w-8 h-8 bg-emerald-500/10 rounded-full animate-pulse" />
                    </div>
                  </div>
                  <p className="text-[10px] font-bold text-zinc-500 uppercase tracking-[0.4em] animate-pulse">
                    Pobieranie meczów z bukmacherów…
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
                  {filtered.length > 0 ? (
                    filtered.map((m, idx) => (
                      <motion.div key={m.id}
                        initial={{ opacity: 0, y: 16 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: idx * 0.04 }}>
                        <EventCard match={m} onViewDetails={setSelectedMatch} preloadDoneAt={preloadDoneAt} />
                      </motion.div>
                    ))
                  ) : (
                    <div className="col-span-full text-center py-32 bg-zinc-900/20 rounded-3xl border-2 border-dashed border-white/5">
                      <Search size={32} className="text-zinc-700 mx-auto mb-4" />
                      <h3 className="text-lg font-bold text-white uppercase tracking-widest font-display mb-2">
                        Brak meczów
                      </h3>
                      <p className="text-xs text-zinc-500 mb-8 uppercase tracking-widest">
                        Spróbuj zwiększyć zakres dni.
                      </p>
                      <button onClick={() => loadMatches(true)}
                        className="px-8 py-3 bg-emerald-500 text-black rounded-2xl text-[10px] font-bold uppercase tracking-[0.2em] hover:bg-emerald-400 transition-all inline-flex items-center gap-2">
                        <RefreshCw size={14} /> Odśwież
                      </button>
                    </div>
                  )}
                </div>
              )}
            </motion.div>
          )}
        </AnimatePresence>
      </main>
    </div>
  );
}
