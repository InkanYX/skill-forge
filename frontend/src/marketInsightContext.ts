import type { MarketQuery } from './marketInsightApi';

export function queryMonth(query: MarketQuery): string {
  const args = query.arguments;
  const cycle = args.cycleFilter && typeof args.cycleFilter === 'object' ? args.cycleFilter as Record<string, unknown> : {};
  const value = String(query.provider === 'xiyou' ? cycle.startDate ?? '' : args.currentMonth ?? args.dataMonth ?? '');
  const digits = value.replace(/\D/g, '').slice(0, 6);
  return digits.length === 6 ? digits.slice(0, 4) + '-' + digits.slice(4) : '';
}

export function matchingSearch(queries: MarketQuery[], provider: string, keyword: string, month: string): MarketQuery | undefined {
  return queries.find(q => q.status === 'succeeded' && q.section === 'search' && q.provider === provider &&
    String(q.arguments.keyword ?? q.arguments.query ?? '').trim() === keyword.trim() &&
    (provider !== 'xiyou' || queryMonth(q) === month));
}
