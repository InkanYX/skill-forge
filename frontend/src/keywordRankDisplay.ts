// The source supplies ordinal ranks, not Amazon search-page coordinates.
export function rankPosition(rank: number | null | undefined, perPage = 48) {
  if (rank == null || !Number.isSafeInteger(rank) || rank < 1 || !Number.isSafeInteger(perPage) || perPage < 1) return '—';
  return `P${Math.floor((rank - 1) / perPage) + 1}-${(rank - 1) % perPage + 1}`;
}

export function rankTime(value: string | number | null | undefined): string {
  if (value == null || value === '') return '未提供';
  // Preserve timezone-free source values instead of assuming the viewer's timezone.
  if (typeof value === 'string' && !/^\d{10}(?:\d{3})?$/.test(value) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(value)) return value + '（来源未注明时区）';
  const numeric = typeof value === 'number' || /^\d{10}(?:\d{3})?$/.test(String(value)) ? Number(value) : null;
  const date = new Date(numeric == null ? value : numeric < 1e12 ? numeric * 1000 : numeric);
  return Number.isNaN(date.getTime()) ? '时间格式无法识别' : date.toLocaleString('zh-CN', {timeZone: 'Asia/Shanghai', hour12: false}) + '（北京时间）';
}
