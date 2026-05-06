import React, { useEffect, useState } from 'react';
import { CanonicalMatch } from '../types';
import { Clock, Trophy, ChevronRight, TrendingUp } from 'lucide-react';
import { cn } from '../utils';
import { fetchComparison, BK_NAMES } from '../services/api';
import type { OutcomeData } from '../types';

interface EventCardProps {
  match: CanonicalMatch;
  onViewDetails: (match: CanonicalMatch) => void;
  preloadDoneAt?: number;
}

export const EventCard: React.FC<EventCardProps> = ({ match, onViewDetails, preloadDoneAt = 0 }) => {
  const dt = match.commenceTime ? new Date(match.commenceTime) : null;
  const hintsCount = match.hintsReady.length;

  const [preview1x2, setPreview1x2] = useState<Record<string, OutcomeData> | null>(
    match.quickComparison?.['1x2']?.outcomes ?? null
  );

  useEffect(() => {
    // Jeśli mamy quickComparison z discovery — użyj od razu, nie czekaj na fetch
    if (match.quickComparison?.['1x2']?.outcomes && preloadDoneAt === 0) {
      setPreview1x2(match.quickComparison['1x2'].outcomes);
      return;
    }
    let cancelled = false;
    fetchComparison(match.id, { full: false })
      .then(data => {
        if (!cancelled && data.comparison?.['1x2']?.outcomes) {
          setPreview1x2(data.comparison['1x2'].outcomes);
        }
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [match.id, preloadDoneAt]);

  const OUTCOME_COLS = [
    { key: 'home', label: '1' },
    { key: 'draw', label: 'X' },
    { key: 'away', label: '2' },
  ];

  // Największy spread w 1X2 — do oznaczenia karty
  const maxSpread = preview1x2
    ? Math.max(...Object.values(preview1x2).map(o => o.spread_pct))
    : null;

  return (
    <div
      onClick={() => onViewDetails(match)}
      className="bg-zinc-900/40 border border-white/5 rounded-3xl overflow-hidden hover:border-emerald-500/30 transition-all duration-300 group cursor-pointer backdrop-blur-sm"
    >
      {/* Header */}
      <div className="p-4 border-b border-white/5 bg-white/5 flex justify-between items-center">
        <span className="text-[10px] font-bold text-zinc-400 truncate max-w-[160px] uppercase tracking-widest font-display">
          {match.league || 'Brak ligi'}
        </span>
        <div className="flex items-center gap-2">
          {maxSpread !== null && maxSpread >= 2 && (
            <span className={cn(
              'text-[8px] font-black px-1.5 py-0.5 rounded',
              maxSpread >= 5 ? 'bg-emerald-500 text-black' : 'bg-amber-500/20 text-amber-400 border border-amber-500/30'
            )}>
              +{maxSpread.toFixed(1)}%
            </span>
          )}
          {hintsCount > 0 && (
            <span className="text-[8px] font-black text-black bg-emerald-500 px-1.5 py-0.5 rounded">
              {hintsCount} BK
            </span>
          )}
          <div className="flex items-center gap-1 text-zinc-600">
            <Clock size={10} />
            <span className="text-[9px] font-mono font-bold">
              {dt ? dt.toLocaleString('pl-PL',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}) : '—'}
            </span>
          </div>
        </div>
      </div>

      {/* Teams */}
      <div className="p-6 pb-4">
        <div className="flex justify-between items-center mb-5">
          <div className="flex flex-col items-center flex-1 text-center">
            <div className="w-12 h-12 bg-white/5 rounded-2xl flex items-center justify-center mb-3 group-hover:bg-emerald-500 group-hover:text-black transition-all duration-500">
              <Trophy size={20} className="text-zinc-500 group-hover:text-black" />
            </div>
            <span className="text-xs font-black text-white leading-tight line-clamp-2 uppercase tracking-widest font-display">
              {match.homeTeam}
            </span>
          </div>
          <div className="flex flex-col items-center px-4">
            <div className="text-zinc-800 font-black text-2xl italic font-display">VS</div>
          </div>
          <div className="flex flex-col items-center flex-1 text-center">
            <div className="w-12 h-12 bg-white/5 rounded-2xl flex items-center justify-center mb-3 group-hover:bg-emerald-500 group-hover:text-black transition-all duration-500">
              <Trophy size={20} className="text-zinc-500 group-hover:text-black" />
            </div>
            <span className="text-xs font-black text-white leading-tight line-clamp-2 uppercase tracking-widest font-display">
              {match.awayTeam}
            </span>
          </div>
        </div>

        {/* 1X2 preview */}
        {preview1x2 ? (
          <div className="grid grid-cols-3 gap-1 mb-4 rounded-xl overflow-hidden border border-white/5">
            {OUTCOME_COLS.map(({ key, label }) => {
              const o = preview1x2[key];
              if (!o) return (
                <div key={key} className="bg-black/30 py-2 text-center">
                  <div className="text-[9px] font-bold text-zinc-600 mb-0.5">{label}</div>
                  <div className="font-mono text-zinc-700 text-sm font-bold">—</div>
                </div>
              );
              const spreadClass = o.spread_pct >= 5
                ? 'text-emerald-400'
                : o.spread_pct >= 2 ? 'text-amber-400' : 'text-zinc-500';
              return (
                <div key={key} className="bg-black/30 py-2 px-1 text-center">
                  <div className="text-[9px] font-bold text-zinc-500 mb-0.5">{label}</div>
                  <div className="font-mono text-white text-sm font-bold">{o.best_price.toFixed(2)}</div>
                  <div className="text-[8px] text-zinc-600 truncate">{BK_NAMES[o.best_bk] || o.best_bk}</div>
                  {o.spread_pct >= 2 && (
                    <div className={cn('text-[8px] font-bold mt-0.5', spreadClass)}>+{o.spread_pct.toFixed(1)}%</div>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <div className="grid grid-cols-3 gap-1 mb-4 rounded-xl overflow-hidden border border-white/5">
            {OUTCOME_COLS.map(({ key, label }) => (
              <div key={key} className="bg-black/30 py-2 text-center">
                <div className="text-[9px] font-bold text-zinc-600 mb-0.5">{label}</div>
                <div className="font-mono text-zinc-700 text-sm font-bold">—</div>
              </div>
            ))}
          </div>
        )}

        {/* Sources + action */}
        <div className="flex items-center justify-between">
          <div className="flex gap-1 flex-wrap">
            {match.hintsReady.map(bk => (
              <span key={bk} className="text-[8px] font-bold text-zinc-500 bg-white/5 border border-white/5 px-2 py-0.5 rounded uppercase tracking-widest">
                {bk}
              </span>
            ))}
          </div>
          <div className="flex items-center gap-2 px-4 py-2 bg-white text-black rounded-xl text-[9px] font-black uppercase tracking-widest hover:bg-zinc-200 transition-all">
            <TrendingUp size={12} />
            Kursy
            <ChevronRight size={12} />
          </div>
        </div>
      </div>
    </div>
  );
};
