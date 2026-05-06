import React, { useEffect, useState, useCallback } from 'react';
import { CanonicalMatch, BookmakerOdds } from '../types';
import {
  fetchBookmakerOdds,
  refreshBookmaker,
  BK_NAMES,
  BOOKMAKERS,
  fetchBookmakersFromApi,
  mergeBookmakerOrder,
} from '../services/api';
import { ChevronLeft, Trophy, RefreshCw, AlertCircle, Loader2 } from 'lucide-react';
import { cn } from '../utils';
import { SPORT_LABELS } from '../types';

interface MatchDetailsProps {
  match: CanonicalMatch;
  onBack: () => void;
}

type BkStatus = 'idle' | 'loading' | 'done' | 'error';
type BkState = { status: BkStatus; odds: BookmakerOdds | null; error?: string };

export const MatchDetails: React.FC<MatchDetailsProps> = ({ match, onBack }) => {
  const [bkOrder, setBkOrder] = useState<string[]>(() =>
    mergeBookmakerOrder([...BOOKMAKERS], match),
  );
  const [bkDisplayNames, setBkDisplayNames] = useState<Record<string, string>>(() => ({ ...BK_NAMES }));
  const [bkStates, setBkStates] = useState<Record<string, BkState>>({});

  const nameFor = (bk: string) => bkDisplayNames[bk] || BK_NAMES[bk] || bk;

  useEffect(() => {
    let cancelled = false;
    fetchBookmakersFromApi().then(({ order, names }) => {
      if (cancelled) return;
      setBkOrder(mergeBookmakerOrder(order, match));
      setBkDisplayNames(prev => ({ ...BK_NAMES, ...prev, ...names }));
    });
    return () => {
      cancelled = true;
    };
  }, [match.id]);

  const loadBookmaker = useCallback(async (bk: string) => {
    setBkStates(prev => ({ ...prev, [bk]: { ...prev[bk], status: 'loading' } }));
    try {
      const odds = await fetchBookmakerOdds(match.id, bk);
      setBkStates(prev => ({ ...prev, [bk]: { status: 'done', odds } }));
    } catch (e: any) {
      setBkStates(prev => ({ ...prev, [bk]: { status: 'error', odds: null, error: e.message } }));
    }
  }, [match.id]);

  useEffect(() => {
    const init: Record<string, BkState> = {};
    for (const bk of bkOrder) {
      init[bk] = { status: 'idle', odds: null };
    }
    setBkStates(init);
    bkOrder.forEach(bk => loadBookmaker(bk));
  }, [match.id, bkOrder, loadBookmaker]);

  const handleRefresh = async (bk: string) => {
    await refreshBookmaker(match.id, bk);
    await loadBookmaker(bk);
  };

  const allMarkets = React.useMemo(() => {
    const unified: Record<string, Record<string, Record<string, number>>> = {};
    for (const bk of bkOrder) {
      const st = bkStates[bk];
      if (!st || st.status !== 'done' || !st.odds?.markets) continue;
      for (const [mk, outs] of Object.entries(st.odds.markets)) {
        for (const [ok, price] of Object.entries(outs)) {
          if (!unified[mk]) unified[mk] = {};
          if (!unified[mk][ok]) unified[mk][ok] = {};
          unified[mk][ok][bk] = price as number;
        }
      }
    }
    return unified;
  }, [bkStates, bkOrder]);

  const loadedBks = bkOrder.filter(bk => bkStates[bk]?.status === 'done' && bkStates[bk].odds?.markets && Object.keys(bkStates[bk].odds!.markets).length > 0);
  const loadingBks = bkOrder.filter(bk => bkStates[bk]?.status === 'loading');

  // FIX #8: poprawna mapa kluczy outcome — 'yes'/'no' zamiast 'btts_yes'/'btts_no'
  const HTFT_OUTCOME_LABELS: Record<string, string> = {
    htft_11: '1 / 1',
    htft_1x: '1 / X',
    htft_12: '1 / 2',
    htft_x1: 'X / 1',
    htft_xx: 'X / X',
    htft_x2: 'X / 2',
    htft_21: '2 / 1',
    htft_2x: '2 / X',
    htft_22: '2 / 2',
  };

  const outcomeLabelMap: Record<string, string> = {
    home:   '1 (Gosp.)',
    draw:   'X (Remis)',
    away:   '2 (Goście)',
    yes:    'Tak',
    no:     'Nie',
    dc_1x:  '1X',
    dc_12:  '12',
    dc_x2:  'X2',
    ...HTFT_OUTCOME_LABELS,
  };

  const OUTCOME_ORDER: Record<string, string[]> = {
    '1x2':    ['home', 'draw', 'away'],
    'dnb':    ['home', 'away'],
    'qualify': ['home', 'away'],
    'ht_1x2': ['home', 'draw', 'away'],
    'ht_ft':  ['htft_11', 'htft_1x', 'htft_12', 'htft_x1', 'htft_xx', 'htft_x2', 'htft_21', 'htft_2x', 'htft_22'],
    'dc':     ['dc_1x', 'dc_12', 'dc_x2'],
    'btts':   ['yes', 'no'],
    'ml':     ['home', 'away'],
    'win_both_halves_home': ['yes', 'no'],
    'win_both_halves_away': ['yes', 'no'],
    'win_either_half_home': ['yes', 'no'],
    'win_either_half_away': ['yes', 'no'],
  };

  const sortOutcomes = (entries: [string, Record<string, number>][], mk: string) => {
    const order = OUTCOME_ORDER[mk];
    if (!order) return entries;
    const ordered = order.map(ok => entries.find(([k]) => k === ok)).filter(Boolean) as [string, Record<string, number>][];
    const rest = entries.filter(([k]) => !order.includes(k));
    return [...ordered, ...rest];
  };

  const renderMarketTable = (marketKey: string, marketName: string, outcomes: Record<string, Record<string, number>>) => {
    const outcomeEntries = sortOutcomes(Object.entries(outcomes), marketKey);
    if (outcomeEntries.length === 0) return null;

    return (
      <div key={marketKey} className="bg-zinc-900/40 rounded-2xl border border-white/5 overflow-hidden mb-6">
        <div className="px-6 py-4 bg-black/40 border-b border-white/5">
          <h3 className="font-display font-bold text-white uppercase tracking-widest text-sm">{marketName}</h3>
        </div>
        <div className="p-4 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {outcomeEntries.map(([outcomeKey, bkPrices]) => {
            const validEntries = Object.entries(bkPrices)
              .filter(([, v]) => typeof v === 'number' && v > 1)
              .sort((a, b) => b[1] - a[1]);
            if (!validEntries.length) return null;

            const [bestBk, bestPrice] = validEntries[0];
            const [worstBk, worstPrice] = validEntries[validEntries.length - 1];
            const spread = validEntries.length > 1 ? ((bestPrice - worstPrice) / worstPrice * 100) : 0;
            const spreadClass = spread >= 5 ? 'text-emerald-400' : spread >= 2 ? 'text-amber-400' : 'text-zinc-600';

            // FIX #8: użyj poprawnej mapy, fallback dla ou_XX
            const label = outcomeLabelMap[outcomeKey]
              || (outcomeKey.startsWith('gr_') ? outcomeKey.slice(3).replace(/_/g, '–') : '')
              || outcomeKey.replace(/^over$/, 'Powyżej').replace(/^under$/, 'Poniżej')
              || outcomeKey;

            return (
              <div key={outcomeKey} className="bg-black/20 rounded-xl p-4 border border-white/5">
                <div className="text-[10px] font-black text-zinc-500 uppercase tracking-widest mb-3 text-center">{label}</div>
                <div className="flex justify-between items-center mb-3">
                  <div>
                    <div className="text-[8px] font-bold text-emerald-500 uppercase">Najwyższy</div>
                    <div className="font-mono font-bold text-emerald-400 text-xl">{bestPrice.toFixed(2)}</div>
                    <div className="text-[9px] text-zinc-400 truncate max-w-[80px]">{nameFor(bestBk)}</div>
                  </div>
                  {validEntries.length > 1 && (
                    <>
                      <div className={cn("text-xs font-bold text-center", spreadClass)}>+{spread.toFixed(1)}%</div>
                      <div className="text-right">
                        <div className="text-[8px] font-bold text-rose-400 uppercase">Najniższy</div>
                        <div className="font-mono text-rose-400 text-xl">{worstPrice.toFixed(2)}</div>
                        <div className="text-[9px] text-zinc-400 truncate max-w-[80px]">{nameFor(worstBk)}</div>
                      </div>
                    </>
                  )}
                </div>
                <div className="space-y-1 border-t border-white/5 pt-2">
                  {bkOrder.map((bk) => {
                    const raw = bkPrices[bk];
                    const price = typeof raw === 'number' && raw > 1 ? raw : null;
                    return (
                    <div key={bk} className={cn(
                      "flex items-center justify-between px-2 py-1 rounded-lg",
                      price && bk === bestBk ? "bg-emerald-500/10 border border-emerald-500/20" : "bg-black/20"
                    )}>
                      <span className="text-[10px] font-bold text-zinc-400">{nameFor(bk)}</span>
                      <span className={cn("font-mono text-sm font-bold", price && bk === bestBk ? "text-emerald-400" : "text-zinc-300")}>
                        {price ? price.toFixed(2) : '—'}
                      </span>
                    </div>
                  )})}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    );
  };

  const MARKET_ORDER = [
    '1x2', 'dnb', 'dc', 'btts', 'qualify',
    'ht_1x2', 'ht_ft', 'goal_range',
    'ml', 'hcp', 'pts_ou',
    'ou_05', 'ou_15', 'ou_25', 'ou_35', 'ou_45',
  ];
  const MARKET_NAMES: Record<string,string> = {
    '1x2':'Wynik meczu (1X2)', 'btts':'Obie drużyny strzelą (BTTS)',
    'dc':'Podwójna szansa', 'dnb':'Zakład bez remisu', 'qualify':'Awans',
    'ht_1x2':'Wynik do przerwy', 'ht_ft':'1. połowa / mecz', 'goal_range':'Przedział liczby goli',
    'ou_05':'Liczba goli (powyżej/poniżej 0,5)', 'ou_15':'Liczba goli (powyżej/poniżej 1,5)',
    'ou_25':'Liczba goli (powyżej/poniżej 2,5)', 'ou_35':'Liczba goli (powyżej/poniżej 3,5)', 'ou_45':'Liczba goli (powyżej/poniżej 4,5)',
    'ml':'Zwycięzca meczu', 'pts_ou':'Liczba punktów (powyżej/poniżej)', 'hcp':'Handicap',
  };

  const thresholdLabel = (raw: string) => (raw.length >= 2 ? `${raw.slice(0, -1)},${raw.slice(-1)}` : raw);

  const getMarketName = (mk: string): string => {
    if (MARKET_NAMES[mk]) return MARKET_NAMES[mk];
    if (mk.startsWith('pts_ou_')) return `Liczba punktów (powyżej/poniżej ${thresholdLabel(mk.replace('pts_ou_', ''))})`;
    if (mk.startsWith('hcp_')) {
      const raw = mk.replace('hcp_', '').replace(/m/g, '-');
      return `Handicap (${thresholdLabel(raw)})`;
    }
    if (mk.startsWith('ou_')) return `Liczba goli (powyżej/poniżej ${thresholdLabel(mk.slice(3))})`;
    if (mk.startsWith('team_ou_home_')) return `Gole gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(13))})`;
    if (mk.startsWith('team_ou_away_')) return `Gole gościa (powyżej/poniżej ${thresholdLabel(mk.slice(13))})`;
    if (mk.startsWith('corners_ou_')) return `Rzuty rożne (powyżej/poniżej ${thresholdLabel(mk.slice(11))})`;
    if (mk.startsWith('team_corners_ou_home_')) return `Rożne gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(23))})`;
    if (mk.startsWith('team_corners_ou_away_')) return `Rożne gościa (powyżej/poniżej ${thresholdLabel(mk.slice(23))})`;
    if (mk.startsWith('cards_ou_')) return `Kartki (powyżej/poniżej ${thresholdLabel(mk.slice(9))})`;
    if (mk.startsWith('team_cards_ou_home_')) return `Kartki gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(21))})`;
    if (mk.startsWith('team_cards_ou_away_')) return `Kartki gościa (powyżej/poniżej ${thresholdLabel(mk.slice(21))})`;
    if (mk.startsWith('shots_on_target_ou_')) return `Strzały celne (powyżej/poniżej ${thresholdLabel(mk.slice(19))})`;
    if (mk.startsWith('team_shots_on_target_ou_home_')) return `Celne gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(29))})`;
    if (mk.startsWith('team_shots_on_target_ou_away_')) return `Celne gościa (powyżej/poniżej ${thresholdLabel(mk.slice(29))})`;
    if (mk.startsWith('shots_ou_')) return `Strzały (powyżej/poniżej ${thresholdLabel(mk.slice(8))})`;
    if (mk.startsWith('team_shots_ou_home_')) return `Strzały gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(20))})`;
    if (mk.startsWith('team_shots_ou_away_')) return `Strzały gościa (powyżej/poniżej ${thresholdLabel(mk.slice(20))})`;
    if (mk.startsWith('fouls_ou_')) return `Faule (powyżej/poniżej ${thresholdLabel(mk.slice(8))})`;
    if (mk.startsWith('team_fouls_ou_home_')) return `Faule gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(20))})`;
    if (mk.startsWith('team_fouls_ou_away_')) return `Faule gościa (powyżej/poniżej ${thresholdLabel(mk.slice(20))})`;
    if (mk.startsWith('offsides_ou_')) return `Spalone (powyżej/poniżej ${thresholdLabel(mk.slice(12))})`;
    if (mk.startsWith('team_offsides_ou_home_')) return `Spalone gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(24))})`;
    if (mk.startsWith('team_offsides_ou_away_')) return `Spalone gościa (powyżej/poniżej ${thresholdLabel(mk.slice(24))})`;
    if (mk.startsWith('tackles_ou_')) return `Odbiory (powyżej/poniżej ${thresholdLabel(mk.slice(11))})`;
    if (mk.startsWith('team_tackles_ou_home_')) return `Odbiory gospodarza (powyżej/poniżej ${thresholdLabel(mk.slice(23))})`;
    if (mk.startsWith('team_tackles_ou_away_')) return `Odbiory gościa (powyżej/poniżej ${thresholdLabel(mk.slice(23))})`;
    if (mk.startsWith('win_both_halves_home')) return 'Wygra obie połowy (gosp.)';
    if (mk.startsWith('win_both_halves_away')) return 'Wygra obie połowy (gość)';
    if (mk.startsWith('win_either_half_home')) return 'Wygra min. jedną połowę (gosp.)';
    if (mk.startsWith('win_either_half_away')) return 'Wygra min. jedną połowę (gość)';
    return mk.replace(/^player_/, '').replace(/_/g, ' ');
  };

  const sortedMarkets = [
    ...MARKET_ORDER.filter((k, i, arr) => k in allMarkets && arr.indexOf(k) === i),
    ...Object.keys(allMarkets)
      .filter(k => !MARKET_ORDER.includes(k))
      .sort((a, b) => {
        const getThreshold = (s: string) => {
          const m = s.match(/(\d+)$/);
          return m ? parseInt(m[1], 10) : 0;
        };
        const ouLike = (x: string) =>
          /^(ou_|team_ou_|corners_ou_|team_corners_ou_|cards_ou_|team_cards_ou_|shots_|fouls_|offsides_|tackles_)/.test(x);
        if (ouLike(a) && ouLike(b)) return getThreshold(a) - getThreshold(b);
        if (a.startsWith('pts_ou') && b.startsWith('pts_ou')) return getThreshold(a) - getThreshold(b);
        if (a.startsWith('hcp') && b.startsWith('hcp')) return getThreshold(a) - getThreshold(b);
        if (a.startsWith('pts_ou')) return -1;
        if (b.startsWith('pts_ou')) return 1;
        return a.localeCompare(b);
      }),
  ];

  // FIX #4: sport z danych meczu, nie hardkodowany
  const sportLabel = SPORT_LABELS[match.sport as keyof typeof SPORT_LABELS] || match.sport;

  return (
    <div className="animate-in fade-in slide-in-from-bottom-4 duration-500">
      <button onClick={onBack} className="flex items-center gap-2 text-zinc-400 hover:text-white mb-8 transition-colors group">
        <div className="w-8 h-8 rounded-full bg-zinc-900 border border-white/10 flex items-center justify-center group-hover:border-white/30 transition-all">
          <ChevronLeft size={18} />
        </div>
        <span className="text-xs font-bold uppercase tracking-widest">Powrót do listy</span>
      </button>

      {/* Match header */}
      <div className="bg-zinc-900/60 rounded-3xl p-8 mb-8 relative overflow-hidden border border-white/5">
        <div className="absolute top-0 right-0 p-8 opacity-5"><Trophy size={120} /></div>
        <div className="relative z-10">
          <div className="flex items-center gap-3 mb-6">
            {/* FIX #4: dynamiczny sport */}
            <span className="px-3 py-1 bg-zinc-800 text-zinc-300 text-[10px] font-black uppercase tracking-widest rounded-full border border-white/5">
              {sportLabel}
            </span>
            <span className="text-zinc-500 text-xs font-bold uppercase tracking-widest">{match.league}</span>
          </div>
          <div className="flex flex-col md:flex-row items-center justify-between gap-8">
            <div className="flex flex-col items-center flex-1 text-center">
              <div className="w-16 h-16 bg-emerald-500/10 rounded-full flex items-center justify-center mb-4 border border-emerald-500/20">
                <Trophy size={32} className="text-emerald-500" />
              </div>
              <h2 className="text-2xl md:text-3xl font-display font-black tracking-tight">{match.homeTeam}</h2>
            </div>
            <div className="flex flex-col items-center">
              <div className="text-emerald-500/30 font-display font-light text-5xl italic mb-2">vs</div>
              <div className="px-4 py-1.5 bg-black/40 rounded-lg border border-white/10 text-xs font-mono text-zinc-500">
                {match.commenceTime ? new Date(match.commenceTime).toLocaleString('pl-PL',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'}) : '—'}
              </div>
            </div>
            <div className="flex flex-col items-center flex-1 text-center">
              <div className="w-16 h-16 bg-emerald-500/10 rounded-full flex items-center justify-center mb-4 border border-emerald-500/20">
                <Trophy size={32} className="text-emerald-500" />
              </div>
              <h2 className="text-2xl md:text-3xl font-display font-black tracking-tight">{match.awayTeam}</h2>
            </div>
          </div>
        </div>
      </div>

      {/* Bookmaker status bar */}
      <div className="flex flex-wrap gap-2 mb-6">
        {bkOrder.map(bk => {
          const st = bkStates[bk] || { status: 'idle' as const, odds: null };
          return (
            <div key={bk} className={cn(
              "flex items-center gap-2 px-3 py-2 rounded-xl border text-[10px] font-bold uppercase tracking-widest",
              st.status === 'loading' ? "border-amber-500/30 bg-amber-500/10 text-amber-400" :
              st.status === 'done' && st.odds && Object.keys(st.odds.markets).length > 0 ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-400" :
              st.status === 'error' ? "border-rose-500/30 bg-rose-500/10 text-rose-400" :
              "border-white/5 bg-white/5 text-zinc-500"
            )}>
              {st.status === 'loading' && <Loader2 size={12} className="animate-spin" />}
              {st.status === 'done' && st.odds && Object.keys(st.odds.markets).length > 0 && <div className="w-1.5 h-1.5 rounded-full bg-emerald-500" />}
              {st.status === 'error' && <AlertCircle size={12} />}
              {nameFor(bk)}
              {st.status === 'done' && st.odds && (
                <span className="text-zinc-600 font-normal">({Object.keys(st.odds.markets).length} rynków)</span>
              )}
              {(st.status === 'done' || st.status === 'error') && (
                <button onClick={() => handleRefresh(bk)} className="ml-1 hover:text-white transition-colors" title="Odśwież">
                  <RefreshCw size={10} />
                </button>
              )}
            </div>
          );
        })}
        {loadingBks.length > 0 && (
          <div className="text-[10px] text-zinc-600 uppercase tracking-widest flex items-center gap-1 ml-2">
            <Loader2 size={10} className="animate-spin" /> Ładowanie kursów...
          </div>
        )}
      </div>

      {/* Markets */}
      {sortedMarkets.length > 0 ? (
        <div>
          {sortedMarkets.map(mk =>
            renderMarketTable(mk, getMarketName(mk), allMarkets[mk])
          )}
        </div>
      ) : loadingBks.length > 0 ? (
        <div className="flex flex-col items-center justify-center py-24 gap-4">
          <div className="w-12 h-12 border-2 border-emerald-500/20 border-t-emerald-500 rounded-full animate-spin" />
          <p className="text-[10px] font-bold text-zinc-500 uppercase tracking-widest animate-pulse">Pobieranie kursów...</p>
        </div>
      ) : (
        <div className="text-center py-20 bg-zinc-900/20 rounded-3xl border-2 border-dashed border-white/5">
          <AlertCircle size={32} className="text-zinc-700 mx-auto mb-4" />
          <p className="text-sm text-zinc-500 uppercase tracking-widest">Brak kursów dla tego meczu</p>
          <div className="flex justify-center gap-2 mt-6">
            {bkOrder.map(bk => (
              <button key={bk} onClick={() => handleRefresh(bk)}
                className="px-3 py-2 bg-zinc-900 border border-white/10 text-zinc-400 rounded-xl text-[10px] font-bold uppercase tracking-widest hover:text-white hover:border-emerald-500/30 transition-all">
                {nameFor(bk)}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
