import { useEffect, useRef, useState } from 'react';
import { apiFetch } from './apiFetch';
import './historical-ads.css';
import {Operations, views} from './HistoricalOperations';

type Metrics=Record<string,number|null>;
type Batch={id:string;filename:string;store:string;kind:string;size:number;received:number;status:string;rows:number;rejected:number;error:string;created_at:string;
  settings:Record<string,unknown>;summary:{dedup?:{version:number;included_rows:number;duplicate_rows:number;contained_rows:number;overlap_rows:number;overlap_groups:number;missing_product_rows:number;missing_scope_rows:number};cross_month_rows?:number;errors?:{row:number;message:string}[];scopes?:{start:string;end:string;marketplace:string;currency:string}[]}};
type Options={max_file:number;chunk_size:number;currencies:string[];marketplaces:string[];accounts:string[];stores:string[];fields:Record<string,string[]>};
type Analysis={totals:Metrics;rows:number;items:{name:string;store:string;account:string;marketplace:string;rows:number;metrics:Metrics}[];total:number;
  trend:{month:string;metrics:Metrics}[];cross_month_rows:number;currency:string;note:string;
  trend_period:string;trend_excluded_rows:number;search:{q:string;match_mode:'exact'|'broad'};dedup:{mode:string;raw_rows:number;duplicate:number;contained:number;overlap:number;unreviewed:number}};
type Preview={headers:string[];mapping:Record<string,number>;missing:string[];samples:string[][];sheets?:string[]};
type Relation={id:number;account:string;marketplace:string;asin:string;seller_sku:string;spu:string;product_name:string;category:string;start:string;end:string};
type Fact={row:number;term:string;asin:string;sku:string;campaign:string;start:string;end:string;dedup_status:string;dedup_reference:number|null;details:Record<string,string>;relation:{status:string;spu:string;hints:string[];candidates:string[]}};
const MAX=1536*1024*1024;
const labels:Record<string,string>={impressions:'展示量',clicks:'点击量',spend:'花费',purchases:'购买量',sales:'广告销售额',units:'已售数量',ctr:'点击率',cpc:'CPC',cvr:'购买率',acos:'ACOS',roas:'ROAS'};
const statuses:Record<string,string>={uploading:'上传未完成',ready:'待识别',queued:'排队中',processing:'正在处理',review:'待确认',active:'已计入分析',archived:'已归档',failed:'处理失败',duplicate:'重复文件',interrupted:'处理中断'};
function format(n:number|null|undefined,key=''){return n==null?'—':['ctr','cvr','acos'].includes(key)?(n*100).toFixed(2)+'%':n.toLocaleString('zh-CN',{maximumFractionDigits:['impressions','clicks'].includes(key)?0:2});}
function size(n:number){return n>=1024**3?(n/1024**3).toFixed(2)+' GiB':(n/1024**2).toFixed(1)+' MiB';}
async function signature(file:File){
  let a=2166136261,b=5381;
  for(const part of [file.slice(0,65536),file.slice(Math.max(0,file.size-65536))]){
    for(const byte of new Uint8Array(await part.arrayBuffer())){a=Math.imul(a^byte,16777619)>>>0;b=(Math.imul(b,33)^byte)>>>0;}
  }
  return [file.size,file.lastModified,a,b].join(':');
}
async function request<T>(path:string,method='GET',body?:unknown):Promise<T>{
  const response=await apiFetch('/api/historical-ads'+path,{method,cache:'no-store',headers:body!==undefined?{'Content-Type':'application/json'}:undefined,body:body!==undefined?JSON.stringify(body):undefined});
  const result=await response.json();if(!response.ok){const detail=result.detail;throw new Error(typeof detail==='string'?detail:detail?.message?(detail.message+(detail.conflicts?.length?' 涉及：'+detail.conflicts.map((v:{filename:string})=>v.filename).join('、'):'')):'请求失败，请核对输入或重试。');}return result as T;
}
const initial={asin:'',raw:true,trend_period:'year',currency:'EUR',stores:[] as string[],marketplaces:[] as string[],accounts:[] as string[],batch_ids:[] as string[],term_kinds:[] as string[],start:'',end:'',q:'',match_mode:'broad',group_by:'term',sort:'spend',page:1};
const dedupLabels:Record<string,string>={included:'正常计入',duplicate:'完全重复 · 不计入',contained:'已由长区间覆盖 · 不累加',overlap:'交叉或冲突待核 · 不计入',unreviewed:'尚未识别 · 不计入'};
const siteLabel=(value:string)=>value==='UNSPECIFIED'?'未标注站点':value;

