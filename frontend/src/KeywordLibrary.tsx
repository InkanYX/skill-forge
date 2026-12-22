import { useEffect, useState, useRef } from 'react';
import { apiFetch } from './apiFetch';
import type { Props } from './HistoricalOperations';
import KeywordSeason, { fmt, type Season } from './KeywordSeason';
import './keyword-library.css';
import { InsightPanel, type Insights } from './KeywordInsights';
import { WordShelves, type Shelf } from './WordShelves';

const tabs = {
  library: '选词与收藏',
  manage: '词库管理',
  depth: '深度分析',
  scatter: '流量四象限',
  halo: '光环成交',
  attributes: '需求属性',
  combinations: '规格组合',
  calendar: '运营日历',
  launch: '新品推广',
  profit: '盈亏反查',
  compare: '当前对比',
  backtest: '策略回测',
};
type Tab = keyof typeof tabs;
const sections: Record<string, Tab[]> = {
  选词与管理: ['library', 'manage'],
  表现分析: ['depth', 'scatter', 'halo'],
  需求与季节: ['attributes', 'combinations', 'calendar'],
  投放决策: ['launch', 'profit', 'compare', 'backtest'],
};
const segments = {
  all: '全部搜索词',
  efficient: 'ACOS 达标',
  multi: '多商品成交',
  long: '长尾成交',
  stable: '多年成交',
  direct: '推广达标',
  halo: '光环过半',
  risk: '待核数据',
  core: '核心成交',
  potential: '潜力验证',
  weak: '低转化复核',
  watch: '继续观察',
  zero: '花费无单',
  single: '直接成交型',
  traffic: '引流型',
  balanced: '综合型',
  loss: '低效型',
};
const defaults = {
  automatic: true,
  tag: '',
  confidence: '',
  min_years: 0,
  min_halo: 0,
  group_key: '',
  drill: [] as string[],
  grade: '',
  segment: 'all',
  sample: 30,
  target: 0.3,
  baseline: 0.05,
  min_clicks: 0,
  min_orders: 0,
  min_spend: 0,
  min_cvr: 0,
  max_acos: 0,
  max_cpc: 0,
  streak: 0,
  product_hint: '',
  price: 0,
  only_zero: false,
  order: 'score',
  ascending: false,
  collection: '',
};
type Filters = typeof defaults;
type List = Shelf & {
  id: string;
  name: string;
  currency: string;
  words: string[];
  revision: number;
  preset: (Filters & Props['query'] & { root: string; unit: string }) | null;
};
type Item = {
  tags: string;
  removed:number;order_gap:number;spend_gap:number;
  confidence: string;
  interval?: number[];
  name: string;
  grade: string;
  score: number;
  channel: string;
  quadrant: string;
  clicks: number;
  purchases: number;
  spend: number;
  sales: number;
  acos: number;
  cvr: number;
  cpc: number;
  direct: number;
  halo: number;
  halo_share: number;
  direct_acos: number;
  consecutive: number;
  selling: number;
  risk: number;
  recent: number;
  records: number;
  history: Record<string, number>;
  examples: string[];
  action: string;
  reason: string;
  matched: string[];
  relevance: string;
  match: string;
};
type Result = Insights & {
  benchmark: { n: number; auto: boolean; baseline: number; target: number };
  summary: Record<string, number>;
  counts: Record<string, number>;
  missing: { rows_count: number; purchases: number };
  dots: Item[];
  halo_products: { asin: string; records: number; hits: number; halo: number; share: number }[];
  items: Item[];
  total: number;
  groups: Record<string, Item[]>;
  notice: string;
  peers: number;
  sites: string[];
  start: string;
  end: string;
};
type Test = { year: string; n: number; thin: number; absent: number; passed: number; partial: boolean };
type Intent = Partial<Filters> & { tool: Tab | 'products'; q: string; site: string };
type Study = Props & { root: string; unit: string; changeRoot: (root: string, unit: string) => void };
const names: Record<string, string> = {
  score: '评分',
  impressions: '展示',
  clicks: '点击',
  ctr: 'CTR',
  purchases: '购买',
  spend: '花费',
  sales: '销售额',
  cvr: 'CVR',
  acos: 'ACOS',
  cpc: 'CPC',
  roas: 'ROAS',
  direct: '推广销售',
  halo: '光环销售',
  halo_share: '光环占比',
  direct_acos: '推广 ACOS',
  selling: '成交 ASIN',
  years: '成交年数',
  consecutive: '连续年数',
  risk: '待核行',
  products: '关联商品',
  current_cvr: '当前 CVR',
  current_cpc: '当前 CPC',
  current_spend: '当前花费',
};
const percent = ['ctr', 'acos', 'cvr', 'direct_acos', 'halo_share', 'current_cvr'];
const value = (r: Item, k: string) => fmt(r[k as keyof Item] as number, percent.includes(k));
const allowed = (source: object, keys: object) =>
  Object.fromEntries(Object.entries(source).filter(([key]) => Object.hasOwn(keys, key)));
