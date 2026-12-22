import { useState } from 'react';
import { apiFetch } from './apiFetch';

export type Shelf = {
  id: string;
  revision: number;
  currency: string;
  name: string;
  mine: boolean;
  shared: boolean;
  words: string[];
  stale: boolean;
  meta: {
    folder?: string;
    product?: string;
    assignee?: string;
    rule?: object;
    added?: string[];
    removed?: string[];
    notes?: Record<string, string>;
    labels?: Record<string, string>;
    used?: Record<string, string>;
    history?: {
      at: string;
      revision: number;
      count: number;
      action: string;
      added: string[];
      removed: string[];
      words: string[];
    }[];
  };
};
export function WordShelves({
  lists,
  send,
  view,
  disabled,
}: {
  lists: Shelf[];
  send: (row: Shelf, action: string, extra?: object) => void;
  view: (id: string) => void;
  disabled: boolean;
}) {
  const [id, choose] = useState(''),
    [team, setTeam] = useState(false),
    [filter, search] = useState(''),
    [folder, path] = useState(''),
    [word, find] = useState(''),
    [page, go] = useState(0);
  const candidates = lists.filter((r) => (team ? !r.mine : r.mine));
  const visible = candidates.filter(
    (r) =>
      (!folder || r.meta.folder === folder) &&
      [r.name, r.meta.product, r.meta.assignee].join(' ').toLowerCase().includes(filter.toLowerCase()),
  );
  const r = visible.find((v) => v.id === id) || visible[0],
    m = r?.meta,
    words = r?.words.filter((w) => w.includes(word.toLowerCase())) || [];
  function reset() {
    find('');
    go(0);
  }
  return (
    <div className="kw-shelves">
      <aside>
        <div className="kw-line">
          {['我的词库', '团队词库'].map((v, i) => (
            <button
              key={v}
              aria-pressed={team === !!i}
              onClick={() => {
                setTeam(!!i);
                path('');
                search('');
                reset();
              }}
            >
              {v}
            </button>
          ))}
        </div>
        <input
          placeholder="搜索词库、产品、负责人"
          value={filter}
          onChange={(e) => {
            search(e.target.value);
            reset();
          }}
        />
        <select
          aria-label="词库目录"
          value={folder}
          onChange={(e) => {
            path(e.target.value);
            reset();
          }}
        >
          <option value="">全部目录</option>
          {[...new Set(candidates.map((r) => r.meta.folder).filter(Boolean))].sort().map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
        {visible.map((v) => (
          <button
            key={v.id}
            aria-pressed={r === v}
            onClick={() => {
              choose(v.id);
              reset();
            }}
          >
            {v.name} · {v.words.length}
            <small>
              {v.meta.folder || '未分组'} {v.meta.rule ? ' · 动态' : ''} {v.shared ? ' · 共享' : ''}
            </small>
          </button>
        ))}
      </aside>
      <section key={r?.id}>
        {!r || !m ? (
          <p>{team ? '暂无其他成员分享的同币种词库。' : '到选词与收藏中创建词库或保存动态规则。'}</p>
        ) : (
          <>
            <div className="kw-line">
              <h3>{r.name}</h3>
              <small>
                {r.currency} · 版本 {r.revision} · {r.words.length} 词
              </small>
              {r.mine ? (
                <button onClick={() => view(r.id)}>查看历史表现</button>
              ) : (
                <button disabled={disabled} onClick={() => send(r, 'copy')}>
                  复制到我的词库
                </button>
              )}
              {r.words.length > 0 && <a href={`/api/historical-ads/word-lists/${r.id}/download`}>下载 Excel</a>}
            </div>
            {r.mine && (
              <>
                <form
                  className="kw-line"
                  key={r.revision}
                  onSubmit={(e) => {
                    e.preventDefault();
                    const d = new FormData(e.currentTarget);
                    send(r, 'settings', { ...Object.fromEntries(d), shared: d.has('shared') });
                  }}
                >
                  <label>
                    品类 / 子类
                    <input name="folder" placeholder="户外 / 车棚" defaultValue={m.folder} />
                  </label>
                  <label>
                    专属产品
                    <input name="product" placeholder="料号或 ASIN" defaultValue={m.product} />
                  </label>
                  <label>
                    负责人
                    <input name="assignee" defaultValue={m.assignee} />
                  </label>
                  <label>
                    <input name="shared" type="checkbox" defaultChecked={r.shared} />
                    共享词与目录
                  </label>
                  <button disabled={disabled}>保存设置</button>
                </form>
                {m.rule ? (
                  <details>
                    <summary>
                      动态词库 · 新增 {m.added?.length} · 退出 {m.removed?.length}{' '}
                      {r.stale ? ' · 需要更新' : ''}
                    </summary>
                    <p>新增 {m.added?.join('、') || '—'}</p>
                    <p>退出 {m.removed?.join('、') || '—'}</p>
                    <button disabled={disabled} onClick={() => send(r, 'sync')}>
                      重新计算
                    </button>
                  </details>
                ) : (
                  <label>
                    追加 Excel · 首列为搜索词，最多 5000 行{' '}
                    <input
                      type="file"
                      accept=".xlsx"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        e.target.value = '';
                        if (!file) return;
                        if (file.size > 1300000) return window.alert('词库文件请控制在 1.3 MB 内');
                        const reader = new FileReader();
                        reader.onload = () => send(r, 'add', { upload: String(reader.result).split(',')[1] });
                        reader.readAsDataURL(file);
                      }}
                    />
                  </label>
                )}
                <details>
                  <summary>最近 10 次变更与使用记录</summary>
                  {m.history?.map((h) => (
                    <p key={h.revision}>
                      V{h.revision} · {new Date(h.at).toLocaleString()} ·{' '}
                      {
                        (
                          {
                            add: '添加',
                            remove: '移除',
                            used: '标记使用',
                            note: '备注',
                            label: '补标',
                            settings: '设置',
                            sync: '同步',
                            rename: '改名',
                          } as Record<string, string>
                        )[h.action]
                      }{' '}
                      · {h.count} 词{' '}
                      <small>
                        {h.words.join('、')} {h.added.length ? `新增 ${h.added.join('、')}` : ''}{' '}
                        {h.removed.length ? `退出 ${h.removed.join('、')}` : ''}
                      </small>
                    </p>
                  ))}
                </details>
              </>
            )}
            <div className="kw-line">
              <input
                placeholder="查找库内原词"
                value={word}
                onChange={(e) => {
                  find(e.target.value);
                  go(0);
                }}
              />
              <button disabled={!page} onClick={() => go(page - 1)}>
                上一页
              </button>
              <span>
                {page + 1} / {Math.max(1, Math.ceil(words.length / 20))}
              </span>
              <button disabled={(page + 1) * 20 >= words.length} onClick={() => go(page + 1)}>
                下一页
              </button>
              {r.mine && words.length > 0 && (
                <button
                  disabled={disabled}
                  onClick={() => {
                    if (window.confirm('仅发送本页最多 20 个词给个人模型进行分类，可能产生费用。'))
                      send(r, 'label', { words: words.slice(page * 20, page * 20 + 20) });
                  }}
                >
                  AI 补标本页
                </button>
              )}
            </div>
            {words.slice(page * 20, page * 20 + 20).map((w) => (
              <div key={w} className="kw-word">
                <b>{w}</b>
                <small>
                  {m.labels?.[w]} {m.notes?.[w]} {m.used?.[w] && new Date(m.used[w]).toLocaleDateString()}
                </small>
                {r.mine && (
                  <>
                    <button
                      disabled={disabled}
                      onClick={() => {
                        const note = window.prompt('关键词备注', m.notes?.[w]);
                        if (note !== null) send(r, 'note', { note, words: [w] });
                      }}
                    >
                      备注
                    </button>
                    <button disabled={disabled} onClick={() => send(r, 'used', { words: [w] })}>
                      标记使用
                    </button>
                  </>
                )}
              </div>
            ))}
          </>
        )}
      </section>
    </div>
  );
}
