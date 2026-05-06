// CanonicalMatch — zwracany przez /api/matches
export interface CanonicalMatch {
  id: string;
  sport: string;
  league: string;
  commenceTime: string;
  homeTeam: string;
  awayTeam: string;
  hintsReady: string[];        // bukmacherzy z zapisanymi hintami
  availableBookmakers: string[];
  quickComparison?: {          // wstępne kursy 1x2 z hints (zero scrapowania)
    '1x2'?: { outcomes: Record<string, OutcomeData> };
    [key: string]: { outcomes: Record<string, OutcomeData> } | undefined;
  };
}

// Outcome — wynik dla jednego zdarzenia od jednego bukmachera
export interface OutcomeData {
  label: string;
  prices: Record<string, number>;   // {bk: price}
  best_bk: string;
  best_price: number;
  worst_bk: string;
  worst_price: number;
  spread_pct: number;
}

// Market — jeden rynek (np. 1X2)
export interface Market {
  name: string;
  outcomes: Record<string, OutcomeData>;  // {outcome_key: OutcomeData}
}

// Comparison — złożone porównanie ze wszystkich bukmacherów
export interface Comparison {
  match_id: string;
  home_team: string;
  away_team: string;
  comparison: Record<string, Market>;    // {market_key: Market}
  bookmakers_loaded: string[];
}

// BookmakerOdds — surowe kursy od jednego bukmachera
export interface BookmakerOdds {
  bookmaker: string;
  markets: Record<string, Record<string, number>>;  // {market_key: {outcome_key: price}}
  cached: boolean;
  error?: string;
}

export type SportCategory = 'soccer';

export const SPORT_LABELS: Record<SportCategory, string> = {
  soccer: 'Piłka Nożna',
};