export default function HistoricalAds(){
  const [view,setView]=useState('terms');
  const [tab,setTab]=useState('analysis'),[batches,setBatches]=useState<Batch[]>([]),[options,setOptions]=useState<Options>();
  const [batchPage,setBatchPage]=useState(1),[batchTotal,setBatchTotal]=useState(0),[epoch,setEpoch]=useState(0);
  const [error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false);
  const [uploading,setUploading]=useState(false),[progress,setProgress]=useState(''),[drag,setDrag]=useState(false);
  const pause=useRef(false),uploadLock=useRef(false),input=useRef<HTMLInputElement>(null);
  const [draft,setDraft]=useState(initial),[query,setQuery]=useState(initial),[data,setData]=useState<Analysis>(),[loading,setLoading]=useState(false);
  const [relations,setRelations]=useState<Relation[]>([]),[relationTotal,setRelationTotal]=useState(0),[relationPage,setRelationPage]=useState(1),[relationSearch,setRelationSearch]=useState('');
  const [selected,setSelected]=useState<Batch>(),[facts,setFacts]=useState<Fact[]>([]),[factPage,setFactPage]=useState(1);
  const [editing,setEditing]=useState<Batch>(),[preview,setPreview]=useState<Preview>(),[mapping,setMapping]=useState<Record<string,number>>({});
  const [sheet,setSheet]=useState(''),[encoding,setEncoding]=useState('auto'),[attribution,setAttribution]=useState('');
  const [store,setStore]=useState(''),[defaultSite,setDefaultSite]=useState('');
  const [factHeaders,setFactHeaders]=useState<string[]>([]),[factColumns,setFactColumns]=useState<string[]>([]),[factView,setFactView]=useState('raw');
  const [trendMetric,setTrendMetric]=useState('comparison');
  const [factStatus,setFactStatus]=useState(''),[factTotal,setFactTotal]=useState(0);
  const [confirming,setConfirming]=useState<Batch>(),[replaceIds,setReplaceIds]=useState<string[]>([]),[acceptRejected,setAcceptRejected]=useState(false),[confirmPeriod,setConfirmPeriod]=useState(false);
  const [activeImports,setActiveImports]=useState<{id:string;filename:string;kind:string;store:string}[]>([]);
  const [kind,setKind]=useState('ads');
  const currencyInitialized=useRef(false);
  function refresh(){setEpoch(e=>e+1);}
  useEffect(()=>{let live=true;Promise.all([request<Options>('/options'),request<{items:Batch[];total:number}>('/imports?page='+batchPage),request<{id:string;filename:string;kind:string;store:string}[]>('/active-imports')])
    .then(([o,b,active])=>{if(live){if(!currencyInitialized.current&&o.currencies.length){currencyInitialized.current=true;if(!o.currencies.includes(initial.currency)){const currency=o.currencies.includes('USD')?'USD':o.currencies[0];setDraft(v=>({...v,currency}));setQuery(v=>({...v,currency,page:1}));}}setOptions(o);setBatches(b.items);setBatchTotal(b.total);setActiveImports(active);}}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[epoch,batchPage]);
  useEffect(()=>{if(!batches.some(b=>['queued','processing'].includes(b.status)))return;let live=true;
    const timer=setInterval(()=>{request<{items:Batch[];total:number}>('/imports?page='+batchPage).then(b=>{if(live){setBatches(b.items);setBatchTotal(b.total);}}).catch(e=>{if(live)setError(e.message);});},3000);
    return()=>{live=false;clearInterval(timer);};},[batches,batchPage]);
  useEffect(()=>{if(tab!=='analysis'||!options||view!=='detail'){setLoading(false);return;}let live=true;setLoading(true);setData(undefined);request<Analysis>('/analyze','POST',query).then(d=>{if(live)setData(d);})
    .catch(e=>{if(live)setError(e.message);}).finally(()=>{if(live)setLoading(false);});return()=>{live=false;};},[query,epoch,tab,!!options,view]);
  useEffect(()=>{if(tab!=='relations')return;let live=true;request<{items:Relation[];total:number}>('/relations?'+new URLSearchParams({page:String(relationPage),q:relationSearch}))
    .then(d=>{if(live){setRelations(d.items);setRelationTotal(d.total);}}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[tab,epoch,relationPage,relationSearch]);
  useEffect(()=>{if(!selected)return;let live=true;request<{items:Fact[];headers:string[];total:number}>('/facts?'+new URLSearchParams({batch_id:selected.id,page:String(factPage),dedup_status:factStatus,include_relations:String(factView==='match')}))
    .then(d=>{if(live){setFacts(d.items);setFactHeaders(d.headers);setFactTotal(d.total);}}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[selected,factPage,factView,factStatus,epoch]);

  async function upload(files:File[],resume?:Batch){
    if(uploadLock.current)return;uploadLock.current=true;pause.current=false;setUploading(true);setError('');setTab('imports');
    const problems:string[]=[];
    try{
      for(let i=0;i<files.length;i++){
        const file=files[i];if(pause.current)break;
        try{
        if(!file.size)throw new Error('文件为空。');
        if(file.size>MAX)throw new Error(file.name+' 超过单文件 1.5 GB（1536 MiB）上限。');
        if(!/\.(csv|xlsx)$/i.test(file.name))throw new Error('仅支持 CSV、XLSX 文件。');
        if(resume&&(file.name!==resume.filename||file.size!==resume.size))throw new Error('请重新选择同名、同大小的原始文件。');
        const fileSignature=await signature(file);
        if(resume?.settings.upload_signature&&resume.settings.upload_signature!==fileSignature)throw new Error('原文件校验不一致，不能拼接续传；请重新选择原文件，或新建一次导入。');
        let batch=resume?await request<Batch>('/imports/'+resume.id):await request<Batch>('/imports','POST',{filename:file.name,size:file.size,kind,signature:fileSignature});
        while(batch.received<file.size&&!pause.current){
          setProgress(`${i+1}/${files.length} · ${file.name} · ${((batch.received/file.size)*100).toFixed(1)}%`);
          const response=await apiFetch('/api/historical-ads/imports/'+batch.id+'/chunk?offset='+batch.received,{method:'PUT',headers:{'Content-Type':'application/octet-stream'},signal:AbortSignal.timeout(180000),body:file.slice(batch.received,batch.received+(options?.chunk_size||8*1024**2))});
          const result=await response.json();if(!response.ok)throw new Error(result.detail||'上传中断，可重新选择原文件续传。');batch=result;
        }
        refresh();if(pause.current){setNotice('已暂停上传，原进度保留；选择同一原文件可续传。');break;}
        try{await request('/imports/'+batch.id+'/process','POST',{});setNotice('文件已进入后台处理队列，可以离开此页面。处理完成后请确认计入分析。');}
        catch(e){setNotice('文件已保存。请在导入记录中点击“识别与设置”，核对工作表、编码或字段。');problems.push(file.name+'：'+(e as Error).message);}
        }catch(e){problems.push(file.name+'：'+((e as Error).name==='TimeoutError'?'上传超时，原进度保留，可续传。':(e as Error).message));}
        if(problems.length)setError(problems.slice(0,10).join('；'));
      }
    }catch(e){setError((e as Error).message);}finally{setUploading(false);uploadLock.current=false;setProgress('');refresh();if(input.current)input.current.value='';}
  }
  async function act(action:()=>Promise<unknown>,message:string){setBusy(true);setError('');try{await action();setNotice(message);refresh();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  function settings(){return {mapping,sheet,encoding,attribution,store,default_marketplace:defaultSite};}
  async function inspect(){if(!editing)return;setBusy(true);setError('');try{const p=await request<Preview>('/imports/'+editing.id+'/preview','POST',settings());setPreview(p);setMapping(p.mapping);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  function openSettings(batch:Batch){setEditing(batch);setPreview(undefined);setMapping((batch.settings.mapping as Record<string,number>)||{});setSheet(String(batch.settings.sheet||''));setEncoding(String(batch.settings.encoding||'auto'));setAttribution(String(batch.settings.attribution||''));setStore(batch.store);setDefaultSite(String(batch.settings.default_marketplace||''));}
  function openFacts(batch:Batch){setSelected(batch);setFacts([]);setFactHeaders([]);setFactColumns([]);setFactView('raw');setFactPage(1);setFactStatus('');setFactTotal(batch.rows);}
  function focusTerm(term:string){
    const next={...query,q:term,match_mode:'exact',page:1};setDraft(next);setQuery(next);setError('');
    document.querySelector('.ha-chart-panel')?.scrollIntoView({behavior:'smooth',block:'start'});
  }
  const metrics=['impressions','clicks','spend','purchases','sales','units','ctr','cpc','cvr','acos','roas'];
  return <section className="ha-page" aria-labelledby="ha-title">
    <header className="ha-hero ha-compact"><h1 id="ha-title">历史广告分析</h1><span>{tab==='imports'?'单文件上限 1.5 GB · 分片上传':`已启用 ${activeImports.filter(b=>b.kind==='ads').length} 份广告报表`}</span></header>
    <nav className="ha-tabs" aria-label="历史广告导航">{[['analysis','搜索词分析'],['imports','数据导入'],['relations','历史对应关系']].map(([id,title])=><button key={id} aria-current={tab===id?'page':undefined} className={tab===id?'active':''} onClick={()=>setTab(id)}>{title}</button>)}<span>独立历史库</span></nav>
    {error&&<div className="ha-message error" role="alert">{error}<button onClick={()=>setError('')} aria-label="关闭错误">×</button></div>}
    {notice&&<div className="ha-message" role="status">{notice}<button onClick={()=>setNotice('')} aria-label="关闭提示">×</button></div>}
    {tab==='imports'&&<>
      <div className={'ha-drop '+(drag?'drag':'')} onDragOver={e=>{e.preventDefault();setDrag(true);}} onDragLeave={()=>setDrag(false)} onDrop={e=>{e.preventDefault();setDrag(false);if(!uploading)void upload(Array.from(e.dataTransfer.files));}}>
        <span className="ha-drop-mark" aria-hidden="true">↥</span><div><h2>批量导入历史报表</h2><p>每份报表归属一个店铺：1108-2020-2026 → 1108，vcd-2020-2026 → vcd。</p><p>支持多个 CSV / XLSX；自动标注店铺，可在识别与设置中更正。缺少站点的行保留为“未标注站点”。</p></div>
        <label>导入类型<select disabled={uploading} value={kind} onChange={e=>setKind(e.target.value)}><option value="ads">广告报表</option><option value="relations">历史产品对应关系</option></select></label>
        <input ref={input} type="file" accept=".csv,.xlsx" multiple hidden onChange={e=>void upload(Array.from(e.target.files||[]))}/><button className="button-primary" disabled={uploading} onClick={()=>input.current?.click()}>选择文件</button>
      </div>
      {uploading&&<div className="ha-upload" role="status"><span>{progress||'正在准备上传…'}</span><button onClick={()=>{pause.current=true;}}>暂停上传</button></div>}
      <div className="ha-section-title"><div><small>IMPORT HISTORY</small><h2>导入记录 <em>{batchTotal}</em></h2></div><button onClick={refresh}>刷新进度</button></div>
      <div className="ha-batches">{batches.map(batch=><article className="ha-batch" key={batch.id}><div className="ha-batch-top"><span className={'ha-status '+batch.status}>{statuses[batch.status]||batch.status}</span><small>{batch.kind==='ads'?'广告报表':'历史关系'} · {size(batch.size)}</small></div><h3 title={batch.filename}>{batch.filename}</h3>
        {batch.kind==='ads'&&<span className="ha-shop-tag">店铺 · {batch.store}</span>}
        <p>{batch.status==='uploading'?`已上传 ${size(batch.received)} / ${size(batch.size)}`:`有效 ${batch.rows.toLocaleString()} 行 · 无效 ${batch.rejected.toLocaleString()} 行`}</p>
        {batch.summary.dedup&&<p>可计入 {batch.summary.dedup.included_rows.toLocaleString()} 行 · 完全重复 {batch.summary.dedup.duplicate_rows.toLocaleString()} 行 · 长区间覆盖 {batch.summary.dedup.contained_rows.toLocaleString()} 行 · 交叉或冲突待核 {batch.summary.dedup.overlap_rows.toLocaleString()} 行</p>}
        {batch.kind==='ads'&&['active','review','archived'].includes(batch.status)&&!batch.summary.dedup&&<p className="ha-warning">此旧报表尚未识别去重，暂不计入默认统计。请在“识别与设置”中从原件重新处理。</p>}
        {!!batch.summary.dedup?.overlap_rows&&<p className="ha-warning">部分交叉、同周期数据冲突或商品标识不足，整组暂不汇总。可在完整报表中筛选待核记录。</p>}
        {!!batch.summary.cross_month_rows&&<p className="ha-warning">{batch.summary.cross_month_rows.toLocaleString()} 行跨月，保留区间，不拆分月度数据。</p>}
        {batch.error&&<p className="ha-warning">{batch.error}</p>}
        {!!batch.summary.errors?.length&&<details><summary>查看无效行样例</summary>{batch.summary.errors.map(v=><p key={v.row}>第 {v.row} 行：{v.message}</p>)}</details>}
        <div className="ha-actions">
          {batch.status==='uploading'&&<label className="ha-file-button">选择原文件续传<input type="file" accept=".csv,.xlsx" disabled={uploading} onChange={e=>{if(e.target.files?.[0])void upload([e.target.files[0]],batch);}}/></label>}
          {['ready','failed','interrupted','review','active','archived','duplicate'].includes(batch.status)&&<button disabled={busy} onClick={()=>openSettings(batch)}>识别与设置</button>}
          {['review','archived'].includes(batch.status)&&<button className="button-primary" disabled={busy} onClick={()=>{setConfirming(batch);setReplaceIds(activeImports.filter(b=>batch.kind==='ads'&&b.kind==='ads'&&b.id!==batch.id&&b.store===batch.store).map(b=>b.id));setAcceptRejected(false);setConfirmPeriod(false);}}>确认计入分析</button>}
          {['review','active','archived'].includes(batch.status)&&batch.kind==='ads'&&<button onClick={()=>openFacts(batch)}>查看完整报表</button>}
          {batch.status==='active'&&<button disabled={busy} onClick={()=>void act(()=>request('/imports/'+batch.id+'/archive','POST',{}),'已归档，不再计入分析。')}>归档</button>}
          {batch.received===batch.size&&<a href={'/api/historical-ads/imports/'+batch.id+'/file'}>下载原文件</a>}
          <button disabled={busy} onClick={()=>{if(window.confirm('移除此批次？它将不再参与分析，原文件保留。'))void act(()=>request('/imports/'+batch.id,'DELETE'),'已移除批次。');}}>删除</button>
        </div></article>)}{!batches.length&&<div className="ha-empty">还没有导入记录。上传第一份历史报表，即可开始整理。</div>}</div>
      <Pager page={batchPage} total={batchTotal} size={30} change={setBatchPage}/>
    </>}
    {tab==='analysis'&&<>
      <nav className="hop-nav">{Object.entries(views).map(([id,title])=><button key={id} aria-pressed={view===id} onClick={()=>setView(id)}>{title}</button>)}</nav>
      {view!=='budget'&&<>
      <form className="ha-filters" onSubmit={e=>{e.preventDefault();setError('');setQuery({...draft,page:1});}}>
        <label>统计口径<select aria-label="统计口径" value={draft.raw?'raw':'safe'} onChange={e=>setDraft({...draft,raw:e.target.value==='raw'})}><option value="safe">严格去重 · 排除待核行</option><option value="raw">原始累加 · 可能重复</option></select></label>
        {view==='detail'&&<label>趋势周期<select aria-label="趋势周期" value={draft.trend_period} onChange={e=>setDraft({...draft,trend_period:e.target.value})}><option value="year">年度</option><option value="month">月度</option></select></label>}
        <label>货币<select value={draft.currency} onChange={e=>setDraft({...draft,currency:e.target.value})}>{[...new Set(['EUR','USD',...(options?.currencies||[])])].map(v=><option key={v}>{v}</option>)}</select></label>
        <MultiSelect label="店铺" options={(options?.stores||[]).map(v=>({value:v,label:v}))} value={draft.stores} change={stores=>setDraft({...draft,stores})}/>
        <MultiSelect label="站点" options={(options?.marketplaces||[]).map(v=>({value:v,label:siteLabel(v)}))} value={draft.marketplaces} change={marketplaces=>setDraft({...draft,marketplaces})}/>
        <details key={view} className="ha-more" open={view!=='terms'||undefined}><summary>商品、日期与更多条件 · {[draft.asin,draft.start,draft.end,draft.batch_ids.length&&`${draft.batch_ids.length} 批次`,draft.accounts.length&&`${draft.accounts.length} 账户`,...draft.term_kinds].filter(Boolean).join(' / ')||'不限'}</summary><div>
        <label>推广 ASIN<input placeholder="全部商品" value={draft.asin} maxLength={20} onChange={e=>setDraft({...draft,asin:e.target.value.toUpperCase()})}/></label>
        <MultiSelect label="报表批次" options={activeImports.filter(b=>b.kind==='ads').map(v=>({value:v.id,label:v.filename}))} value={draft.batch_ids} change={batch_ids=>setDraft({...draft,batch_ids})}/>
        <MultiSelect label="账户 ID" options={(options?.accounts||[]).map(v=>({value:v,label:v}))} value={draft.accounts} change={accounts=>setDraft({...draft,accounts})}/>
        <label>开始日期<input type="date" value={draft.start} onChange={e=>setDraft({...draft,start:e.target.value})}/></label><label>结束日期<input type="date" value={draft.end} onChange={e=>setDraft({...draft,end:e.target.value})}/></label>
        <MultiSelect label="搜索词类型" options={[{value:'text',label:'文字搜索词'},{value:'asin',label:'ASIN'},{value:'missing',label:'未提供'}]} value={draft.term_kinds} change={term_kinds=>setDraft({...draft,term_kinds})}/>
        </div></details>
        {view==='detail'&&<label>分析维度<select value={draft.group_by} onChange={e=>setDraft({...draft,group_by:e.target.value})}><option value="term">搜索词</option><option value="campaign">广告活动</option><option value="ad_group">广告组</option><option value="asin">推广 ASIN</option></select></label>}
        {view!=='trend'&&view!=='terms'&&<label>排序<select value={draft.sort} onChange={e=>setDraft({...draft,sort:e.target.value})}>{['spend','sales','clicks','purchases','impressions'].map(v=><option value={v} key={v}>{labels[v]}</option>)}</select></label>}
        <label>匹配方式<select aria-label="搜索词匹配方式" value={draft.match_mode} onChange={e=>setDraft({...draft,match_mode:e.target.value})}><option value="exact">精准匹配 · 完整搜索词</option><option value="broad">宽泛匹配 · 包含输入文字</option></select></label>
        <label className="ha-search">搜索关键词<input aria-label="搜索关键词" placeholder={draft.match_mode==='exact'?'输入完整搜索词或 ASIN':'输入要包含的文字或 ASIN'} value={draft.q} onChange={e=>setDraft({...draft,q:e.target.value})}/></label><button className="button-primary" disabled={loading}>{loading?'正在汇总…':'应用筛选'}</button>
      </form>
      </>}
      {options&&view!=='detail'&&<Operations key={epoch} query={query} view={view} request={request} jump={(target,patch)=>{const next={...query,...patch,page:1};setDraft(next);setQuery(next);setView(target);}}/>}
      {view==='detail'&&data&&<>
        <div className="ha-message" role="status"><span>{data.dedup.mode==='raw'?'当前为原始累加，包含重复与待核记录，可能高估业绩。':'智能去重：完全包含时保留长区间，短区间不再累加。'} 原始 {data.dedup.raw_rows.toLocaleString()} 行 · 完全重复 {data.dedup.duplicate.toLocaleString()} 行 · 长区间覆盖 {data.dedup.contained.toLocaleString()} 行 · 交叉或冲突待核 {data.dedup.overlap.toLocaleString()} 行{data.dedup.unreviewed>0?` · 未识别 ${data.dedup.unreviewed.toLocaleString()} 行`:''}。{data.dedup.mode!=='raw'&&(data.dedup.overlap+data.dedup.unreviewed>0)&&'部分记录暂未计入，此汇总不代表完整业绩。'}</span><button onClick={()=>setTab('imports')}>核对记录</button></div>
        <div className="ha-kpis">{['spend','sales','acos','roas'].map(k=><article key={k}><span>{labels[k]}{['spend','sales'].includes(k)?' · '+data.currency:''}</span><strong>{format(data.totals[k],k)}</strong><small>{data.rows.toLocaleString()} 条计入明细</small></article>)}</div>
        <div className="ha-chart-panel"><div className="ha-section-title"><div><small>PERFORMANCE OVER TIME</small><h2>{data.trend_period==='year'?'年度':'月度'}趋势</h2></div><label>趋势指标<select aria-label="趋势指标" value={trendMetric} onChange={e=>setTrendMetric(e.target.value)}><option value="comparison">花费与广告销售额</option>{metrics.map(k=><option value={k} key={k}>{labels[k]}</option>)}</select></label></div>
          <p className="ha-query-context" title={data.search.q}>{data.search.q?<><strong>{data.search.match_mode==='exact'?'精准匹配':'宽泛匹配'}：{data.search.q}</strong><span>{data.search.match_mode==='exact'?'仅统计完整相同的搜索词':'汇总所有包含输入文字的搜索词'}</span></>:<span>当前展示全部搜索词，可输入关键词筛选，或点击下方明细中的搜索词查看单词趋势。</span>}</p>
          <Trend values={data.trend} currency={data.currency} metric={trendMetric}/>
          {!!data.trend_excluded_rows&&<p className="ha-warning">当前有 {data.trend_excluded_rows.toLocaleString()} 行跨{data.trend_period==='year'?'年':'月'}记录，已计入总计，但未拆分到趋势图，因此趋势图与总计可能不一致。</p>}
        </div>
        <div className="ha-section-title"><div><small>PERFORMANCE EXPLORER</small><h2>效果明细 <em>{data.total.toLocaleString()}</em></h2></div><span>按店铺、账户、站点分开统计 · 货币单独汇总</span></div>
        <div className="ha-table-wrap"><table><thead><tr><th>分析对象</th><th>店铺 / 账户 / 站点</th>{metrics.map(k=><th key={k}>{labels[k]}</th>)}</tr></thead><tbody>{data.items.map((r,i)=><tr key={i}><td className="ha-term" title={r.name}>{query.group_by==='term'&&r.name!=='未提供'?<button className="ha-term-link" title={'查看 '+r.name+' 的精准趋势'} onClick={()=>focusTerm(r.name)}>{r.name}</button>:r.name}</td><td><b>{r.store}</b><span title={r.account}>{r.account}</span><small>{siteLabel(r.marketplace)}</small></td>{metrics.map(k=><td key={k}>{format(r.metrics[k],k)}</td>)}</tr>)}</tbody></table>{!data.items.length&&<div className="ha-empty">当前筛选没有可计入的数据。可清空搜索词或调整时间范围；尚未导入的报表需先确认计入分析。</div>}</div>
        <details className="ha-source-files"><summary>查看原始报表全部字段</summary><div className="ha-actions">{activeImports.filter(b=>b.kind==='ads').map(b=><button type="button" key={b.id} onClick={()=>void request<Batch>('/imports/'+b.id).then(openFacts).catch(e=>setError(e.message))}>{b.filename}</button>)}</div></details>
        <Pager page={query.page} total={data.total} size={100} change={page=>setQuery({...query,page})}/><details className="ha-notes"><summary>统计口径与数据边界</summary><p>{data.note}</p><p>精准/宽泛仅用于筛选报表搜索词，忽略大小写与连续空格。宽泛匹配按文字包含筛选，不扩展同义词；与广告投放匹配类型无关。搜索词不是投放关键词，当前数据无法推导关键词排名、出价或广告匹配类型。ACOS、CTR 等使用汇总分子与分母计算，不平均原表比率。</p></details>
      </>}
    </>}
    {tab==='relations'&&<><div className="ha-relation-intro"><div><small>HISTORICAL PRODUCT REGISTRY</small><h2>历史产品对应关系</h2><p>独立于现有料号管理。按账户、站点、ASIN / SKU 和生效日期匹配；未匹配不影响搜索词分析。</p></div><a className="button-secondary" href="/api/historical-ads/relation-template">下载导入模板</a><button className="button-primary" onClick={()=>{setKind('relations');setTab('imports');}}>导入历史关系</button></div>
      <label className="ha-relation-search">搜索料号 / ASIN / SKU<input value={relationSearch} onChange={e=>{setRelationSearch(e.target.value);setRelationPage(1);}}/></label>
      <div className="ha-table-wrap"><table><thead><tr>{['账户','站点','ASIN','SKU','料号','产品名称','品类','生效区间'].map(v=><th key={v}>{v}</th>)}</tr></thead><tbody>{relations.map(r=><tr key={r.id}><td>{r.account}</td><td>{r.marketplace}</td><td>{r.asin||'—'}</td><td>{r.seller_sku||'—'}</td><td>{r.spu}</td><td>{r.product_name||'—'}</td><td>{r.category||'—'}</td><td>{r.start==='0001-01-01'?'不限':r.start} ~ {r.end==='9999-12-31'?'不限':r.end}</td></tr>)}</tbody></table>{!relations.length&&<div className="ha-empty">暂未维护历史关系。可以先分析搜索词，之后再批量补齐产品归属。</div>}</div>
      <Pager page={relationPage} total={relationTotal} size={100} change={setRelationPage}/></>}
    {editing&&<div className="ha-overlay"><section className="ha-dialog" role="dialog" aria-modal="true" aria-labelledby="ha-settings-title"><header><div><small>IMPORT SETTINGS</small><h2 id="ha-settings-title">识别与设置</h2><p>{editing.filename}</p></div><button aria-label="关闭设置" onClick={()=>setEditing(undefined)}>×</button></header>
      {editing.kind==='ads'&&<div className="ha-settings"><label>所属店铺<input value={store} maxLength={120} onChange={e=>setStore(e.target.value)} placeholder="文件名开头的店铺名"/></label><label>缺失站点默认值（可选）<input value={defaultSite} maxLength={24} onChange={e=>setDefaultSite(e.target.value)} placeholder="如 US；不填则保留为未标注站点"/></label><p>整份报表属于此店铺。原表所有字段原样保留；仅补充缺失的账户或站点。</p></div>}
      <div className="ha-settings"><label>工作表名称（多表时选择）{preview?.sheets?.length?<select value={sheet} onChange={e=>setSheet(e.target.value)}><option value="">请选择工作表</option>{preview.sheets.map(v=><option key={v}>{v}</option>)}</select>:<input value={sheet} onChange={e=>setSheet(e.target.value)}/>}</label><label>CSV 编码<select value={encoding} onChange={e=>setEncoding(e.target.value)}><option value="auto">自动识别</option><option value="utf-8-sig">UTF-8</option><option value="gb18030">GB18030</option><option value="utf-16">UTF-16</option></select></label><label>归因口径备注<input value={attribution} onChange={e=>setAttribution(e.target.value)} placeholder="例如：原平台 14 天归因；不确定可留空"/></label></div>
      <button disabled={busy} onClick={()=>void inspect()}>读取表头与前 5 行</button>
      {preview&&<><p>{preview.missing.length?'待映射：'+preview.missing.map(k=>options?.fields[k]?.[0]||k).join('、'):'基础字段已识别，可提交后台处理。'}</p><details><summary>调整字段映射</summary><div className="ha-mapping">{Object.entries(options?.fields||{}).map(([key,names])=><label key={key}>{names[0]}<select value={mapping[key]??-1} onChange={e=>{const next={...mapping};if(+e.target.value<0)delete next[key];else next[key]=+e.target.value;setMapping(next);}}><option value={-1}>未映射</option>{preview.headers.map((h,i)=><option value={i} key={i}>{i+1}. {h}</option>)}</select></label>)}</div></details><div className="ha-table-wrap"><table><thead><tr>{preview.headers.map((h,i)=><th key={i}>{h}</th>)}</tr></thead><tbody>{preview.samples.map((row,i)=><tr key={i}>{row.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table></div></>}
      {['active','archived'].includes(editing.status)&&<p className="ha-warning">重新处理时此报表会暂时退出分析；处理完成后请再次确认计入分析。原文件不会改变。</p>}
      <footer><button onClick={()=>setEditing(undefined)}>取消</button><button className="button-primary" disabled={busy||!preview} onClick={()=>void act(async()=>{if(editing.status==='active'&&!window.confirm('重新处理这份报表？处理期间暂时退出分析，完成后需要重新确认。'))return;await request('/imports/'+editing.id+'/process','POST',settings());setEditing(undefined);},'已加入后台处理队列。')}>开始分批处理</button></footer>
    </section></div>}
    {confirming&&<div className="ha-overlay"><section className="ha-dialog ha-small" role="dialog" aria-modal="true" aria-labelledby="ha-confirm-title"><header><h2 id="ha-confirm-title">确认计入分析</h2><button aria-label="关闭确认" onClick={()=>setConfirming(undefined)}>×</button></header><p>{confirming.filename}</p><p>有效 {confirming.rows.toLocaleString()} 行，无效 {confirming.rejected.toLocaleString()} 行。</p>
      {confirming.kind==='ads'&&<label className="ha-check"><input type="checkbox" checked={confirmPeriod} onChange={e=>setConfirmPeriod(e.target.checked)}/>我确认日期范围为每行实际统计周期；跨月数据不拆分。</label>}
      {!!confirming.rejected&&<label className="ha-check"><input type="checkbox" checked={acceptRejected} onChange={e=>setAcceptRejected(e.target.checked)}/>已核对错误样例，仅导入有效行。</label>}
      {!!replaceIds.length&&<p className="ha-warning">已选择替换此店铺的 {replaceIds.length} 份旧报表。确认后旧报表归档，原文件保留，不会累加两份完整数据。</p>}
      <details><summary>核对需要替换的旧报表</summary><p>每份报表代表店铺完整数据。同店铺旧报表已默认选中；可展开核对。</p>{activeImports.filter(b=>b.kind===confirming.kind&&b.id!==confirming.id).map(b=><label className="ha-check" key={b.id}><input type="checkbox" checked={replaceIds.includes(b.id)} onChange={e=>setReplaceIds(v=>e.target.checked?[...v,b.id]:v.filter(id=>id!==b.id))}/>{b.filename}</label>)}</details>
      <footer><button onClick={()=>setConfirming(undefined)}>取消</button><button disabled={busy} className="button-primary" onClick={()=>void act(async()=>{await request('/imports/'+confirming.id+'/activate','POST',{replace_ids:replaceIds,accept_rejected:acceptRejected,confirm_period:confirmPeriod});setConfirming(undefined);},'已计入分析。')}>确认导入</button></footer>
    </section></div>}
    {selected&&<div className="ha-overlay"><section className="ha-dialog ha-wide" role="dialog" aria-modal="true" aria-labelledby="ha-facts-title"><header><div><h2 id="ha-facts-title">完整报表与产品匹配</h2><p>店铺 {selected.store} · {selected.filename} · {factHeaders.length} 个原始字段</p></div><button aria-label="关闭明细" onClick={()=>setSelected(undefined)}>×</button></header>
      <div className="ha-detail-toolbar"><div className="ha-segment">{[['raw','完整原始字段'],['match','产品匹配']].map(([v,t])=><button type="button" className={factView===v?'active':''} onClick={()=>setFactView(v)} key={v}>{t}</button>)}</div>
      <label>去重状态<select aria-label="去重状态" value={factStatus} onChange={e=>{setFactStatus(e.target.value);setFactPage(1);}}><option value="">全部原始记录</option>{Object.entries(dedupLabels).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
      {factView==='raw'&&<MultiSelect label="显示字段" options={factHeaders.map((v,i)=>({value:String(i),label:v}))} value={factColumns} change={setFactColumns}/>}</div>
      {factView==='raw'?<><p>横向滚动查看所有列；原始数据保留。重复/覆盖记录指向来源行，待核记录指向同组首行。关联来源也可能待核。日期首尾按包含当天判断。</p><div className="ha-table-wrap ha-raw-table"><table><thead><tr><th>原始行</th><th>去重结果 / 关联行</th>{factHeaders.map((h,i)=>(!factColumns.length||factColumns.includes(String(i)))&&<th key={i} title={h}>{h}</th>)}</tr></thead><tbody>{facts.map(f=><tr key={f.row}><td>{f.row}</td><td>{dedupLabels[f.dedup_status]||f.dedup_status}{f.dedup_reference&&<small>关联第 {f.dedup_reference} 行</small>}</td>{factHeaders.map((_,i)=>(!factColumns.length||factColumns.includes(String(i)))&&<td key={i}><div className="ha-raw-cell" title={f.details[String(i)]}>{f.details[String(i)]||'—'}</div></td>)}</tr>)}</tbody></table></div></>:<><p>命名规则只提取候选料号，不自动确认；多个已确认料号命中时显示冲突。</p><div className="ha-table-wrap"><table><thead><tr>{['原始行','统计区间','搜索词','推广 ASIN / SKU','广告活动','历史匹配','命名候选'].map(v=><th key={v}>{v}</th>)}</tr></thead><tbody>{facts.map(f=><tr key={f.row}><td>{f.row}</td><td>{f.start} ~ {f.end}</td><td>{f.term||'未提供'}</td><td>{f.asin}<small>{f.sku}</small></td><td>{f.campaign}</td><td>{f.relation.status==='matched'?f.relation.spu:f.relation.status==='conflict'?'冲突：'+f.relation.candidates.join(' / '):'未匹配'}</td><td>{f.relation.hints.join(' / ')||'—'}</td></tr>)}</tbody></table></div></>}
      <Pager page={factPage} total={factTotal} size={100} change={setFactPage}/></section></div>}
  </section>;
}

function Pager({page,total,size:count,change}:{page:number;total:number;size:number;change:(page:number)=>void}){return <div className="ha-pager"><span>共 {total.toLocaleString()} 条 · 第 {page} / {Math.max(1,Math.ceil(total/count))} 页</span><button disabled={page<=1} onClick={()=>change(page-1)}>上一页</button><button disabled={page*count>=total} onClick={()=>change(page+1)}>下一页</button></div>;}
function MultiSelect({label,options,value,change}:{label:string;options:{value:string;label:string}[];value:string[];change:(value:string[])=>void}){
  const [search,setSearch]=useState('');
  const shown=options.filter(v=>v.label.toLowerCase().includes(search.toLowerCase()));
  return <div className="ha-multi"><span>{label}</span><details><summary>{value.length?`已选 ${value.length} 项`:`全部${label}`}<span>⌄</span></summary><div className="ha-multi-menu"><input aria-label={'搜索'+label} placeholder="搜索选项" value={search} onChange={e=>setSearch(e.target.value)}/><div className="ha-multi-tools"><button type="button" onClick={()=>change([...new Set([...value,...shown.map(v=>v.value)])])}>选择搜索结果</button><button type="button" onClick={()=>change([])}>清除选择</button></div><div className="ha-multi-options">{shown.map(v=><label key={v.value}><input type="checkbox" checked={value.includes(v.value)} onChange={e=>change(e.target.checked?[...value,v.value]:value.filter(k=>k!==v.value))}/><span>{v.label}</span></label>)}{!shown.length&&<p>没有匹配选项</p>}</div></div></details></div>;
}
function Trend({values,currency,metric}:{values:Analysis['trend'];currency:string;metric:string}){
  const [hover,setHover]=useState<number|null>(null);
  if(!values.length)return <div className="ha-empty">暂无可按当前周期展示的数据。跨界区间无法准确拆分，可切换年度趋势或导入更细周期的报表。</div>;
  const keys=metric==='comparison'?['spend','sales']:[metric];
  const max=Math.max(0.001,...values.flatMap(v=>keys.map(k=>v.metrics[k]||0)))*1.1;
  const yearly=values[0].month.length===4;
  const index=(month:string)=>yearly?+month:+month.slice(0,4)*12 + +month.slice(5,7);
  const first=index(values[0].month),last=index(values[values.length-1].month);
  const x=(v:Analysis['trend'][number])=>64+(last===first?460:(index(v.month)-first)/(last-first)*920);
  const y=(n:number)=>250-n/max*220;
  const point=hover===null?undefined:values[hover];
  return <div className="ha-line-chart"><div className="ha-chart-legend">{keys.map((k,i)=><span key={k}><i style={{background:i?'#bd8b39':'#3d7764'}}/>{labels[k]}{['spend','sales','cpc'].includes(k)?' · '+currency:''}</span>)}<small>悬停或聚焦数据点查看详情</small></div>
    <svg viewBox="0 0 1020 295" role="img" aria-label={(yearly?'年度':'月度')+'趋势折线图'} onMouseLeave={()=>setHover(null)}
      onMouseMove={event=>{
        const matrix=event.currentTarget.getScreenCTM();if(!matrix)return;
        const position=event.currentTarget.createSVGPoint();position.x=event.clientX;position.y=event.clientY;
        const local=position.matrixTransform(matrix.inverse());
        if(local.x<54||local.x>994||local.y<15||local.y>265){setHover(null);return;}
        let nearest=0;for(let i=1;i<values.length;i++){if(Math.abs(x(values[i])-local.x)<Math.abs(x(values[nearest])-local.x))nearest=i;}
        setHover(nearest);
      }}>
      {[0,.25,.5,.75,1].map(t=><g key={t}><line x1="64" x2="984" y1={y(max*t)} y2={y(max*t)} stroke="#e4ebe4" strokeDasharray="4 5"/><text x="54" y={y(max*t)+4} textAnchor="end" fontSize="11" fill="#7a897b">{format(max*t,keys[0])}</text></g>)}
      {keys.map((k,ki)=><g key={k}>{values.map((v,i)=>{const prev=values[i-1],n=v.metrics[k];return <g key={v.month}>
        {prev&&n!=null&&prev.metrics[k]!=null&&index(v.month)-index(prev.month)===1&&<line x1={x(prev)} y1={y(prev.metrics[k]!)} x2={x(v)} y2={y(n)} stroke={ki?'#bd8b39':'#3d7764'} strokeWidth="2.5"/>}
        {n!=null&&<circle cx={x(v)} cy={y(n)} r={hover===i?5:3.5} fill={ki?'#bd8b39':'#3d7764'} stroke="white" strokeWidth="1.5"/>}</g>;})}</g>)}
      {point&&<line x1={x(point)} x2={x(point)} y1="25" y2="255" stroke="#6c8e78" strokeDasharray="4 4" pointerEvents="none"/>}
      {values.map((v,i)=><g key={v.month}>{(i===0||i===values.length-1||i%Math.max(1,Math.ceil(values.length/10))===0)&&<text x={x(v)} y="280" textAnchor="middle" fontSize="11" fill="#7a897b">{v.month}</text>}<circle cx={x(v)} cy={y(v.metrics[keys[0]]||0)} r="12" fill="transparent" tabIndex={0} role="button" aria-label={v.month+' '+keys.map(k=>labels[k]+' '+format(v.metrics[k],k)).join('，')} onMouseEnter={()=>setHover(i)} onFocus={()=>setHover(i)} onBlur={()=>setHover(null)} onClick={()=>setHover(i)}/></g>)}
    </svg>
    {point&&<div className="ha-chart-tooltip" role="status" style={x(point)<510?{left:`calc(${x(point)/1020*100}% + 12px)`,right:'auto'}:{right:`calc(${(1020-x(point))/1020*100}% + 12px)`,left:'auto'}}><strong>{point.month} · {currency}</strong>{['spend','sales','impressions','clicks','purchases','units','ctr','cpc','cvr','acos','roas'].map(k=><div key={k}><span>{labels[k]}</span><b>{format(point.metrics[k],k)}</b></div>)}</div>}
    <details className="ha-chart-data"><summary>查看{yearly?'年度':'月度'}数据表 · {values.length} {yearly?'年':'个月'}</summary><div className="ha-table-wrap"><table><thead><tr><th>{yearly?'年份':'月份'}</th>{Object.keys(labels).map(k=><th key={k}>{labels[k]}</th>)}</tr></thead><tbody>{values.map(v=><tr className="ha-month-row" key={v.month}><td>{v.month}</td>{Object.keys(labels).map(k=><td key={k}>{format(v.metrics[k],k)}</td>)}</tr>)}</tbody></table></div></details>
  </div>;
}
