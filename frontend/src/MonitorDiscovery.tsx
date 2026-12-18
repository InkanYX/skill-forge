import { useEffect, useRef, useState } from 'react';
import ResearchRecordScope from './ResearchRecordScope';
import { apiFetch } from './apiFetch';
import './monitor-discovery.css';
import MonitorBrowserSession, { type BrowserSessionInfo } from './MonitorBrowserSession';

type Settings = {brands:string[];keywords:string[];exclusions:string[];postal_code:string;max_pages:number;max_products:number;brand_stores?:Record<string,string>};
type Item = {item_id:string;title:string;brand:string;url:string;image?:string;price?:string;currency?:string;status:string;reason:string;verified_at?:string;sources:string[];already_monitored:boolean};
type Job = {owner_id:string;author:string;can_manage:boolean;id:string;status:string;settings:Settings;created_at:string;error:string;result:{browser_session?:BrowserSessionInfo;items?:Item[];item_count?:number;pages_scanned?:number;stage?:string;warnings?:string[];verification_count?:number;scans?:{brand:string;keyword:string;pages:number;reason:string;route?:string;route_note?:string;store_url?:string}[];delivery_context?:{status:string;actual_text?:string};verification?:{challenge_id:string;message:string;expires_at:string}}};
const base='/api/competitor-monitor/discoveries';
const active=(j?:Job)=>!!j&&['queued','running','waiting_for_verification'].includes(j.status);
const labels:Record<string,string>={queued:'等待开始',running:'正在发现',waiting_for_verification:'等待人工验证',succeeded:'扫描完成',partial:'部分完成',failed:'发现失败',cancelled:'已停止',matched:'品牌已核实',review:'待人工确认',excluded:'已排除',unverified:'详情未核实'};
const split=(v:string)=>v.split(/[\n,，;；]+/).map(s=>s.trim()).filter(Boolean);
async function request<T>(path:string,method='GET',body?:unknown):Promise<T>{
  const res=await apiFetch(base+path,{method,cache:'no-store',...(body===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
  if(!res.ok){const value=await res.json().catch(()=>({}));throw new Error(typeof value.detail==='string'?value.detail:Array.isArray(value.detail)?value.detail.map((v:{msg:string})=>v.msg).join('；'):'操作失败，请稍后再试。');}
  return res.json();
}

export default function MonitorDiscovery({onImported}:{onImported:()=>void}){
  const [jobs,setJobs]=useState<Job[]>([]),[id,setId]=useState('');
  const [scope,setScope]=useState<'mine'|'team'>('mine'),[ownerId,setOwnerId]=useState('');
  const scopeKey=scope+'|'+ownerId,scopeRef=useRef(scopeKey);scopeRef.current=scopeKey;
  const [brands,setBrands]=useState(''),[keywords,setKeywords]=useState(''),[exclusions,setExclusions]=useState('');
  const [pages,setPages]=useState(3),[limit,setLimit]=useState(60);
  const [selected,setSelected]=useState<string[]>([]),[filter,setFilter]=useState('all'),[search,setSearch]=useState('');
  const [busy,setBusy]=useState(false),[loading,setLoading]=useState(true),[error,setError]=useState(''),[message,setMessage]=useState('');
  const mounted=useRef(true),busyRef=useRef(false),idRef=useRef('');
  const job=jobs.find(j=>j.id===id)||jobs[0],items=job?.result.items||[];
  const pending=jobs.some(j=>j.can_manage&&active(j)),isActive=active(job);
  async function refresh(){const requested=idRef.current,key=scopeKey;const list=await request<Job[]>('?scope='+scope+'&owner_id='+encodeURIComponent(ownerId)+(requested?'&detail_id='+requested:''));if(mounted.current&&idRef.current===requested&&scopeRef.current===key)setJobs(list);}
  useEffect(()=>{mounted.current=true;refresh().catch(e=>setError(e.message)).finally(()=>setLoading(false));const timer=window.setInterval(()=>{if(!document.hidden)refresh().catch(()=>{});},3500);return()=>{mounted.current=false;clearInterval(timer);};},[scopeKey]);
  async function act(work:()=>Promise<void>){if(busyRef.current)return;busyRef.current=true;setBusy(true);setError('');setMessage('');try{await work();}catch(e){setError(e instanceof Error?e.message:'操作失败');}finally{busyRef.current=false;setBusy(false);}}
  async function start(){await act(async()=>{const brandList=Array.from(new Set(split(brands)));const created=await request<Job>('','POST',{brands:brandList,keywords:split(keywords),exclusions:split(exclusions),max_pages:pages,max_products:limit});setScope('mine');setOwnerId('');idRef.current=created.id;setId(created.id);setSelected([]);setJobs(old=>scope==='mine'? [created,...old]:[created]);setMessage('发现任务已创建：先搜索关键词，再在左侧 Brand 选择品牌，筛选后核实商品；关闭此页面仍会继续。');});}
  async function command(action:'cancel'|'continue'){if(!job)return;await act(async()=>{await request('/'+job.id+'/control','POST',{action,challenge_id:job.result.verification?.challenge_id||null});await refresh();setMessage(action==='cancel'?'已请求停止，已发现的商品会保留。':'已通知后台核实验证结果。');});}
  const eligible=(item:Item)=>!!job?.can_manage&&!!item.verified_at&&['matched','review'].includes(item.status)&&!item.already_monitored;
  const visible=items.filter(i=>(filter==='all'||filter==='available'&&eligible(i)||i.status===filter)&&[i.title,i.brand,i.item_id].join(' ').toLowerCase().includes(search.toLowerCase()));
  const available=visible.filter(eligible);
  function toggle(item:Item){setSelected(old=>old.includes(item.item_id)?old.filter(v=>v!==item.item_id):[...old,item.item_id]);}
  async function importSelected(){if(!job)return;await act(async()=>{const result=await request<{created:string[];skipped:string[]}>('/'+job.id+'/import','POST',{item_ids:selected});setSelected([]);await refresh();onImported();setMessage(`已加入 ${result.created.length} 个监控，跳过 ${result.skipped.length} 个已有商品。请在「我的监控」逐项试运行后开启定时。`);});}
  async function exportCsv(){if(!job)return;await act(async()=>{const res=await apiFetch(base+'/'+job.id+'/export?scope='+scope);if(!res.ok)throw new Error('导出失败');const url=URL.createObjectURL(await res.blob());const link=document.createElement('a');link.href=url;link.download='Walmart品牌发现.csv';link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000);});}
  function reuse(){if(!job)return;setBrands(job.settings.brands.join('\n'));setKeywords(job.settings.keywords.join('\n'));setExclusions(job.settings.exclusions.join('\n'));setPages(job.settings.max_pages);setLimit(job.settings.max_products);setMessage('已填入本次条件，可调整后再次发现。');}
  return <div className="cm-discovery">
    <div className="cm-discovery-intro"><div><span className="cm-eyebrow">DISCOVER / REVIEW / WATCH</span><h2>从品牌，找到值得关注的商品。</h2><p>搜索品牌与关键词，核实商品详情，再把你选择的链接加入监控。</p></div><span className="cm-discovery-site">Walmart <small>美国站</small></span></div>
    {error&&<p className="cm-alert" role="alert">{error}</p>}{message&&<p className="cm-feedback" role="status">{message}</p>}
    <ResearchRecordScope endpoint="/api/competitor-monitor/discoveries" scope={scope} ownerId={ownerId} disabled={busy} onChange={(next,account)=>{scopeRef.current=next+'|'+account;idRef.current='';setId('');setJobs([]);setSelected([]);setScope(next);setOwnerId(account);}}/>
    <div className="cm-discovery-workspace"><aside>
      <form className="cm-discovery-form" onSubmit={e=>{e.preventDefault();start();}}><h3><span>01</span> 发现条件</h3>
        <label>品牌<textarea aria-label="品牌" required rows={2} placeholder="例如：品牌 A，每行一个，最多 3 个" value={brands} onChange={e=>setBrands(e.target.value)}/></label>
        <div className="cm-discovery-strategy"><strong>关键词搜索 → Brand 筛选 → 商品核实</strong><p>先在 Walmart 搜索关键词，再在左侧 Brand 中选择指定品牌，筛选生效后抓取商品。找不到品牌时会明确提示。</p></div>
        <label>商品关键词<textarea required rows={2} placeholder="例如：carport，每行一个，最多 3 个" value={keywords} onChange={e=>setKeywords(e.target.value)}/><small>每个关键词分别搜索，再逐个筛选所填品牌。请使用商品标题中常见的英文品类词。</small></label>
        <label>排除词（选填）<input value={exclusions} placeholder="例如：replacement, cover only" onChange={e=>setExclusions(e.target.value)}/></label>
        <div className="cm-discovery-limits"><label>每组最多页数<input type="number" min={1} max={10} required value={pages} onChange={e=>setPages(Number(e.target.value))}/></label><label>核实商品上限<input type="number" min={1} max={200} required value={limit} onChange={e=>setLimit(Number(e.target.value))}/></label></div>
        <button className="cm-primary" disabled={busy||pending||loading}>开始发现链接 ↗</button><p className="cm-muted">每次最多核实 200 件；分页、地区与访问限制可能影响覆盖，不保证品牌全量商品。</p>
      </form>
      <div className="cm-discovery-history"><h3>发现记录 <small>最近 30 次</small></h3>{jobs.map(j=><button key={j.id} aria-current={job?.id===j.id?'page':undefined} onClick={()=>{idRef.current=j.id;setId(j.id);setSelected([]);setFilter('all');setSearch('');setMessage('');refresh().catch(e=>setError(e.message));}}><strong>{j.settings.brands.join(' / ')}</strong><small>{j.author}</small><span>{labels[j.status]} · {j.result.item_count??j.result.items?.length??0} 件</span><small>{new Date(j.created_at).toLocaleString('zh-CN',{hour12:false})}</small></button>)}{!loading&&!jobs.length&&<p className="cm-muted">首次发现后，记录将保存在这里。</p>}</div>
    </aside><section className="cm-discovery-results" aria-label="品牌发现结果">
      {!job?<div className="cm-welcome"><span>02 / 审核发现</span><h2>先发现，再纳入观察。</h2><p>结果会展示商品图片、品牌、链接和核实状态。候选列表不会自动开启监控，你可以筛选、导出和批量选择。</p></div>:<>
        <header><div><span className="cm-eyebrow">{labels[job.status]}</span><h3>{job.settings.brands.join(' / ')}</h3><p>{job.author} · {job.result.stage||'等待后台开始'} · 已扫描 {job.result.pages_scanned||0} 页</p></div><div className="cm-actions"><button disabled={busy} onClick={reuse}>复用条件</button><button disabled={busy||!items.length} onClick={exportCsv}>导出结果</button>{job.can_manage&&isActive&&<button disabled={busy} onClick={()=>command('cancel')}>停止发现</button>}</div></header>
        {isActive&&<div className="cm-discovery-progress" role="progressbar" aria-label="发现进行中"><span/></div>}
        {job.error&&<p className="cm-alert">{job.error}</p>}
        <MonitorBrowserSession session={job.result.browser_session}/>
        {!!job.result.scans?.length&&<div className="cm-discovery-routes" aria-label="本次搜索路径">{job.result.scans.map((scan,index)=><div key={index}><strong>{scan.brand} · {scan.keyword||'全部商品'}</strong><span>{scan.route==='keyword_brand_filter'?'关键词搜索＋左侧 Brand 筛选':scan.route==='homepage_search'?'首页组合搜索（历史策略）':scan.route==='brand_store'?'品牌店铺（历史策略）':scan.route==='brand_filter'?'品牌筛选（历史策略）':'历史搜索'}</span><p>{scan.route_note||'未记录详细路径'}</p>{scan.store_url&&<a href={scan.store_url} target="_blank" rel="noreferrer">查看历史品牌店铺 ↗</a>}</div>)}</div>}
        {job.can_manage&&job.result.verification&&job.status==='waiting_for_verification'&&<section className="cm-verification"><div><h3>请在服务器 Chrome 完成人工验证</h3><p>{job.result.verification.message}</p><small>完成后点击继续；最多等待 10 分钟。</small></div><button disabled={busy} className="cm-primary" onClick={()=>command('continue')}>我已完成验证，继续发现</button></section>}
        <p className="cm-tip">Walmart 使用当前页面地区，不设置或校验邮编。搜索展示价不含运费，不作为监控价格基准。</p>
        <div className="cm-discovery-counts"><div><strong>{items.filter(i=>i.status==='matched').length}</strong><span>品牌已核实</span></div><div><strong>{items.filter(i=>i.status==='review'||i.status==='unverified').length}</strong><span>需要确认</span></div><div><strong>{items.filter(i=>i.already_monitored).length}</strong><span>已在我的监控</span></div></div>
        <div className="cm-discovery-toolbar"><input aria-label="搜索发现商品" placeholder="搜索商品 / 品牌 / ID" value={search} onChange={e=>setSearch(e.target.value)}/><select aria-label="筛选发现状态" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部结果</option><option value="matched">品牌已核实</option><option value="review">待人工确认</option><option value="unverified">详情未核实</option><option value="excluded">已排除</option><option value="available">可加入监控</option></select></div>
        <div className="cm-discovery-selection"><label><input type="checkbox" aria-label="选择当前筛选可加入商品" disabled={isActive||!available.length} checked={!!available.length&&available.every(i=>selected.includes(i.item_id))} onChange={e=>setSelected(old=>e.target.checked?Array.from(new Set([...old,...available.map(i=>i.item_id)])):old.filter(v=>!available.some(i=>i.item_id===v)))}/> 选择当前筛选</label><span>已选 {selected.length} 件</span><button className="cm-primary" disabled={busy||!job.can_manage||isActive||!selected.length} onClick={importSelected}>加入我的监控（{selected.length}）</button></div>
        {isActive&&<p className="cm-muted">结果实时保存。完成或停止发现后，即可勾选并加入监控。</p>}
        <div className="cm-discovery-items">{visible.map(item=><article key={item.item_id} className={selected.includes(item.item_id)?'is-selected':''}><label className="cm-discovery-pick"><input type="checkbox" aria-label={'选择 '+item.item_id} checked={selected.includes(item.item_id)} disabled={isActive||!eligible(item)} onChange={()=>toggle(item)}/></label><div className="cm-discovery-image">{item.image?<img src={item.image} alt="" loading="lazy" referrerPolicy="no-referrer"/>:<span>暂无预览</span>}</div><div className="cm-discovery-item-body"><small>{item.brand||'品牌待核实'} · {item.item_id}</small><a href={item.url} target="_blank" rel="noreferrer">{item.title||item.item_id} ↗</a><p>{item.currency==='USD'&&item.price?'$'+item.price:'未读取展示价'}<span className={'cm-discovery-badge '+item.status}>{labels[item.status]}</span>{item.already_monitored&&<span className="cm-discovery-badge">已在监控</span>}</p><small>{item.reason}</small><details><summary>发现来源 · {item.sources.length}</summary>{item.sources.map((url,index)=><a key={url} href={url} target="_blank" rel="noreferrer">搜索来源 {index+1} ↗</a>)}</details></div></article>)}</div>
        {!visible.length&&<p className="cm-empty">{isActive?'正在等待商品结果…':'本次没有符合筛选的商品。可调整关键词或扫描范围再次发现。'}</p>}
        {!!job.result.scans?.length&&<details className="cm-discovery-coverage"><summary>扫描范围与覆盖说明</summary>{job.result.scans.map((scan,index)=><p key={index}>{scan.brand} / {scan.keyword||'全部关键词'} · {scan.pages} 页 · {scan.reason||'扫描中'}</p>)}{Array.from(new Set(job.result.warnings||[])).map(w=><p key={w}>{w}</p>)}<p>以上是本次已发现链接，不代表品牌全部在售商品。未能读取详情的商品不能直接加入监控。</p></details>}
      </>}
    </section></div>
  </div>;
}