function Scatter({ data, f, open }: { data: Result; f: Filters; open: (word: string) => void }) {
  const [hover, setHover] = useState<Item>();
  const mx = Math.log1p(Math.max(2 * f.sample, ...data.dots.map((r) => r.clicks))),
    my = Math.max(f.baseline * 2, ...data.dots.map((r) => r.cvr)),
    ms = Math.max(1, ...data.dots.map((r) => r.spend));
  const x = (n: number) => 55 + (880 * Math.log1p(n)) / mx,
    y = (n: number) => 308 - (268 * n) / my;
  return (
    <div className="kw-scatter">
      <div className="hop-summary">
        {Object.entries(data.counts).map(([k, v]) => (
          <span key={k}>
            {k} <b>{fmt(v)}</b>
          </span>
        ))}
      </div>
      <svg viewBox="0 0 1000 355" aria-label="点击与转化率四象限">
        <rect x="55" y="40" width="880" height="268" fill="#f2f6f5" />
        <rect x={x(f.sample)} y="40" width={935 - x(f.sample)} height={y(f.baseline) - 40} fill="#d7f1e5" />
        <rect
          x={x(f.sample)}
          y={y(f.baseline)}
          width={935 - x(f.sample)}
          height={308 - y(f.baseline)}
          fill="#fcebe1"
        />
        <path d={`M55 ${y(f.baseline)}H935 M${x(f.sample)} 40V308`} stroke="#799388" strokeDasharray="4 4" />
        <text x="55" y="22">
          CVR ↑　潜力验证
        </text>
        <text x="935" y="22" textAnchor="end">
          核心成交
        </text>
        <text x="55" y="334">
          继续观察
        </text>
        <text x="935" y="334" textAnchor="end">
          低转化复核　点击量 →
        </text>
        <text x="50" y={y(f.baseline)} textAnchor="end">
          {fmt(f.baseline, true)}
        </text>
        <text x={x(f.sample)} y="334">
          {f.sample}
        </text>
        {data.dots.map((r) => (
          <circle
            key={r.name}
            role="button"
            tabIndex={0}
            aria-label={'查看 ' + r.name}
            cx={x(r.clicks)}
            cy={y(r.cvr)}
            r={4 + 15 * Math.sqrt(r.spend / ms)}
            fill={
              r.acos == null
                ? '#718598'
                : r.acos <= f.target
                  ? '#00855d'
                  : r.acos <= 2 * f.target
                    ? '#df9020'
                    : '#c74431'
            }
            opacity=".72"
            stroke="white"
            onMouseEnter={() => setHover(r)}
            onFocus={() => setHover(r)}
            onClick={() => open(r.name)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') open(r.name);
            }}
          />
        ))}
      </svg>
      <div className="hop-summary">
        {hover ? (
          <>
            <b>{hover.name}</b>
            {['clicks', 'cvr', 'acos', 'spend'].map((k) => (
              <span key={k}>
                {names[k]} {value(hover, k)}
              </span>
            ))}
          </>
        ) : (
          '悬停查看指标，点击气泡查看生命周期和关联商品'
        )}
      </div>
      <small>
        上方计数为分组前全量。图示筛选后有点击的花费前 200 词，点击用对数轴。气泡越大花费越高，绿 / 橙 / 红代表
        ACOS 达标、超标至两倍、超两倍，灰色无销售额。
      </small>
    </div>
  );
}

