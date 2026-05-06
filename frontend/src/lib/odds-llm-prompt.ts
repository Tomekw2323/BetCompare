/**
 * Structured prompt scaffolding for Claude / OpenAI / etc.
 * Fits an AI-first workflow: feed JSON comparison payloads, get factual summaries — no bets advice.
 *
 * Hint for interviews: combine with structured output (response_format / JSON schema).
 */
export function buildOddsComparisonSystemPrompt(language: 'pl' | 'en'): string {
  if (language === 'pl') {
    return (
      'Jesteś pomocnym asystentem od danych bukmacherskich. Masz dostarczone surowe kursy ze scrapingu. ' +
      'Opisuj tylko fakty (różnice cen, zakres najlepszej oferty po bukmacherach). Nie rekomenduj zakładów, ' +
      'nie doradzaj “co obstawiać”. Formatuj zwięźle.'
    );
  }
  return (
    'You are an odds-data assistant. You receive scraped price tables. Describe factual differences only ' +
    '(best price per outcome, spread across bookmakers). Do not recommend bets.'
  );
}

export function buildOddsComparisonUserPayload(input: {
  home: string;
  away: string;
  league?: string;
  /** JSON.stringify(comparisonPayload) lub skrócone podsumowanie */
  comparisonText: string;
  language?: 'pl' | 'en';
}): string {
  const lang = input.language ?? 'pl';
  const hdr =
    lang === 'pl'
      ? `Mecz: ${input.home} vs ${input.away}${input.league ? ` | ${input.league}` : ''}`
      : `Match: ${input.home} vs ${input.away}${input.league ? ` | ${input.league}` : ''}`;
  return [hdr, '', input.comparisonText].join('\n');
}
