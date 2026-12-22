import { useState } from 'react';

export const fmt = (n?: number | null, pct = false) =>
  n == null || !Number.isFinite(n)
    ? '—'
    : pct
      ? (100 * n).toFixed(2) + '%'
      : n.toLocaleString('zh-CN', { maximumFractionDigits: 3 });
type Pair = [number, number];
type Period = {
  start: string;
  end: string;
  days: number;
  partial: boolean;
  previous?: Period;
  previous_dates?: string[];
  rows: Pair;
  risk: Pair;
  clicks: Pair;
  impressions: Pair;
  purchases: Pair;
  sales: Pair;
  spend: Pair;
};
export type Season = {
  annual: Period[];
  periods: Record<string, Period[]>;
  first: string;
  last: string;
  first_order: string[] | null;
  cpc?: number[];
  products?: {
    asin: string;
    clicks: number;
    purchases: number;
    direct: number;
    halo: number;
    sales: number;
    spend: number;
  }[];
};
const ratio = (a: number, b: number) => (b ? a / b : NaN);
const labels = {
  purchases: '购买量',
  clicks: '点击量',
  impressions: '展示量',
  sales: '销售额',
  spend: '花费',
  cvr: 'CVR',
  cpc: 'CPC',
  acos: 'ACOS',
};
type Metric = keyof typeof labels;
function metric(p: Period, k: Metric) {
  if (k === 'cpc') return ratio(p.spend[0], p.clicks[0]);
  if (k === 'cvr') return ratio(p.purchases[0], p.clicks[0]);
  if (k === 'acos') return ratio(p.spend[0], p.sales[0]);
  return p[k][0];
}
function text(p: Period, k: Metric) {
  if (!p.rows[1]) return '—';
  if (k === 'cpc' || k === 'cvr' || k === 'acos') return fmt(metric(p, k), k !== 'cpc');
  const [a, b] = p[k];
  return Math.abs(a - b) < 0.00001 ? fmt(a) : `${fmt(a)}–${fmt(b)}`;
}
const reliable = (p: Period) =>
  !p.partial &&
  !!p.rows[0] &&
  !p.risk[1] &&
  p.rows[0] >= 0.75 * p.rows[1] &&
  p.purchases[0] >= 0.75 * p.purchases[1];
