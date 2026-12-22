import { fmt } from './KeywordSeason';

type Row = {
  label: string;
  terms: number;
  selling: number;
  products: number;
  clicks: number;
  purchases: number;
  spend: number;
  cvr: number;
  cpc: number;
  acos: number;
  share: number;
  halo_share: number;
};
export type Insights = {
  points?: number[][];
  hit?: number;
  blocks?: [string, ...number[]][];
  breakdown?: Row[];
  group_count?: number;
  audit?: {
    kind: string;
    rows: number;
    purchases: number;
    spend: number;
    safe_rows: number;
    safe_orders: number;
    safe_spend: number;
  }[];
};

export function InsightPanel({
  data,
  mode,
  select,
}: {
  data: Insights;
  mode: string;
  select: (key: string) => void;
}) {
  const { audit, points, blocks, breakdown } = data;
  if (audit) {
    const total = audit.reduce((n, r) => n + r.rows, 0);
    const all = audit.reduce(
      (s, r) => ({
        kind: 'all',
        rows: total,
        purchases: s.purchases + r.purchases,
        spend: s.spend + r.spend,
        safe_rows: s.safe_rows + r.safe_rows,
        safe_orders: s.safe_orders + r.safe_orders,
        safe_spend: s.safe_spend + r.safe_spend,
      }),
      { kind: 'all', rows: 0, purchases: 0, spend: 0, safe_rows: 0, safe_orders: 0, safe_spend: 0 },
    );
    return (
      <div className="ha-table-wrap">
        <h3>报表覆盖 · 基础筛选范围</h3>
        <p>含无搜索词记录，按顶部店铺、站点、日期、商品和词类型统计。关键词文本与评分条件仅影响下方词表。</p>
        <table>
          <thead>
            <tr>
              {[
                '记录类型',
                '原始行',
                '占比',
                '严格保留行',
                '原始购买',
                '严格购买',
                '购买差额',
                '原始花费',
                '严格花费',
              ].map((x) => (
                <th key={x}>{x}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...audit, all].map((r) => (
              <tr key={r.kind}>
                <td>
                  {
                    (
                      { text: '文字词', asin: 'ASIN', missing: '缺词', all: '全部广告' } as Record<
                        string,
                        string
                      >
                    )[r.kind]
                  }
                </td>
                <td>{fmt(r.rows)}</td>
                <td>{fmt(r.rows / total, true)}</td>
                {[
                  r.safe_rows,
                  r.purchases,
                  r.safe_orders,
                  r.purchases - r.safe_orders,
                  r.spend,
                  r.safe_spend,
                ].map((v, i) => (
                  <td key={i}>{fmt(v)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <p>差额包括重复、包含与待核区间，不能全部视为重复成交。</p>
      </div>
    );
  }
  if (points && blocks)
    return (
      <div className="kw-curve">
        <h3>{data.hit ? `前 ${fmt(data.hit)} 个词贡献了至少 80% 的购买` : '没有可计算的购买贡献'}</h3>
        {data.hit && (
          <svg viewBox="0 0 800 157" aria-label="购买累计贡献曲线">
            <path d="M40 34H780" stroke="#bc8c4b" strokeDasharray="5 4" />
            <text x="0" y="38">
              80%
            </text>
            <polyline
              points={
                '40,138 ' +
                points
                  .map(
                    ([n, p]) =>
                      `${40 + (740 * Math.log1p(n)) / Math.log1p(points[points.length - 1][0])},${138 - 130 * p}`,
                  )
                  .join(' ')
              }
              stroke="#137660"
              strokeWidth="3"
              fill="none"
            />
            <text x="40" y="154">
              词数 · 对数轴
            </text>
            <text x="780" y="154" textAnchor="end">
              {fmt(points[points.length - 1][0])} 词
            </text>
          </svg>
        )}
        <table>
          <thead>
            <tr>
              {['按购买降序累计', '购买占比', '推广销售占比', '综合销售占比', '花费占比'].map((x) => (
                <th key={x}>{x}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {blocks.map(([label, ...row]) => (
              <tr key={label}>
                <td>{label}</td>
                {row.map((v, i) => (
                  <td key={i}>{fmt(v, true)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  if (!breakdown) return null;
  const first = breakdown[0];
  return (
    <div className="ha-table-wrap">
      <h3>
        {mode} · {fmt(data.group_count || 0)} 组
      </h3>
      <p>
        {mode === '词根钻取'
          ? '点选词根或短语逐层缩小范围，同一词可命中多组，占比不相加。'
          : mode === '价格带'
            ? '按推广销售额 ÷ 推广件数估算商品单价，未提供有效件数的商品归入未知。'
            : mode === '商品分布'
              ? '推广 ASIN 按购买量排序。请精确搜索单词查看该词对各商品的依赖。'
              : '规范尺寸写法及位置，保留每条原词。点选分组查看原词。'}
      </p>
      {mode === '商品分布' && first?.share > 0 && (
        <p>
          本页首位 {first.label} · 占购买 {fmt(first.share, true)}{' '}
          {first.share >= 0.8 && first.label !== '未知商品' ? ' · 成交集中在单一商品' : ''}
        </p>
      )}
      <table>
        <thead>
          <tr>
            {[
              mode,
              '词数',
              '成交词',
              '商品数',
              '点击',
              '购买',
              '贡献',
              'CVR',
              'CPC',
              'ACOS',
              '花费',
              '光环占比',
            ].map((x) => (
              <th key={x}>{x}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {breakdown.map((r) => (
            <tr key={r.label}>
              <td>
                {mode === '价格带' || r.label === '未知商品' ? (
                  r.label
                ) : (
                  <button className="ha-term-link" onClick={() => select(r.label)}>
                    {r.label}
                  </button>
                )}
              </td>
              {(
                [
                  'terms',
                  'selling',
                  'products',
                  'clicks',
                  'purchases',
                  'share',
                  'cvr',
                  'cpc',
                  'acos',
                  'spend',
                  'halo_share',
                ] as const
              ).map((k) => (
                <td key={k}>{fmt(r[k], ['share', 'cvr', 'acos', 'halo_share'].includes(k))}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
