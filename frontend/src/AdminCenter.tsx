import { useCallback, useEffect, useState } from 'react';
import { apiFetch } from './apiFetch';
import type { User } from './authApi';
import './admin-center.css';

type Page<T> = {items: T[]; total: number; page: number};
type Task = {id: string; kind: string; owner_id: string; title: string; status: string; created_at: string; updated_at: string};
type Content = {id: string; owner_id: string; title?: string; status?: string; hidden: boolean; reason: string};
type Override = {concurrency?: number; daily_images?: number; daily_research?: number};
type Policy = {revision: number; global_concurrency: number; account_concurrency: number; daily_images: number;
  daily_research: number; global_daily_images: number; global_daily_research: number; accounts: Record<string, Override>};
type Integration = {id: string; configured: boolean; enabled: boolean; revision: number; source: string};
type Audit = {id: string; actor_id: string; action: string; target: string; created_at: string};
const states: Record<string, string> = {queued:'排队中', running:'执行中', succeeded:'已完成', failed:'失败',
  unknown:'结果待确认', cancelled:'已取消', paused:'已暂停', waiting_images:'等待图片', active:'已采用', candidate:'候选', disabled:'停用'};
const actions: Record<string, string> = {'policy.update':'调整并发与额度', 'task.cancel':'取消排队任务', 'content.hide':'下架团队内容',
  'content.restore':'恢复团队内容', 'integration.update':'更新公共 MCP', 'member.create':'新增成员', 'member.update':'修改成员', 'member.reset_password':'重置成员密码'};