const month = (p: Period) => +p.start.slice(5, 7);
const daily = (p: Period, k: 'purchases' | 'clicks' | 'impressions' | 'spend', side = 0) => p[k][side] / p.days;
function phases(list: Period[]) {
  const valid = list.filter(reliable),
    best = Math.max(0, ...valid.map((p) => daily(p, 'purchases')));
  const peak = valid.filter((p) => best && daily(p, 'purchases') >= 0.8 * best && p.purchases[0] >= 3);
  const low = valid.filter((p) => best && daily(p, 'purchases', 1) <= 0.25 * best);
  let up: Period | undefined,
    down: Period | undefined,
    why = '证据不足';
  for (let i = 1; i < list.length; i++) {
    const p = list[i],
      b = list[i - 1];
    if (!reliable(p) || !reliable(b)) continue;
    const orders = daily(p, 'purchases'),
      prev = daily(b, 'purchases', 1);
    if (!up && orders > prev * 1.25 && p.purchases[0] >= 3 && (!peak.length || p.start <= peak[0].start)) {
      const traffic =
        daily(p, 'impressions') > daily(b, 'impressions', 1) || daily(p, 'clicks') > daily(b, 'clicks', 1);
      const paid = prev > 0 && daily(p, 'spend') * prev > orders * daily(b, 'spend', 1);
      up = p;
      why = paid
        ? '投入增长更快'
        : metric(p, 'cvr') > metric(b, 'cvr')
          ? '转化效率提高'
          : traffic
            ? '广告流量增长'
            : '成交增加，原因待核';
    }
    if (
      !down &&
      peak.length &&
      p.start > peak[peak.length - 1].start &&
      daily(p, 'purchases', 1) < 0.75 * daily(b, 'purchases')
    )
      down = p;
  }
  return { up, down, peak, low, why, valid: valid.length };
}
const actions = [
  '资料不足 · 补充样本',
  '准备 · 核库存和页面',
  '测试 · 验证成交词',
  '起量 · 看转化与成本',
  '放量 · 分步调预算',
  '旺季 · 维护核心词',
  '回落 · 收紧低效花费',
  '淡季 · 留盈利词',
];
export default function KeywordSeason({ data, select }: { data: Season; select: (asin: string) => void }) {
  const [cycle, setCycle] = useState('month'),
    [key, setKey] = useState<Metric>('purchases'),
    [current, setCurrent] = useState('');
  if (!data.first) return <p>暂无可归期数据。</p>;
  const points = data.periods[cycle],
    span = cycle === 'month' ? 1 : cycle === 'opsHalf' ? 6 : 3;
  const max = Math.max(0.0001, ...points.map((p) => metric(p, key) || 0));
  const seasons = data.annual.map((y) =>
    phases(data.periods.month.filter((p) => p.start.slice(0, 4) === y.start.slice(0, 4))),
  );
  const votes = Array.from({ length: 12 }, () => Array(8).fill(0));
  for (const s of seasons) {
    if (s.up) for (let i = -2; i <= 1; i++) votes[(month(s.up) + 11 + i) % 12][i + 3]++;
    if (s.down) votes[month(s.down) - 1][6]++;
    for (const p of s.peak) votes[month(p) - 1][5]++;
    for (const p of s.low) votes[month(p) - 1][7]++;
  }
  const best = data.periods.month
    .filter((p) => reliable(p) && p.purchases[0])
    .sort((a, b) => daily(b, 'purchases') - daily(a, 'purchases'))[0];
  const deltas = data.annual.map((y) => {
    const b = y.previous;
    if (!b || !b.rows[1] || !y.rows[1]) return '—';
    return y.purchases[0] > b.purchases[1] ? '增长' : y.purchases[1] < b.purchases[0] ? '下降' : '持平或未定';
  });
  const recent=data.annual.at(-1);
  const changes=(['cpc','cvr','acos'] as Metric[]).map(k=>{
    if(!recent?.previous)return '';
    const now=metric(recent,k),before=metric(recent.previous,k);
    if(!Number.isFinite(now)||!Number.isFinite(before))return '';
    return `${labels[k]} ${now===before?'持平':now>before?'上升':'下降'} ${fmt(Math.abs(now-before)*(k==='cpc'?1:100))}${k==='cpc'?'':' 个百分点'}`;
  }).filter(Boolean);
  return (
    <div className="kw-season">
      <div className="hop-summary">
        <b>首次记录 {data.first}</b>
        <span>首次成交 {data.first_order?.join(' 至 ') || '未观察到'}</span>
        <span>日均购买下限最高的可靠月 {best?.start.slice(0, 7) || '—'}</span>
        <span>截至 {data.last}</span>
      </div>
      {changes.length>0&&<p>最近一期与上年同期相比，购买量{deltas.at(-1)}。完整归期样本中，{changes.join('，')}。请结合广告投入、产品和售价变化复核。</p>}
      {data.cpc && (
        <>
          <div className="kw-line">
            <strong>点击加权 CPC</strong>
            {['P25', 'P50', 'P75', 'P90'].map((v, i) => (
              <span key={v}>
                {v} <b>{fmt(data.cpc?.[i])}</b>
              </span>
            ))}
            <label>
              当前 CPC{' '}
              <input type="number" min="0" value={current} onChange={(e) => setCurrent(e.target.value)} />
            </label>
            {current && data.cpc.length > 0 && (
              <b>
                {+current > data.cpc[2]
                  ? '高于历史 P75，复核转化成本'
                  : +current < data.cpc[0]
                    ? '低于历史 P25'
                    : '处于历史 P25–P75'}
              </b>
            )}
          </div>
          <small>按筛选范围内各报表区间平均 CPC 计算，可在上方限定年份、季节、站点与商品。</small>
        </>
      )}
      <div className="ha-table-wrap">
        <table>
          <thead>
            <tr>
              {[
                '年度 / 截止日',
                '点击',
                '购买',
                '销售额',
                'CPC',
                'CVR',
                'ACOS',
                '上年同期购买',
                '同比',
                '起量',
                '高峰',
                '回落',
                '淡季',
                '判断 / 可信度',
              ].map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.annual.map((p, i) => {
              const s = seasons[i];
              return (
                <tr key={p.start}>
                  <td>{p.partial ? p.start + ' 至 ' + p.end : p.start.slice(0, 4)}</td>
                  {(['clicks', 'purchases', 'sales', 'cpc', 'cvr', 'acos'] as Metric[]).map((k) => (
                    <td key={k}>{text(p, k)}</td>
                  ))}
                  <td title={p.previous_dates?.join(' 至 ')}>
                    {p.previous ? text(p.previous, 'purchases') : '—'}
                  </td>
                  <td>{deltas[i]}</td>
                  <td>{s.up ? month(s.up) + '月' : '—'}</td>
                  <td>{s.peak.map(month).join('、') || '—'}</td>
                  <td>{s.down ? month(s.down) + '月' : '—'}</td>
                  <td>{s.low.map(month).join('、') || '—'}</td>
                  <td>
                    {s.why} /{' '}
                    {s.up && s.valid >= 9 && votes[month(s.up) - 1][3] >= 2
                      ? '高'
                      : s.up && s.valid >= 5
                        ? '中'
                        : '低'}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="kw-line">
        <strong>多年同期热力图</strong>
        <select aria-label="热力周期" value={cycle} onChange={(e) => setCycle(e.target.value)}>
          <option value="month">自然月</option>
          <option value="opsQuarter">运营季度</option>
          <option value="opsHalf">运营半年</option>
        </select>
        <select aria-label="热力指标" value={key} onChange={(e) => setKey(e.target.value as Metric)}>
          {Object.entries(labels).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <small>深色表示数值高，斜纹表示部分周期、归期不足或有待核行。比率只用完整归期记录。</small>
      </div>
      <div className="kw-grid" style={{ gridTemplateColumns: `56px repeat(${12 / span},minmax(66px,1fr))` }}>
        <b>年份</b>
        {Array.from({ length: 12 / span }, (_, i) => (
          <b key={i}>{span === 1 ? i + 1 + '月' : 2 + i * span + '月起'}</b>
        ))}
        {Array.from(
          new Set(points.map((p) => +p.start.slice(0, 4) - (span > 1 && month(p) === 1 ? 1 : 0))),
        ).map((y) => (
          <div style={{ display: 'contents' }} key={y}>
            <b>{y}</b>
            {Array.from({ length: 12 / span }, (_, i) => {
              const p = points.find(
                (p) =>
                  +p.start.slice(0, 4) === y + (span > 1 && month(p) === 1 ? 1 : 0) &&
                  Math.floor(((month(p) + (span === 1 ? 11 : 10)) % 12) / span) === i,
              );
              const v = p ? metric(p, key) : NaN;
              return (
                <span
                  key={i}
                  className={p && !reliable(p) ? 'uncertain' : ''}
                  style={{
                    backgroundColor:
                      Number.isFinite(v) && p?.rows[1]
                        ? `rgba(20,146,111,${0.06 + (0.58 * v) / max})`
                        : '#edf0ef',
                  }}
                  title={
                    p
                      ? [
                          p.start + ' 至 ' + p.end,
                          ...Object.entries(labels).map(([k, v]) => v + ' ' + text(p, k as Metric)),
                        ].join('\n')
                      : '无记录'
                  }
                >
                  {p ? text(p, key) : '—'}
                </span>
              );
            })}
          </div>
        ))}
      </div>
      <h3>运营日历 · 至少两个年度支持</h3>
      <div className="kw-months">
        {votes.map((v, i) => {
          const n = Math.max(...v),
            j = n < 2 ? 0 : [5, 3, 6, 4, 2, 1, 7].find((k) => v[k] === n) || 0;
          return (
            <div key={i}>
              <b>{i + 1} 月</b>
              <br />
              {actions[j]}
              {j > 0 && `（${n} 年）`}
            </div>
          );
        })}
      </div>
      <small>
        只比较相邻完整月，归期行与购买覆盖均至少 75%。日均购买下限超过前月上限 25% 且至少 3
        单才判断起量。高峰取峰值的 80% 以上，回落需下降超过 25%。广告变化不能证明自然需求变化。
      </small>
      {!!data.products?.length && (
        <>
          <h3>关联推广 ASIN · 按购买量前 10</h3>
          <div className="ha-table-wrap">
            <table>
              <thead>
                <tr>
                  {['推广 ASIN', '点击', '购买', '推广销售', '光环销售', '光环占比', '推广 ACOS'].map((k) => (
                    <th key={k}>{k}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.products.map((r) => (
                  <tr key={r.asin}>
                    <td>
                      <button disabled={!r.asin} onClick={() => select(r.asin)}>
                        {r.asin || '未标注'}
                      </button>
                    </td>
                    <td>{fmt(r.clicks)}</td>
                    <td>{fmt(r.purchases)}</td>
                    <td>{fmt(r.direct)}</td>
                    <td>{fmt(r.halo)}</td>
                    <td>{fmt(r.halo == null ? null : r.halo / r.sales, true)}</td>
                    <td>{fmt(r.spend / r.direct, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