export default function KeywordLibrary({ request, query, jump, root, unit, changeRoot }: Study) {
  const [tab, setTab] = useState<Tab>('library'),
    [f, setF] = useState(defaults),
    [draft, edit] = useState(defaults),
    [page, setPage] = useState(1);
  const [lists, setLists] = useState<List[]>([]),
    [picked, pick] = useState<string[]>([]),
    [dest, setDest] = useState(''),
    [version, refresh] = useState(0);
  const [loaded, setData] = useState<{ key: string; result: Result }>(),
    [error, fail] = useState(''),
    [notice, say] = useState(''),
    [pending, busy] = useState(false),
    [working, work] = useState(false);
  const [term, open] = useState(''),
    [detail, show] = useState<Season>(),
    [question, ask] = useState(''),
    [ai, useAI] = useState(false),
    [answer, reply] = useState('');
  const [products, setProducts] = useState<{ id: string; title: string }[]>([]),
    [reports, setReports] = useState<{ id: string; filename: string; currency: string; marketplace: string }[]>(
      [],
    );
  const [product_id, product] = useState(''),
    [report, choose] = useState(''),
    [stage, phase] = useState('测试期');
  const [money, setMoney] = useState({
    售价: 0,
    采购: 0,
    头程: 0,
    佣金: 0,
    配送: 0,
    退货损耗: 0,
    其他: 0,
    '预计 CVR %': 5,
    每日预算: 0,
    每日目标单量: 0,
  });
  const margin =
      money.售价 -
      Object.values(money)
        .slice(1, 7)
        .reduce((a, b) => a + b, 0),
    rate = money['预计 CVR %'] / 100,
    cap = Math.max(0, Math.min(margin, money.售价 * f.target));
  const [mode, setMode] = useState('贡献分析');
  const main = ['library', 'depth', 'scatter', 'halo', 'profit'].includes(tab),
    launch = tab === 'launch',
    attrs = tab === 'attributes' || tab === 'combinations';
  const scope = {
    ...query,
    root,
    unit,
    ...f,
    page,
    tool: main ? 'library' : tab,
    insight: tab === 'depth' ? mode : '',
    product_id: launch ? product_id : '',
    halo_products: tab === 'halo',
    report: tab === 'compare' ? report : '',
  };
  const body = {
    ...scope,
    ...(tab === 'profit'
      ? { automatic: false, max_cpc: cap * rate, segment: 'direct', target: cap / money.售价 }
      : {}),
    ...(tab === 'backtest' ? { min_clicks: f.min_clicks || 50, min_orders: f.min_orders || 3 } : {}),
  };
  const skip =
    tab === 'manage' ||
    (launch && !product_id && !query.q && !f.product_hint) ||
    (tab === 'compare' && !report) ||
    (tab === 'profit' && !(cap * rate > 0));
  const key = JSON.stringify(body),
    anchor = useRef<HTMLDivElement>(null),
    data = loaded?.key === key && !skip ? loaded.result : undefined;
  const mine = lists.filter((l) => l.mine && l.currency === query.currency),
    active = mine.find((l) => l.id === f.collection);
  function apply(p: Partial<Filters>) {
    const next = { ...f, ...p };
    setF(next);
    edit(next);
    setPage(1);
    pick([]);
    open('');
    reply('');
  }
  function change(t: Tab) {
    setTab(t);
    apply({
      segment: 'all',
      order: t === 'halo' ? 'halo' : 'score',
      ascending: false,
      collection: main && ['library', 'depth', 'scatter', 'halo', 'profit'].includes(t) ? f.collection : '',
      group_key: '',
      drill: [],
    });
    say('');
    fail('');
  }
  useEffect(() => {
    setPage(1);
    pick([]);
    open('');
    reply('');
  }, [query, root]);
  useEffect(() => {
    setDest('');
    setF((x) => ({ ...x, collection: '' }));
    edit((x) => ({ ...x, collection: '' }));
    choose('');
  }, [query.currency]);
  useEffect(() => {
    let live = true;
    request<List[]>('/word-lists', 'GET', undefined)
      .then(async (rows) => {
        if (!live) return;
        setLists(rows);
        let changed = false;
        for (const l of rows.filter((l) => l.stale && l.mine)) {
          if (!live) return;
          try {
            await request('/word-lists', 'POST', {
              id: l.id,
              revision: l.revision,
              currency: l.currency,
              action: 'sync',
            });
            changed = true;
          } catch (e) {
            fail(`${l.name} 同步失败 · ${(e as Error).message}`);
          }
        }
        if (live && changed) setLists(await request<List[]>('/word-lists', 'GET', undefined));
      })
      .catch((e) => fail(e.message));
    return () => {
      live = false;
    };
  }, [version]);
  useEffect(() => {
    if (launch)
      apiFetch('/api/category-research/products')
        .then((r) => (r.ok ? r.json() : Promise.reject(Error('无法读取产品资料'))))
        .then(setProducts)
        .catch((e) => fail(e.message));
    if (tab === 'compare')
      request<typeof reports>('/current-reports', 'GET', undefined)
        .then(setReports)
        .catch((e) => fail(e.message));
  }, [tab]);
  useEffect(() => {
    let live = true;
    busy(!skip);
    setData(undefined);
    fail('');
    open('');
    reply('');
    if (!skip) {
      const timer = setTimeout(() => {
        request<Result>('/keywords', 'POST', body)
          .then((v) => {
            if (live) setData({ key, result: v });
          })
          .catch((e) => {
            if (live) fail(e.message);
          })
          .finally(() => {
            if (live) busy(false);
          });
      }, 200);
      return () => {
        live = false;
        clearTimeout(timer);
      };
    }
  }, [key, active?.revision, skip]);
  useEffect(() => {
    let live = true;
    show(undefined);
    if (term) {
      anchor.current?.scrollIntoView({ block: 'start' });
      request<Season>('/keywords', 'POST', { ...scope, detail: term })
        .then((v) => {
          if (live) show(v);
        })
        .catch((e) => {
          if (live) {
            fail(e.message);
            open('');
          }
        });
    }
    return () => {
      live = false;
    };
  }, [term, key]);
  async function action(fn: () => Promise<void>) {
    work(true);
    fail('');
    say('');
    try {
      await fn();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      work(false);
    }
  }
  function save(mode: string, list?: List, words: string[] = []) {
    const name =
      mode === 'rename' || !list
        ? window.prompt(mode === 'preset' ? '筛选方案名称' : '词库名称', list?.name || '')?.trim()
        : list.name;
    if (!name || (mode === 'delete' && !window.confirm(`删除「${name}」？`))) return;
    void action(async () => {
      const r = await request<{ id: string; count: number }>('/word-lists', 'POST', {
        name,
        words,
        currency: query.currency,
        id: list?.id,
        revision: list?.revision,
        action: ['preset', 'dynamic'].includes(mode) ? 'add' : mode,
        rule: mode === 'dynamic' ? { ...scope, page: 1, insight: '', collection: '' } : undefined,
        preset: mode === 'preset' ? { ...scope, page: 1, collection: '' } : undefined,
      });
      if (mode === 'delete') {
        if (active === list) apply({ collection: '' });
        if (dest === list?.id) setDest('');
      } else if (!['preset', 'dynamic'].includes(mode) && !list?.preset && !list?.meta.rule) setDest(r.id);
      say(
        mode === 'delete' ? '已删除' : mode === 'preset' ? '已保存筛选方案' : `${name} · 已保存 ${r.count} 词`,
      );
      refresh((v) => v + 1);
      pick([]);
    });
  }
  function restore(l: List) {
    const p = l.preset!;
    apply({ ...defaults, ...allowed(p, defaults) });
    changeRoot(p.root, p.unit);
    jump('terms', allowed(p, query));
    setTab('library');
  }
  function exportWords() {
    void action(async () => {
      const r = await apiFetch('/api/historical-ads/keyword-export', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, selected: launch ? [] : picked }),
      });
      if (!r.ok) throw Error('导出失败，请核对筛选范围和选中词数');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(await r.blob());
      a.download = `${tabs[tab]}-${query.currency}.xlsx`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    });
  }
  function runQuestion() {
    void action(async () => {
      const intent = await request<Intent>('/keyword-question', 'POST', { question, ai });
      apply({ ...defaults, ...allowed(intent, defaults) });
      changeRoot('', 'word');
      jump(intent.tool === 'products' ? 'products' : 'terms', {
        q: intent.q,
        match_mode: 'broad',
        ...(intent.site ? { marketplaces: [intent.site] } : {}),
      });
      setTab(intent.tool === 'products' ? 'library' : intent.tool);
      if (intent.tool === 'launch') product('');
      say(`已应用 ${intent.site || '当前站点'} · ${intent.q || '全部词'}，可展开筛选核对条件。`);
    });
  }
  const rows = data?.items || [],
    total = data?.summary?.total ?? data?.total ?? 0;
  const toggle = (words: string[], add: boolean) =>
    pick((prev) => (add ? [...new Set([...prev, ...words])] : prev.filter((w) => !words.includes(w))));
  const cols = attrs
    ? ['clicks', 'purchases', 'cvr', 'sales', 'roas', 'products']
    : tab === 'compare'
      ? ['clicks', 'purchases', 'cvr', 'current_cvr', 'cpc', 'current_cpc', 'current_spend']
      : tab === 'halo'
        ? ['sales', 'direct', 'halo', 'halo_share', 'acos', 'direct_acos', 'spend', 'clicks', 'purchases']
        : [
            'clicks',
            'purchases',
            'cvr',
            'cpc',
            'acos',
            'spend',
            'sales',
            'direct_acos',
            'halo_share',
            'selling',
            'consecutive',
            'impressions',
            'ctr',
            'roas',
            'risk',
          ];
  return (
    <section className="ha-chart-panel kw">
      <div className="kw-line">
        <h2>关键词工作台</h2>
        <small>
          {query.currency} · {query.raw ? '原始累加，可能重复' : '严格去重'} · {query.asin || '全部商品'}{' '}
          {query.q && ` / ${query.q}`}
        </small>
        {root && <button onClick={() => changeRoot('', 'word')}>{root} ×</button>}
      </div>
      <nav className="kw-sections">
        {Object.entries(sections).map(([name, keys]) => (
          <div key={name}>
            <small>{name}</small>
            <div>
              {keys.map((k) => (
                <button key={k} aria-pressed={tab === k} onClick={() => change(k)}>
                  {tabs[k]}
                </button>
              ))}
            </div>
          </div>
        ))}
      </nav>
      {tab === 'manage' ? (
        <WordShelves
          lists={lists.filter((l) => l.currency === query.currency && !l.preset)}
          disabled={working}
          view={(id) => {
            apply({ ...defaults, collection: id });
            changeRoot('', 'word');
            jump('terms', { q: '' });
            setTab('library');
          }}
          send={(l, actionName, extra) =>
            void action(async () => {
              await request(
                '/word-lists',
                'POST',
                actionName === 'copy'
                  ? { currency: l.currency, name: l.name.slice(0, 95) + ' 副本', words: l.words }
                  : { currency: l.currency, id: l.id, revision: l.revision, action: actionName, ...extra },
              );
              refresh((v) => v + 1);
              say(actionName === 'copy' ? '已复制到我的词库' : '词库已更新');
            })
          }
        />
      ) : (
        <>
          <form
            className="kw-line kw-ask"
            onSubmit={(e) => {
              e.preventDefault();
              runQuestion();
            }}
          >
            <input
              aria-label="运营问题"
              placeholder="问历史广告，例如 美国站连续三年成交的 gazebo 搜索词"
              maxLength={500}
              value={question}
              onChange={(e) => ask(e.target.value)}
            />
            <label>
              <input type="checkbox" checked={ai} onChange={(e) => useAI(e.target.checked)} /> 用个人 AI 解析
            </label>
            <button disabled={working || !question.trim()}>查询</button>
            {ai && data?.summary && (
              <button
                type="button"
                disabled={working}
                onClick={() =>
                  void action(async () =>
                    reply(
                      (
                        await request<{ answer: string }>('/keyword-summary', 'POST', {
                          question,
                          summary: data.summary,
                          items: rows.slice(0, 8).map((r) => ({
                            name: r.name,
                            clicks: r.clicks,
                            purchases: r.purchases,
                            spend: r.spend,
                            acos: r.acos,
                            cvr: r.cvr,
                          })),
                        })
                      ).answer,
                    ),
                  )
                }
              >
                AI 解读汇总和前 8 词
              </button>
            )}
          </form>
          {answer && <p>{answer}</p>}
          <details className="kw-filter" open={tab === 'backtest' || undefined}>
            <summary>
              筛选与评分规则 · 样本 {f.sample} 点击 /{' '}
              {data?.benchmark?.auto
                ? `同站 ${data.benchmark.n} 词加权`
                : f.automatic && main && tab !== 'profit'
                  ? '样本不足时用手动值'
                  : '手动'}{' '}
              · ACOS {fmt(data?.benchmark?.target ?? f.target, true)} / CVR{' '}
              {fmt(data?.benchmark?.baseline ?? f.baseline, true)} {f.product_hint}{' '}
              {f.price ? `售价 ${f.price} ±25%` : ''}
            </summary>
            <form
              className="kw-line"
              onSubmit={(e) => {
                e.preventDefault();
                apply(draft);
              }}
            >
              <label>
                可比商品标题 / 品类 / ASIN
                <input
                  value={draft.product_hint}
                  onChange={(e) => edit({ ...draft, product_hint: e.target.value })}
                />
              </label>
              {main && tab !== 'profit' && (
                <label>
                  <input
                    type="checkbox"
                    checked={draft.automatic}
                    onChange={(e) => edit({ ...draft, automatic: e.target.checked })}
                  />
                  自动基准 · 同站同商品筛选范围内至少 10 个达样本且无待核词，共 300 点击
                </label>
              )}
              {Object.entries({
                price: '可比单价',
                sample: '样本点击',
                target: '目标 ACOS %',
                baseline: '基准 CVR %',
                ...(main || tab === 'backtest' ? { min_clicks: '最低点击', min_orders: '最低购买' } : {}),
                ...(main
                  ? {
                      min_spend: '最低花费',
                      max_acos: 'ACOS 上限 %',
                      min_cvr: '最低 CVR %',
                      max_cpc: 'CPC 上限',
                      streak: '连续成交年数',
                      min_years: '最低成交年数',
                      min_halo: '最低光环占比 %',
                    }
                  : {}),
              }).map(([k, label]) => {
                const mult = label.includes('%') ? 100 : 1;
                return (
                  <label key={k}>
                    {label}
                    <input
                      type="number"
                      min={k === 'sample' ? 10 : ['target', 'baseline'].includes(k) ? 0.01 : 0}
                      max={['baseline', 'min_cvr'].includes(k) ? 100 : undefined}
                      step={['sample', 'min_clicks', 'min_orders', 'streak'].includes(k) ? 1 : 'any'}
                      value={+((draft[k as keyof Filters] as number) * mult).toFixed(6) || ''}
                      required={['sample', 'baseline', 'target'].includes(k)}
                      onChange={(e) => edit({ ...draft, [k]: +e.target.value / mult })}
                    />
                  </label>
                );
              })}
              {main && (
                <label>
                  <input
                    type="checkbox"
                    checked={draft.only_zero}
                    onChange={(e) => edit({ ...draft, only_zero: e.target.checked })}
                  />
                  仅零单
                </label>
              )}
              <button>应用条件</button>
              <button type="button" onClick={() => apply(defaults)}>
                重置条件
              </button>
            </form>
            <small>
              可比单价按推广销售额 / 推广件数估算，0
              不限。同站点才评分，未限定相似产品及价格时仅作宽范围参考。成交 20、转化 20、投产 20、连续性
              15、多商品 10、末 90 天成交 10、可信度 5。S ≥90 优先验证，A ≥75 重点关注，B ≥60 小额测试，C ≥40
              按相关性选，D 谨慎。按 10 单、基准 CVR、目标 ACOS、连续 3 年、3 个成交商品、近期 3
              单及无待核行分别封顶。样本不足待观察。
              可信度独立统计。站点混杂、待核行或购买超过点击标为待核。点击不足为 D，成交不足两年或距报表末日超过一年为 C。其余为 B，三年成交、至少两个成交商品且点击达到门槛三倍为 A。悬停可信度查看 CVR 区间。
            </small>
          </details>
        </>
      )}
      {tab === 'depth' && (
        <div className="kw-line">
          {['贡献分析', '变体归组', '词根钻取', '商品分布', '价格带', '数据质量'].map((v) => (
            <button
              key={v}
              aria-pressed={mode === v}
              onClick={() => {
                setMode(v);
                apply({ drill: [], group_key: '' });
              }}
            >
              {v}
            </button>
          ))}
        </div>
      )}
      {main && (
        <>
          <div className="kw-line">
            <select aria-label="关键词标签" value={f.tag} onChange={(e) => apply({ tag: e.target.value })}>
              <option value="">全部标签</option>
              {'品类 尺寸 结构 材质 功能 场景 品牌 配件 价格 使用需求 长尾 颜色 ASIN 未分类'
                .split(' ')
                .map((v) => (
                  <option key={v}>{v}</option>
                ))}
            </select>
            <select
              aria-label="可信度"
              value={f.confidence}
              onChange={(e) => apply({ confidence: e.target.value })}
            >
              <option value="">全部可信度</option>
              {['A', 'B', 'C', 'D', '待核'].map((v) => (
                <option key={v} value={v}>
                  可信 {v}
                </option>
              ))}
            </select>
            {f.group_key && <button onClick={() => apply({ group_key: '' })}>{f.group_key} ×</button>}
            {f.drill.map((v, i) => (
              <button key={v} onClick={() => apply({ drill: f.drill.slice(0, i) })}>
                {v} ×
              </button>
            ))}
            <select
              aria-label="查看词库"
              value={f.collection}
              onChange={(e) => apply({ collection: e.target.value })}
            >
              <option value="">全部关键词</option>
              {mine
                .filter((l) => !l.preset)
                .map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name} ({l.words.length})
                  </option>
                ))}
            </select>
            <select aria-label="价值等级" value={f.grade} onChange={(e) => apply({ grade: e.target.value })}>
              <option value="">全部等级</option>
              {['S', 'A', 'B', 'C', 'D', '待观察'].map((g) => (
                <option key={g}>{g}</option>
              ))}
            </select>
            {tab !== 'profit' && (
              <select
                aria-label="关键词分组"
                value={f.segment}
                onChange={(e) => apply({ segment: e.target.value })}
              >
                {Object.entries(segments).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            )}
            <button onClick={() => save('add', undefined, picked)}>＋ 新建词库</button>
            <button onClick={() => save('preset')}>保存筛选</button>
            {tab === 'library' && !active && (
              <button
                disabled={working || !data || total > 5000}
                title="筛选至 5000 词以内"
                onClick={() => save('dynamic')}
              >
                创建动态词库
              </button>
            )}
            {active && (
              <>
                <button onClick={() => save('rename', active)}>改名</button>
                <button onClick={() => save('delete', active)}>删除词库</button>
              </>
            )}
            {mine
              .filter((l) => l.preset)
              .map((l) => (
                <span key={l.id}>
                  <button onClick={() => restore(l)}>{l.name}</button>
                  <button aria-label={'删除方案 ' + l.name} onClick={() => save('delete', l)}>
                    ×
                  </button>
                </span>
              ))}
          </div>
          {data?.summary && (
            <>
              <div className="kw-kpis">
                {Object.entries({
                  total: '搜索词',
                  converted: '成交词',
                  purchases: '购买',
                  spend: '广告花费',
                  sales: '广告销售额',
                  flagged: '有待核行的词',
                }).map(([k, v]) => (
                  <div key={k}>
                    {v}
                    <b>{fmt(data.summary[k])}</b>
                  </div>
                ))}
              </div>
              {!!data.missing.rows_count && (
                <small>
                  基础范围另有 {fmt(data.missing.rows_count)} 行缺搜索词，涉及 {fmt(data.missing.purchases)}{' '}
                  次购买，未归给任何词。
                </small>
              )}
              {(data.sites.length !== 1 || data.sites[0] === 'UNSPECIFIED') && (
                <p>请选择单一已标注站点以计算评分。</p>
              )}
            </>
          )}
          {tab === 'halo' && (
            <p>
              光环占比 ≥60% 为引流型，≤20% 为直接成交型，其余为综合型。无销售或综合 ACOS
              超目标优先标低效。点击词查看推广 ASIN，承接订单的商品需另查购买商品报表。
            </p>
          )}
          {tab === 'halo' && data && (
            <details>
              <summary>高频光环推广 ASIN · 前 20</summary>
              <div className="ha-table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>推广 ASIN</th>
                      <th>产生光环的记录 / 总记录</th>
                      <th>光环销售额</th>
                      <th>光环占比</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.halo_products.map((r) => (
                      <tr key={r.asin}>
                        <td>
                          <button onClick={() => jump('terms', { asin: r.asin })}>{r.asin}</button>
                        </td>
                        <td>
                          {r.hits} / {r.records}
                        </td>
                        <td>{fmt(r.halo)}</td>
                        <td>{fmt(r.share, true)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!data.halo_products.length && <p>暂无可核对的光环销售，需同时提供推广和光环销售额。</p>}
            </details>
          )}
          {tab === 'scatter' && data && <Scatter data={data} f={{ ...f, ...data.benchmark }} open={open} />}
          {tab === 'depth' && data && (
            <>
              <InsightPanel
                mode={mode}
                data={data}
                select={(label) => {
                  if (mode === '商品分布') jump('terms', { asin: label });
                  else if (mode === '词根钻取') {
                    if(f.drill.length>=6)return say('已钻取 6 层，请查看原词或移除一层。');
                    apply({ drill: [...f.drill, label] });
                  }
                  else apply({ group_key: label });
                }}
              />
              {!!data.group_count && data.group_count > 100 && (
                <div className="kw-line">
                  <button disabled={page === 1} onClick={() => setPage(page - 1)}>
                    上一组
                  </button>
                  第 {page} 页
                  <button disabled={page * 100 >= data.group_count} onClick={() => setPage(page + 1)}>
                    下一组
                  </button>
                </div>
              )}
              <button
                onClick={() => {
                  setTab('library');
                  setPage(1);
                }}
              >
                查看筛选后的原词与明细 →
              </button>
            </>
          )}
        </>
      )}
      {tab === 'compare' && (
        <div className="kw-line">
          <select aria-label="当前广告报表" value={report} onChange={(e) => choose(e.target.value)}>
            <option value="">选择销售与广告中的同币种报表</option>
            {reports
              .filter((r) => r.currency === query.currency)
              .map((r) => (
                <option key={r.id} value={r.id}>
                  {r.marketplace} · {r.filename}
                </option>
              ))}
          </select>
          <small>
            按同站点、当前报表开始前的历史记录比较。请核对店铺范围。
            {data && `${data.start} 至 ${data.end} · 缺词行 ${data.missing}`}
          </small>
        </div>
      )}
      {(launch || tab === 'profit') && (
        <>
          <div className="kw-line">
            {launch && (
              <>
                <select aria-label="新品资料" value={product_id} onChange={(e) => product(e.target.value)}>
                  <option value="">使用上方搜索词或选择产品卡</option>
                  {products.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title}
                    </option>
                  ))}
                </select>
                <select value={stage} onChange={(e) => phase(e.target.value)}>
                  {['测试期', '放量期', '维护期'].map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              </>
            )}
            {Object.entries(money).map(([k, v]) => (
              <label key={k}>
                {k}
                <input
                  type="number"
                  min="0"
                  step="any"
                  value={v || ''}
                  placeholder="0"
                  onChange={(e) =>
                    setMoney({
                      ...money,
                      [k]: Math.min(k === '预计 CVR %' ? 100 : Infinity, Math.max(0, +e.target.value)),
                    })
                  }
                />
              </label>
            ))}
          </div>
          <div className="hop-summary">
            <b>单件毛利 / 平衡 CPA {fmt(margin)}</b>
            <span>毛利率 / 平衡 ACOS {fmt(margin / money.售价, true)}</span>
            <span>平衡 CPC {fmt(Math.max(0, margin) * rate)}</span>
            <span>目标 CPC 上限 {fmt(cap * rate)}</span>
            <span>观察点击 {rate > 0 && rate <= 1 ? Math.ceil(3 / rate) : '—'}（期望 3 单）</span>
          </div>
          <p>
            按每单一件、费用均为单件金额。
            {[0.5, 1, 1.5]
              .filter((m) => rate * m <= 1)
              .map((m) => `CVR ${fmt(rate * m, true)} 时平衡 CPC ${fmt(Math.max(0, margin) * rate * m)}`)
              .join(' / ')}
            。{tab === 'profit' ? '输入正毛利与预计转化率，反查推广 ACOS 和历史 CPC 同时达标的词。' : ''}
          </p>
          {money.售价 > 0 && (
            <div className="hop-summary">
              {[0.5, 1, 1.5]
                .filter((m) => rate * m > 0 && rate * m <= 1)
                .map((m) => (
                  <span key={m}>
                    CVR {fmt(rate * m, true)} · 按目标 CPC 每单剩余 {fmt(margin - cap / m)}
                  </span>
                ))}
            </div>
          )}
          {launch && (
            <>
              <p>
                建议每日预算（精准 / 词组 / 广泛）{' '}
                {(() => {
                  const weights = (
                    { 测试期: [40, 40, 20], 放量期: [65, 25, 10], 维护期: [80, 15, 5] }[stage] || []
                  ).map(
                    (w, i) =>
                      w *
                      Math.sqrt(
                        Object.values(data?.groups || {})
                          .flat()
                          .filter((r) => r.match === ['精准', '词组', '广泛'][i])
                          .reduce((s, r) => s + 1 + Math.min(10, r.purchases), 0),
                      ),
                  );
                  const sum = weights.reduce((s, v) => s + v, 0);
                  return sum
                    ? weights.map((w) => fmt((money.每日预算 * w) / sum)).join(' / ') +
                        '（按阶段、推荐词数和历史购买加权，仅供试投）'
                    : '暂无适用词';
                })()}
                · 每日目标所需点击 {rate ? Math.ceil(money.每日目标单量 / rate) : '—'} · 预算约束后 CPC{' '}
                {fmt(
                  money.每日目标单量
                    ? Math.min(cap * rate, (money.每日预算 * rate) / money.每日目标单量)
                    : cap * rate,
                )}
                。匹配方式是新方案建议。
              </p>
              {data && (
                <>
                  <p>
                    {data.notice} · 可比 ASIN {data.peers || 0} · 每组最多 100 词
                  </p>
                  <button onClick={exportWords} disabled={working}>
                    导出三组 Excel
                  </button>
                  {Object.entries(data.groups).map(([g, items]) => (
                    <details key={g} open>
                      <summary>
                        {g} · {items.length}
                      </summary>
                      {!!items.length && (
                        <button
                          onClick={() =>
                            save(
                              'add',
                              undefined,
                              items.map((r) => r.name),
                            )
                          }
                        >
                          整组建库
                        </button>
                      )}
                      <div className="ha-table-wrap">
                        <table>
                          <thead>
                            <tr>
                              {[
                                '关键词',
                                '相关性 / 依据',
                                '等级',
                                '建议',
                                '购买',
                                'CPC',
                                '推广 ACOS',
                                '说明',
                              ].map((k) => (
                                <th key={k}>{k}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {items.map((r) => (
                              <tr key={r.name}>
                                <td>
                                  <button onClick={() => open(r.name)}>{r.name}</button>
                                </td>
                                <td>
                                  {r.relevance} · {r.matched.join(' / ')}
                                </td>
                                <td>{r.grade}</td>
                                <td>{r.match}</td>
                                <td>{fmt(r.purchases)}</td>
                                <td>{fmt(r.cpc)}</td>
                                <td>{fmt(r.direct_acos, true)}</td>
                                <td>{r.reason}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </details>
                  ))}
                </>
              )}
            </>
          )}
        </>
      )}
      {pending && <p role="status">正在汇总历史记录，首次建立本地索引可能需要约一分钟…</p>}
      {working && <p role="status">处理中…</p>}
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      <div ref={anchor} className="kw-anchor">
        {term && (
          <>
            <div className="kw-line">
              <h3>{term} · 生命周期</h3>
              <button onClick={() => jump('trend', { q: term, match_mode: 'exact' })}>查看趋势</button>
              <button onClick={() => jump('detail', { q: term, match_mode: 'exact' })}>数据明细</button>
              <button onClick={() => open('')}>关闭详情</button>
            </div>
            {detail ? (
              <KeywordSeason
                data={detail}
                select={(asin) => jump('products', { asin, q: term, match_mode: 'exact' })}
              />
            ) : (
              <p>读取区间…</p>
            )}
          </>
        )}
      </div>
      {data && tab === 'calendar' && <KeywordSeason data={data as unknown as Season} select={() => {}} />}
      {tab === 'backtest' && (
        <>
          <p>
            筛选 ≥{f.min_clicks || 50} 点击、≥{f.min_orders || 3} 单、ACOS ≤{fmt(f.target, true)}
            。下一年按同一购买与 ACOS 门槛验证，少于 {f.sample}{' '}
            点击单列。未见记录无法证明未投放。跨年区间不拆分。
          </p>
          {data && (
            <div className="ha-table-wrap">
              <table>
                <thead>
                  <tr>
                    {['筛选 → 验证', '入选', '未见记录', '样本不足', '达标', '未达标', '可验证达标率'].map(
                      (k) => (
                        <th key={k}>{k}</th>
                      ),
                    )}
                  </tr>
                </thead>
                <tbody>
                  {(data as unknown as Test[]).map((t) => (
                    <tr key={t.year}>
                      <td>
                        {t.year} → {+t.year + 1}
                        {t.partial ? ' · 部分年度' : ''}
                      </td>
                      <td>{t.n}</td>
                      <td>{t.absent}</td>
                      <td>{t.thin}</td>
                      <td>{t.passed}</td>
                      <td>{t.n - t.absent - t.thin - t.passed}</td>
                      <td>{fmt(t.passed / (t.n - t.absent - t.thin), true)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!Array.isArray(data) || !data.length ? <p>没有可验证的年度样本。</p> : null}
            </div>
          )}
        </>
      )}
      {data && tab !== 'depth' && (main || attrs || tab === 'compare') && (
        <>
          {main && (
            <div className="kw-line">
              <b>已选 {picked.length}</b>
              <select aria-label="收藏到" value={dest} onChange={(e) => setDest(e.target.value)}>
                <option value="">新词库</option>
                {mine
                  .filter((l) => !l.preset && !l.meta.rule)
                  .map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.name}
                    </option>
                  ))}
              </select>
              <button
                disabled={!picked.length || working}
                onClick={() =>
                  save(
                    'add',
                    mine.find((l) => l.id === dest),
                    picked,
                  )
                }
              >
                批量收藏
              </button>
              {active && !active.meta.rule && (
                <button disabled={!picked.length} onClick={() => save('remove', active, picked)}>
                  从词库移除
                </button>
              )}
              <button disabled={!picked.length} onClick={() => pick([])}>
                清空选择
              </button>
              <button disabled={working || !total} onClick={exportWords}>
                导出{picked.length ? '所选' : '筛选结果'} Excel
              </button>
            </div>
          )}
          {attrs && <p>按搜索词识别，属性可重复命中，年度购买不拆跨年数据。悬停查看词例。</p>}
          <div className="ha-table-wrap">
            <table>
              <thead>
                <tr>
                  {main && (
                    <th>
                      <input
                        type="checkbox"
                        aria-label="全选本页"
                        checked={!!rows.length && rows.every((r) => picked.includes(r.name))}
                        onChange={(e) =>
                          toggle(
                            rows.map((r) => r.name),
                            e.target.checked,
                          )
                        }
                      />
                    </th>
                  )}
                  <th>{attrs ? tabs[tab] : '搜索词'}</th>
                  {main && (
                    <th>
                      <button onClick={() => apply({ order: 'score', ascending: false })}>评分</button>
                    </th>
                  )}
                  <th>{attrs ? '逐年购买' : main ? '成交类型' : '运营待办'}</th>
                  {cols.map((k) => (
                    <th key={k}>
                      {main && !['roas', 'consecutive'].includes(k) ? (
                        <button onClick={() => apply({ order: k, ascending: f.order === k && !f.ascending })}>
                          {names[k]}
                          {f.order === k ? (f.ascending ? ' ↑' : ' ↓') : ''}
                        </button>
                      ) : (
                        names[k]
                      )}
                    </th>
                  ))}
                  {main && <th>反查</th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.name}>
                    {main && (
                      <td>
                        <input
                          aria-label={'选择 ' + r.name}
                          type="checkbox"
                          checked={picked.includes(r.name)}
                          onChange={(e) => toggle([r.name], e.target.checked)}
                        />
                      </td>
                    )}
                    <td>
                      {attrs ? (
                        <span title={r.examples.join('\n')}>{r.name}</span>
                      ) : (
                        <button className="ha-term-link" onClick={() => open(r.name)}>
                          {r.name}
                        </button>
                      )}
                      {main && <small className="kw-tags">{r.tags.split('|').join(' · ')}</small>}
                    </td>
                    {main && (
                      <td>
                        <b
                          className="kw-grade"
                          title={`连续 ${r.consecutive} 年，成交商品 ${r.selling}，末 90 天 ${r.recent} 单，待核 ${r.risk}/${r.records}`}
                        >
                          {r.grade} {r.score}
                        </b>
                        <small
                          className="kw-tags"
                          title={
                            r.interval
                              ? `CVR 95% Wilson 参考区间 ${r.interval.map((v) => fmt(v, true)).join(' – ')}`
                              : '不适用 Wilson 区间'
                          }
                        >
                          可信 {r.confidence}
                        </small>
                        {!!r.removed&&<small className="kw-tags" title={`原始与严格口径相差 ${r.removed} 行，购买 ${fmt(r.order_gap)}，花费 ${fmt(r.spend_gap)}`}>差异 {r.removed} 行</small>}
                      </td>
                    )}
                    <td>
                      {attrs
                        ? Object.entries(r.history)
                            .map(([y, n]) => `${y} · ${n}`)
                            .join(' / ')
                        : main
                          ? r.channel
                          : r.action}
                    </td>
                    {cols.map((k) => (
                      <td key={k}>{value(r, k)}</td>
                    ))}
                    {main && (
                      <td>
                        <button onClick={() => jump('products', { q: r.name, match_mode: 'exact' })}>
                          关联商品 ↗
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
            {!rows.length && <p>暂无匹配记录，请检查范围和筛选条件。</p>}
          </div>
          <div className="kw-line">
            <span>
              共 {fmt(total)} 条 · 第 {page} 页
            </span>
            <button disabled={page <= 1} onClick={() => setPage(page - 1)}>
              上一页
            </button>
            <button disabled={page * 100 >= total} onClick={() => setPage(page + 1)}>
              下一页
            </button>
          </div>
        </>
      )}
    </section>
  );
}