const time = (value: string) => new Date(value).toLocaleString('zh-CN', {hour12:false});

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await apiFetch('/api/admin/' + path, {cache:'no-store', signal:AbortSignal.timeout(15000),
    ...(body !== undefined ? {method:path.endsWith('/cancel')?'POST':'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {})});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : Array.isArray(data.detail)
    ? data.detail.map((item:{msg:string})=>item.msg.replace(/^Value error,\s*/, '')).join('；') : '请求未完成，请检查输入后重试。');
  return data;
}

function Pagination({page, total, size=30, change}: {page:number;total:number;size?:number;change:(page:number)=>void}) {
  return <div className="admin-pagination"><span>共 {total} 项 · 第 {page} 页</span><button disabled={page===1} onClick={()=>change(page-1)}>上一页</button><button disabled={page*size>=total} onClick={()=>change(page+1)}>下一页</button></div>;
}

export default function AdminCenter() {
  const [tab,setTab] = useState('tasks');
  const [users,setUsers] = useState<User[]>([]);
  const [error,setError] = useState('');
  useEffect(()=>{request<User[]>('users').then(setUsers).catch(e=>setError(e.message));},[]);
  const name = (id:string) => users.find(user=>user.id===id)?.display_name || id || '本地任务';
  return <div className="admin-center">
    <section className="admin-hero"><div><span className="admin-eyebrow">TEAM OPERATIONS</span><h1>管理中心</h1><p>掌握团队进度，让创作有序进行。</p></div><a className="button-secondary" href="#/members">管理团队成员 ↗</a></section>
    <nav className="admin-tabs" aria-label="管理中心分类">{[['tasks','全站任务'],['policy','并发与额度'],['content','团队内容'],['integrations','团队数据源'],['audit','操作记录']].map(([id,label])=><button key={id} className={tab===id?'selected':''} aria-current={tab===id?'page':undefined} onClick={()=>setTab(id)}>{label}</button>)}</nav>
    {error&&<p className="feedback" role="alert">{error}</p>}
    {tab==='tasks'&&<Tasks users={users} name={name}/>}
    {tab==='policy'&&<Limits users={users} name={name}/>}
    {tab==='content'&&<Contents name={name}/>}
    {tab==='integrations'&&<Integrations/>}
    {tab==='audit'&&<Audits name={name}/>}
  </div>;
}

function Tasks({users,name}:{users:User[];name:(id:string)=>string}) {
  const [kind,setKind]=useState('image'), [status,setStatus]=useState(''), [owner,setOwner]=useState('');
  const [page,setPage]=useState(1), [data,setData]=useState<Page<Task>>(), [error,setError]=useState(''), [notice,setNotice]=useState(''), [busy,setBusy]=useState('');
  const load=useCallback(async()=>{try{setData(await request<Page<Task>>(`center/tasks?${new URLSearchParams({kind,status,owner,page:String(page)})}`));setError('');}catch(e){setError((e as Error).message);}},[kind,status,owner,page]);
  useEffect(()=>{setData(undefined);void load();const timer=window.setInterval(()=>void load(),15000);return()=>clearInterval(timer);},[load]);
  async function cancel(item:Task){
    if(!window.confirm('取消这项排队任务？已开始执行的任务会继续完成。'))return;
    setBusy(item.id);setNotice('');try{await request(`center/tasks/${kind}/${item.id}/cancel`,{});setNotice('已取消排队任务。');await load();}catch(e){setError((e as Error).message);}finally{setBusy('');}
  }
  return <section className="admin-panel"><div className="section-heading"><div><h2>全站任务</h2><p>每 15 秒刷新。仅排队任务支持取消，正在执行的请求保留结果。</p></div><button onClick={()=>void load()}>刷新</button></div>
    <div className="admin-filters"><label>任务类型<select value={kind} onChange={e=>{setKind(e.target.value);setPage(1);}}>{[['image','图片生成'],['analysis','产品分析 / 策划'],['agent','创作助手'],['research','市场调研']].map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
    <label>状态<select value={status} onChange={e=>{setStatus(e.target.value);setPage(1);}}><option value="">全部状态</option>{Object.entries(states).slice(0,8).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
    <label>所属成员<select value={owner} onChange={e=>{setOwner(e.target.value);setPage(1);}}><option value="">全部成员</option>{users.map(u=><option key={u.id} value={u.id}>{u.display_name}</option>)}</select></label></div>
    {error&&<p className="feedback" role="alert">{error}</p>}{notice&&<p className="admin-success" role="status">{notice}</p>}
    {!data?<p role="status">正在读取任务…</p>:<><div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>任务</th><th>成员</th><th>状态</th><th>更新时间</th><th>操作</th></tr></thead><tbody>{data.items.map(t=><tr key={t.id}><td><strong>{t.title||'图片任务'}</strong><small>{t.id}</small></td><td>{name(t.owner_id)}</td><td><span className={`admin-status ${t.status}`}>{states[t.status]||t.status}</span></td><td>{time(t.updated_at)}</td><td>{t.status==='queued'?<button disabled={!!busy} onClick={()=>void cancel(t)}>{busy===t.id?'取消中…':'取消排队'}</button>:<span className="admin-muted">—</span>}</td></tr>)}</tbody></table>{!data.items.length&&<p className="admin-empty">当前筛选下没有任务。</p>}</div><Pagination page={page} total={data.total} change={setPage}/></>}
  </section>;
}

function Limits({users,name}:{users:User[];name:(id:string)=>string}) {
  const [value,setValue]=useState<Policy>(), [usage,setUsage]=useState<{day:string;items:{owner_id:string;kind:string;attempts:number}[]}>();
  const [error,setError]=useState(''), [notice,setNotice]=useState(''), [busy,setBusy]=useState(false);
  useEffect(()=>{Promise.all([request<Policy>('center/policy'),request<typeof usage>('center/usage')]).then(([p,u])=>{setValue(p);setUsage(u);}).catch(e=>setError(e.message));},[]);
  async function save(){setBusy(true);setError('');setNotice('');try{setValue(await request<Policy>('center/policy',value));setNotice('设置已保存，对后续调度和调用生效。');}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  const fields: [keyof Omit<Policy,'revision'|'accounts'>,string,number,number][]=[['global_concurrency','全局图片并发',1,12],['account_concurrency','默认账号图片并发',1,12],['global_daily_images','团队每日图片调用上限',0,1000000],['global_daily_research','团队每日调研调用上限',0,1000000],['daily_images','默认账号每日图片调用上限',0,100000],['daily_research','默认账号每日调研调用上限',0,100000]];
  const used=(owner:string,kind:string)=>usage?.items.filter(i=>i.owner_id===owner&&i.kind===kind).reduce((n,i)=>n+i.attempts,0)||0;
  return <section className="admin-panel"><div className="section-heading"><div><h2>并发与额度</h2><p>每日额度按北京时间重置，0 表示不限。降低并发后，现有请求继续完成。</p></div><button className="button-primary" disabled={!value||busy} onClick={()=>void save()}>{busy?'保存中…':'保存设置'}</button></div>
    {error&&<p className="feedback" role="alert">{error}</p>}{notice&&<p className="admin-success" role="status">{notice}</p>}
    {value&&<><div className="admin-policy-grid">{fields.map(([key,label,min,max])=><label key={key}>{label}<input type="number" min={min} max={max} required value={value[key]} onChange={e=>{setValue({...value,[key]:Number(e.target.value)});setNotice('');}}/></label>)}</div>
    <div className="admin-callout">次数按接口调用前的额度预留统计，失败重试也占用次数，缓存复用不占用。服务商实际扣费以服务商账单为准。今日用量从本功能启用后开始统计。</div>
    <h3>成员单独设置 <small>留空继承默认值 · 今日 {usage?.day}</small></h3><div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>成员</th><th>图片并发</th><th>每日图片</th><th>每日调研</th><th>今日图片 / 调研</th></tr></thead><tbody>{users.map(u=><tr key={u.id}><td>{name(u.id)}</td>{(['concurrency','daily_images','daily_research'] as const).map(key=><td key={key}><input aria-label={`${u.display_name} ${key==='concurrency'?'并发':key==='daily_images'?'每日图片':'每日调研'}`} className="admin-number" type="number" min={key==='concurrency'?1:0} max={key==='concurrency'?12:100000} placeholder="继承" value={value.accounts[u.id]?.[key]??''} onChange={e=>{const next={...value.accounts[u.id]};if(e.target.value==='')delete next[key];else next[key]=Number(e.target.value);setValue({...value,accounts:{...value.accounts,[u.id]:next}});setNotice('');}}/></td>)}<td>{used(u.id,'image')} / {used(u.id,'research')}</td></tr>)}</tbody></table></div></>}
  </section>;
}

function Contents({name}:{name:(id:string)=>string}) {
  const [kind,setKind]=useState('project'),[page,setPage]=useState(1),[data,setData]=useState<Page<Content>>();
  const [reasons,setReasons]=useState<Record<string,string>>({}),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState('');
  const load=useCallback(async()=>{try{setData(await request<Page<Content>>(`center/content?kind=${kind}&page=${page}`));setError('');}catch(e){setError((e as Error).message);}},[kind,page]);
  useEffect(()=>{setData(undefined);void load();},[load]);
  async function toggle(item:Content){const reason=reasons[item.id]?.trim();if(!reason){setError('请填写本次下架或恢复的原因。');return;}setBusy(item.id);try{await request(`center/content/${kind}/${item.id}`,{hidden:!item.hidden,reason});setNotice(item.hidden?'已恢复团队可见。':'已下架；作者的原始资料仍保留。');await load();}catch(e){setError((e as Error).message);}finally{setBusy('');}}
  return <section className="admin-panel"><div className="section-heading"><div><h2>团队内容管理</h2><p>下架内容将停止团队展示和经验引用，保留作者资料，随时可以恢复。</p></div><label>内容类型<select value={kind} onChange={e=>{setKind(e.target.value);setPage(1);setNotice('');}}><option value="project">共享项目</option><option value="case">完整案例</option><option value="experience">作图经验</option></select></label></div>
    {error&&<p className="feedback" role="alert">{error}</p>}{notice&&<p className="admin-success" role="status">{notice}</p>}
    {!data?<p>正在读取内容…</p>:<><div className="admin-content-list">{data.items.map(item=><article key={item.id} className="admin-content-row"><div><strong>{item.title||'作图经验'}</strong><small>{name(item.owner_id)} · {item.id}</small>{item.reason&&<small>上次操作原因：{item.reason}</small>}</div><span className={`admin-status ${item.hidden?'paused':'succeeded'}`}>{item.hidden?'已下架':'未下架'}</span><input aria-label={`操作原因 ${item.id}`} placeholder="填写本次操作原因" maxLength={300} value={reasons[item.id]||''} onChange={e=>setReasons({...reasons,[item.id]:e.target.value})}/><button disabled={!!busy} onClick={()=>void toggle(item)}>{busy===item.id?'处理中…':item.hidden?'恢复展示':'下架'}</button></article>)}</div>{!data.items.length&&<p className="admin-empty">暂无此类团队内容。</p>}<Pagination page={page} total={data.total} change={setPage}/></>}
  </section>;
}

function Integrations(){
  const [items,setItems]=useState<Integration[]>(),[keys,setKeys]=useState<Record<string,string>>({}),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState('');
  const load=useCallback(async()=>setItems((await request<{items:Integration[]}>('center/integrations')).items),[]);
  useEffect(()=>{load().catch(e=>setError(e.message));},[load]);
  async function save(item:Integration,enabled:boolean){setBusy(item.id);setError('');setNotice('');try{await request(`center/integrations/${item.id}`,{revision:item.revision,enabled,...(keys[item.id]?.trim()?{api_key:keys[item.id].trim()}:{})});setKeys(prev=>({...prev,[item.id]:''}));await load();setNotice('公共连接已更新，下次调研调用生效。');}catch(e){setError((e as Error).message);}finally{setBusy('');}}
  return <section className="admin-panel"><div className="section-heading"><div><h2>团队数据源</h2><p>团队统一使用。密钥加密保存，页面只显示配置状态。</p></div></div>{error&&<p className="feedback" role="alert">{error}</p>}{notice&&<p className="admin-success" role="status">{notice}</p>}
    <div className="admin-integration-grid">{items?.map(item=><article className="admin-integration" key={item.id}><span className="admin-eyebrow">SHARED CONNECTION</span><h3>{{sellersprite:'卖家精灵 MCP',xiyou:'西柚洞察 MCP',youtube:'YouTube Data API',brave:'Brave Search（可选）'}[item.id]||item.id}</h3><p><span className={`admin-status ${item.configured?'succeeded':'paused'}`}>{item.configured?'已配置':item.enabled?'未配置':'已停用'}</span> · {item.source==='environment'?'现有环境配置':'管理中心配置'}</p><label>新密钥<input type="password" autoComplete="new-password" placeholder="留空保留现有密钥" value={keys[item.id]||''} onChange={e=>setKeys({...keys,[item.id]:e.target.value})}/></label><div className="admin-actions"><button className="button-primary" disabled={!!busy} onClick={()=>void save(item,true)}>保存并启用</button><button disabled={!!busy||!item.enabled} onClick={()=>void save(item,false)}>停用</button></div></article>)}</div><p className="admin-muted">连接状态表示密钥已配置；保存不会发起调研或扣费。YouTube 用于视频与评论；Brave 用于发现站外链接，未配置时尝试公开搜索。个人模型 API Key 仍由各账号自行管理。</p>
  </section>;
}

function Audits({name}:{name:(id:string)=>string}){
  const [page,setPage]=useState(1),[data,setData]=useState<Page<Audit>>(),[error,setError]=useState('');
  useEffect(()=>{setData(undefined);request<Page<Audit>>(`center/audit?page=${page}`).then(setData).catch(e=>setError(e.message));},[page]);
  return <section className="admin-panel"><div className="section-heading"><div><h2>管理员操作记录</h2><p>记录执行人、操作对象和时间，保留责任归属。</p></div></div>{error&&<p className="feedback" role="alert">{error}</p>}{data?<><div className="admin-table-scroll"><table className="admin-table"><thead><tr><th>时间</th><th>管理员</th><th>操作</th><th>对象</th></tr></thead><tbody>{data.items.map(item=><tr key={item.id}><td>{time(item.created_at)}</td><td>{name(item.actor_id)}</td><td>{actions[item.action]||item.action}</td><td><small>{item.target}</small></td></tr>)}</tbody></table></div>{!data.items.length&&<p className="admin-empty">尚无操作记录。</p>}<Pagination page={page} total={data.total} change={setPage}/></>:<p>正在读取记录…</p>}</section>;
}
