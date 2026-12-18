import { useEffect, useRef, useState } from 'react';
import ResearchRecordScope from './ResearchRecordScope';
import { apiFetch } from './apiFetch';
import './category-research.css';

type Settings = {keywords:string[]; market:string; language:string; days:number; sources:string[]; asins:string[]; seed_urls:string[]; video_limit:number; comments_per_video:number; page_limit:number};
type Evidence = {id:string; source:string; title:string; text:string; url:string; published_at:string; collected_at:string; kind:string; parent:string;acquisition?:string;provider?:string;scope?:string};
type Mention = {evidence_id:string; quote:string; sentiment:string};
type Demand = {id:string; rank:number; title:string; kind:string; explanation:string; severity:string; mentions:Mention[]; mentions_count:number; sample_count:number; source_counts:Record<string,number>; sentiment_counts:Record<string,number>; discussion_count:number};
type Report = {summary:string; demands:Demand[]; limitations:string[]; method:string; created_at:string};
type SourceResult = {status:string;phase?:string;message?:string; error?:string; warnings?:string[]; scope?:string; retrieved?:number;new_count?:number;total_saved?:number; discovered?:number; attempted?:number; succeeded?:number; filtered?:number; scanned_comments?:number; filtered_comments?:number; calls?:number; finished_at?:string; billing?:Record<string,unknown>[]; pages?:{url:string; status:string; reason?:string}[]; excluded?:{url:string; reason:string}[]; searches?:{query:string;provider:string;found:number;error?:string}[]; videos?:{video_id:string;title:string;status:string;retrieved:number;pages:number;reason?:string}[]};
type Adaptation = {summary:string; product:{id:string; title:string; revision:number}; matches:{demand_id:string; fit:string; claim:string; product_quote:string; recommendation:string}[]};
type Study = {id:string; title:string; status:string; action:string; error:string; updated_at:string; author_name?:string;is_mine?:boolean; settings:Settings; evidence_count:number; has_report:boolean; has_adaptation:boolean; data?:{settings:Settings; evidence:Evidence[]; source_results:Record<string,SourceResult>; report?:Report; adaptation?:Adaptation;report_stale?:boolean;adaptation_stale?:boolean;copied_from?:{title:string;author_name:string;copied_at:string};collection_runs?:{id:string;sources:string[];finished_at:string;results:Record<string,{status:string;retrieved?:number;new_count?:number}>}[]}};
const sources:Record<string,string> = {youtube:'YouTube 评论', web:'公开网页与论坛', reddit:'Reddit', facebook:'Facebook', instagram:'Instagram', sellersprite:'站内买家评论'};
const kinds:Record<string,string> = {benefit:'卖点偏好', pain:'使用痛点', concern:'购买顾虑', scenario:'使用场景', unmet:'未满足需求'};
const fits:Record<string,string> = {supported:'有资料支持', verify:'待核实', gap:'改进机会'};
const statuses:Record<string,string> = {draft:'待采集',queued:'排队中',running:'进行中',collected:'证据已就绪',ready:'分析完成',failed:'需要检查',succeeded:'完成',partial:'部分完成',skipped:'已跳过',empty:'未获取有效内容',filtered:'已过滤',deleted:'已删除',verification_required:'需要人工验证'};
const date = (value:string) => value ? new Date(value).toLocaleString('zh-CN', {hour12:false}) : '日期未知';
async function request<T>(path:string, body?:unknown, method?:string):Promise<T>{
  const r = await apiFetch('/api/category-research'+path, {method:method||(body===undefined?'GET':'POST'),...(body===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
  const data=await r.json();
  if(!r.ok)throw new Error(typeof data.detail==='string'?data.detail:'请求未完成，请检查填写内容。');
  return data;
}

const sourceMarks:Record<string,string>={youtube:'▶',web:'W',reddit:'r',facebook:'f',instagram:'ig',sellersprite:'AMZ'};
const sourceDescriptions:Record<string,string>={youtube:'视频下的真实使用讨论',web:'公开网页与免费官方论坛接口',reddit:'官网浏览器搜索、帖子正文与评论',facebook:'公开帖子与页面可见内容',instagram:'公开帖文与使用场景',sellersprite:'品类代表商品的好差评'};
function sourceSearch(source:string,keywords:string[]){
  if(source==='reddit')return 'https://www.reddit.com/search/?q='+encodeURIComponent(keywords.join(' '));
  const domain:Record<string,string>={reddit:'reddit.com',facebook:'facebook.com',instagram:'instagram.com'};
  return 'https://www.google.com/search?q='+encodeURIComponent((domain[source]?'site:'+domain[source]+' ':'')+keywords.join(' ')+' experience');
}

function EvidenceImport({study,source,onClose,onSaved}:{study:Study;source:string;onClose:()=>void;onSaved:(id:string)=>void}){
  const linkInput=useRef<HTMLInputElement>(null);
  useEffect(()=>{linkInput.current?.focus();},[]);
  const [url,setUrl]=useState(''),[title,setTitle]=useState(''),[text,setText]=useState(''),[published,setPublished]=useState('');
  const [saving,setSaving]=useState(false),[error,setError]=useState('');
  async function save(){setSaving(true);setError('');try{
    const result=await request<{evidence_id:string}>('/studies/'+study.id+'/evidence',{source,url:url.trim(),title:title.trim(),text:text.trim(),published_at:published?new Date(published).toISOString():''});
    onSaved(result.evidence_id);
  }catch(e){setError((e as Error).message);}finally{setSaving(false);}}
  return <form className="cr-panel cr-import" onSubmit={e=>{e.preventDefault();void save();}} aria-label="补录公开原文">
    <div className="cr-actions"><div><span className="cr-eyebrow">ADD A SOURCE</span><h3>补录 {sources[source]} 原文</h3></div><button type="button" disabled={saving} onClick={onClose}>关闭补录</button></div>
    <p>打开公开来源，粘贴你实际读到的正文。系统会保留链接并去重；补录内容单独标记，未经系统独立核验，不会记为自动抓取成功。</p>
    {error&&<p role="alert" className="feedback">{error}</p>}
    <div className="cr-import-fields"><label>原始来源链接<input ref={linkInput} type="url" required maxLength={1500} value={url} onChange={e=>setUrl(e.target.value)} placeholder="https://…"/></label><label>原文标题<input required maxLength={250} value={title} onChange={e=>setTitle(e.target.value)}/></label></div>
    <label>公开原文<textarea required minLength={60} maxLength={10000} rows={7} value={text} onChange={e=>setText(e.target.value)} placeholder="粘贴帖子、论坛讨论的实际原文，至少 60 字符；请勿填入模型猜测或搜索摘要。"/></label>
    <div className="cr-actions"><label>发布时间（可选）<input type="datetime-local" value={published} onChange={e=>setPublished(e.target.value)}/></label><span className="cr-muted">{text.length.toLocaleString()} / 10,000 字符</span><button className="button-primary" disabled={saving}>{saving?'保存中…':'保存原文证据'}</button></div>
  </form>;
}

function SourceCard({source,result,enabled,count,imported,keywords,disabled,onCollect,onSettings,onImport}:{source:string;result?:SourceResult;enabled:boolean;count:number;imported:number;keywords:string[];disabled:boolean;onCollect:()=>void;onSettings:()=>void;onImport:()=>void}){
  const blocked=enabled&&!!result&&['empty','failed','verification_required'].includes(result.status);
  const needsVerification=result?.phase==='verification_required'&&result?.status==='running';
  const outcome=!result?'按来源独立运行，成功内容自动保存。':needsVerification?(result.message||result.error||'请在服务器的独立 Chrome 窗口中完成人工验证。'):result.status==='running'?(result.message||'正在请求来源，已保存证据不会丢失。'):blocked?(result.error||(result.attempted?'已尝试读取链接，但没有取得有效正文。':'没有发现可读取的相关链接，尚未进入正文采集。')):`本轮新增 ${result.new_count??result.retrieved??0} 条，已与历史证据去重。`;
  return <article data-source={source} className={'cr-source-card '+(!enabled?'is-disabled ':blocked?'is-blocked ':'')}>
    <div className="cr-card-heading"><span className={'cr-source-mark '+source} aria-hidden="true">{sourceMarks[source]}</span><div><strong>{sources[source]}</strong><small>{sourceDescriptions[source]}</small></div><span className={'cr-source-status '+(blocked||needsVerification?'attention':'')}>{enabled?needsVerification?'等待人工验证':result?(statuses[result.status]||result.status):'等待采集':'未启用'}</span></div>
    <div className="cr-card-metric"><strong>{count}<small>条累计证据</small></strong>{imported>0&&<span>含 {imported} 条人工补录</span>}</div>
    {enabled&&<p className="cr-source-outcome">{outcome}</p>}
    {enabled&&needsVerification&&<p role="status">验证窗口在运行后台的电脑上打开。验证后本轮会自动继续；若等待已结束，请点击重新采集。不会要求你在网站中提交 Reddit 密码。</p>}
    {enabled&&result?.discovered!==undefined&&<div className="cr-funnel" aria-label={sources[source]+'采集漏斗'}><span><b>{result.discovered}</b>发现</span><i>→</i><span><b>{result.attempted||0}</b>读取</span><i>→</i><span><b>{result.succeeded||0}</b>有效</span></div>}
    <div className="cr-card-buttons">{enabled?<><button className={blocked?'button-primary':''} disabled={disabled} onClick={onCollect}>{result?'重新采集':'采集'} {sources[source]}</button>{['web','reddit','facebook','instagram'].includes(source)&&<button disabled={disabled} onClick={onImport}>补录原文</button>}</>:<button onClick={onSettings}>去设置启用</button>}{enabled&&['web','reddit','facebook','instagram'].includes(source)&&<a href={sourceSearch(source,keywords)} target="_blank" rel="noreferrer">搜索公开链接 ↗</a>}</div>
    {result&&<details className="cr-diagnostics"><summary>{result.retrieved||0} 条本轮记录 · 查看覆盖和限制</summary>
      <p>{result.error||result.scope}</p>{result.finished_at&&<small>最近完成：{date(result.finished_at)}</small>}
      {result.discovered!==undefined&&<p>发现 {result.discovered} 个候选 · 尝试 {result.attempted||0} 个 · 有效 {result.succeeded||0} 个</p>}
      {source==='youtube'&&result.scanned_comments!==undefined&&<p>读取 {result.scanned_comments} 条评论 · 日期无效或超出范围 {result.filtered_comments||0} 条 · API 请求 {result.calls||0} 次（不是扣费次数）</p>}
      {result.warnings?.map((x,i)=><p key={i}>{x}</p>)}
      {result.videos?.map(v=><p key={v.video_id}><a href={'https://www.youtube.com/watch?v='+v.video_id} target="_blank" rel="noreferrer">{v.title||v.video_id}</a> · {v.retrieved} 条 / {v.pages} 页 · {v.reason||statuses[v.status]}</p>)}
      {result.pages?.map((p,i)=><p key={i}><a href={p.url} target="_blank" rel="noreferrer">{p.url}</a> · {p.reason||statuses[p.status]}</p>)}
      {!!result.excluded?.length&&<details><summary>查看被过滤的候选链接（{result.excluded.length}）</summary>{result.excluded.map((p,i)=><p key={i}>{p.url} · {p.reason}</p>)}</details>}
      {!!result.searches?.length&&<details><summary>查看搜索过程</summary>{result.searches.map((s,i)=><p key={i}>{s.query} · {s.provider} · {s.found} 个候选 {s.error||''}</p>)}</details>}
      {result.billing&&<pre>{JSON.stringify(result.billing,null,2)}</pre>}
    </details>}
  </article>;
}

function CollectionEditor({study,services,onSaved,disabled}:{study:Study;services:Record<string,boolean>;onSaved:(s:Study)=>void;disabled:boolean}){
  const [draft,setDraft]=useState(study.settings),[error,setError]=useState(''),[saving,setSaving]=useState(false);
  async function save(){setSaving(true);setError('');try{
    const {sources,asins,seed_urls,video_limit,comments_per_video,page_limit}=draft;
    await request('/studies/'+study.id+'/collection',{sources,asins,seed_urls:seed_urls.map(x=>x.trim()).filter(Boolean),video_limit,comments_per_video,page_limit},'PUT');
    onSaved(await request<Study>('/studies/'+study.id));
  }catch(e){setError((e as Error).message);}finally{setSaving(false);}}
  return <form className="cr-panel cr-form" onSubmit={e=>{e.preventDefault();void save();}}><h3>采集设置</h3><p>当前品类：{study.settings.keywords.join(' · ')}。可调整来源、采集数量与链接；研究其他品类请新建档案。</p>
    {error&&<p role="alert">{error}</p>}<fieldset disabled={disabled||saving}><legend>启用来源</legend><div className="cr-source-options">{Object.entries(sources).map(([id,label])=><label key={id} className={draft.sources.includes(id)?'checked':''}><input type="checkbox" checked={draft.sources.includes(id)} onChange={e=>setDraft({...draft,sources:e.target.checked?[...draft.sources,id]:draft.sources.filter(x=>x!==id)})}/><strong>{label}</strong><small>{['youtube','sellersprite'].includes(id)?services[id]?'团队密钥已配置':'需配置团队密钥':'公开帖文或网页读取'}</small></label>)}</div>
    <div className="cr-fields"><label>有效视频目标<input required type="number" min={1} max={15} value={draft.video_limit} onChange={e=>setDraft({...draft,video_limit:Number(e.target.value)})}/></label><label>每视频评论上限<input required type="number" min={10} max={200} value={draft.comments_per_video} onChange={e=>setDraft({...draft,comments_per_video:Number(e.target.value)})}/></label><label>每来源页面目标<input required type="number" min={1} max={15} value={draft.page_limit} onChange={e=>setDraft({...draft,page_limit:Number(e.target.value)})}/></label></div>
    <label>公开帖文或论坛链接<textarea rows={5} value={draft.seed_urls.join('\n')} onChange={e=>setDraft({...draft,seed_urls:e.target.value.split('\n')})} placeholder="最多 25 个 HTTPS 链接，各平台分别识别。"/></label>
    {draft.sources.includes('sellersprite')&&<label>代表商品 ASIN<input value={draft.asins.join(', ')} onChange={e=>setDraft({...draft,asins:e.target.value.split(/[,，\s]+/).filter(Boolean)})}/></label>}
    <p>重新采集合并去重，不清空历史证据。Reddit 保存实际读到的帖子和评论，遇到验证需在后台电脑人工完成；其他社媒仅读取公开帖文或摘要。均不保证完整评论。</p><button className="button-primary" disabled={!draft.sources.length||disabled||saving}>{saving?'正在保存…':'保存采集范围'}</button></fieldset></form>;
}

function TeamResearch({study,busy,onCopy}:{study:Study;busy:boolean;onCopy:()=>void}){
  const data=study.data, report=data?.report;
  return <section className="cr-panel cr-team-detail" aria-label="团队调研详情">
    <div className="cr-actions"><div><span className="cr-eyebrow">TEAM RESEARCH</span><h2>{study.title}</h2><p>{study.author_name} · {statuses[study.status]||study.status} · 更新于 {date(study.updated_at)}</p></div><button className="button-primary" disabled={busy} onClick={onCopy}>{busy?'正在复制…':'复制到我的调研'}</button></div>
    <p className="cr-notice">团队记录仅供查看。复制后可独立采集、分析与适配产品，使用自己的模型配置，不影响原作者。执行中的调研只复制当前已保存内容。</p>
    <div className="cr-tags"><span>{study.settings.market}</span><span>最近 {study.settings.days} 天</span>{study.settings.keywords.map(x=><span key={x}>{x}</span>)}{study.settings.sources.map(x=><span key={x}>{sources[x]}</span>)}</div>
    {data?.copied_from&&<p className="cr-muted">来源：{data.copied_from.author_name} / {data.copied_from.title}</p>}
    <h3>品类需求 · {report?.demands.length||0} 个主题</h3>
    {data?.report_stale&&<p className="cr-notice">来源已更新，此报告待重新分析。</p>}
    {report?<><p>{report.summary}</p><p className="cr-muted">{report.method}</p>{report.demands.map(d=><details key={d.id} className="cr-team-section"><summary>{d.rank}. {d.title} · {kinds[d.kind]} · {d.mentions_count} 条证据</summary><p>{d.explanation}</p><p>正向 {d.sentiment_counts.positive} · 负向 {d.sentiment_counts.negative} · 混合 {d.sentiment_counts.mixed} · 中性 {d.sentiment_counts.neutral}</p>{d.mentions.map(m=><blockquote key={m.evidence_id}><p>“{m.quote}”</p><a href={data?.evidence.find(x=>x.id===m.evidence_id)?.url} target="_blank" rel="noreferrer">查看原始来源 ↗</a></blockquote>)}</details>)}<details className="cr-team-section"><summary>研究限制</summary>{report.limitations.map((x,i)=><p key={i}>{x}</p>)}</details></>:<p className="cr-muted">作者尚未完成需求分析，已保存的原文可在下方查看。</p>}
    <h3>产品适配</h3>{data?.adaptation?<><p>{data.adaptation.product.title} · {data.adaptation.summary}</p>{data.adaptation.matches.map(m=><details key={m.demand_id} className="cr-team-section"><summary>{report?.demands.find(x=>x.id===m.demand_id)?.title||m.demand_id} · {fits[m.fit]}</summary><p>{m.claim}</p><p>{m.recommendation}</p>{m.product_quote&&<blockquote>{m.product_quote}</blockquote>}</details>)}<p className="cr-muted">此处是原作者的适配结果；复制后请选取自己的产品重新适配。</p></>:<p className="cr-muted">尚无产品适配结果。</p>}
    <h3>原始证据 · {study.evidence_count} 条</h3>{data?.evidence.map(x=><details key={x.id} className="cr-team-section"><summary>{sources[x.source]} · {x.title||'用户讨论'}</summary><p className="cr-muted">发布时间：{x.published_at?date(x.published_at):'未知'} · 采集时间：{date(x.collected_at)}{x.acquisition==='user_import'?' · 人工补录，未独立核验':''}</p><p className="cr-original">{x.text}</p><a href={x.url} target="_blank" rel="noreferrer">查看原始来源 ↗</a></details>)}
    <details className="cr-team-section"><summary>采集记录与来源状态</summary>{Object.entries(data?.source_results||{}).map(([key,value])=><p key={key}>{sources[key]}：{statuses[value.status]||value.status} · 本轮 {value.retrieved||0} 条 {value.message||value.error||''}</p>)}{data?.collection_runs?.map(run=><p key={run.id}>{date(run.finished_at)} · {run.sources.map(x=>sources[x]).join('、')}</p>)}</details>
  </section>;
}

export default function CategoryResearch(){
  const [team,setTeam]=useState(new URLSearchParams(window.location.hash.split('?')[1]||'').get('scope')==='team');
  const [ownerId,setOwnerId]=useState('');
  const [list,setList]=useState<Study[]>([]),[selected,setSelected]=useState(''),[study,setStudy]=useState<Study>(),[services,setServices]=useState<Record<string,boolean>>({});
  const [products,setProducts]=useState<{id:string;title:string}[]>([]),[product,setProduct]=useState('');
  const [error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[creating,setCreating]=useState(false);
  const [tab,setTab]=useState(new URLSearchParams(window.location.hash.split('?')[1]||'').get('step')||'collect'),[filter,setFilter]=useState('all'),[evidenceId,setEvidenceId]=useState('');
  const [trash,setTrash]=useState(false),[confirmDelete,setConfirmDelete]=useState(false),[confirmCollect,setConfirmCollect]=useState<string[]|null>(null);
  const [title,setTitle]=useState(''),[keywords,setKeywords]=useState(''),[market,setMarket]=useState('US'),[language,setLanguage]=useState('en'),[days,setDays]=useState(365);
  const [enabled,setEnabled]=useState<string[]>(['youtube','web','reddit','facebook','instagram']),[asins,setAsins]=useState(''),[seeds,setSeeds]=useState(''),[cost,setCost]=useState(false);
  const [videoLimit,setVideoLimit]=useState(8),[commentsLimit,setCommentsLimit]=useState(100),[pageLimit,setPageLimit]=useState(10);
  const [evidenceSource,setEvidenceSource]=useState('all');
  const [importSource,setImportSource]=useState(''),[studySearch,setStudySearch]=useState('');
  const [showAllSources,setShowAllSources]=useState(false);
  const working=study?.status==='queued'||study?.status==='running';
  const report=study?.data?.report, adaptation=study?.data?.adaptation, evidence=study?.data?.evidence||[];
  const activeEvidence=evidence.filter(x=>study?.settings.sources.includes(x.source));
  const analyzing=!!(working&&study?.action==='analyze');
  const analysisFailed=study?.status==='failed'&&study?.action==='analyze';
  const blockedSources=study?.settings.sources.filter(x=>['empty','failed','verification_required'].includes(study.data?.source_results[x]?.status||'')||study.data?.source_results[x]?.phase==='verification_required')||[];
  useEffect(()=>{let alive=true;Promise.all([request<Study[]>((team?'/team':'')+'/studies'+(team?'?owner_id='+encodeURIComponent(ownerId):trash?'?deleted=true':'')),request<Record<string,boolean>>('/services'),request<{id:string;title:string}[]>('/products')]).then(([items,service,itemsProducts])=>{
    if(!alive)return;
    setList(items);setServices(service);setProducts(itemsProducts);
    const saved=new URLSearchParams(window.location.hash.split('?')[1]||'').get('study');
    const next=items.find(x=>x.id===saved)||items[0];setSelected(next?.id||'');setCreating(!next&&!trash&&!team);
  }).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[trash,team,ownerId]);
  useEffect(()=>{
    if(!selected){setStudy(undefined);return;}let alive=true;
    const load=()=>request<Study>((team?'/team':'')+'/studies/'+selected+(trash?'?deleted=true':'')).then(data=>{if(alive){setStudy(data);setList(items=>items.map(x=>x.id===data.id?data:x));}}).catch(e=>{if(alive)setError(e.message);});
    setStudy(undefined);setEvidenceId('');setImportSource('');setConfirmDelete(false);setConfirmCollect(null);void load();const timer=window.setInterval(()=>{if(!document.hidden)void load();},3000);
    return()=>{alive=false;window.clearInterval(timer);};
  },[selected,trash,team]);
  useEffect(()=>{if(selected&&!creating&&!trash)window.history.replaceState(null,'','#/category-research?study='+encodeURIComponent(selected)+'&step='+tab+(team?'&scope=team':''));},[selected,tab,creating,trash,team]);
  function scope(next:boolean){setTeam(next);setTrash(false);setSelected('');setStudy(undefined);setList([]);setCreating(false);setError('');setNotice('');window.history.replaceState(null,'','#/category-research'+(next?'?scope=team':''));}
  async function copy(){if(!study)return;setBusy(true);setError('');try{
    const result=await request<Study>('/team/studies/'+study.id+'/copy',{});
    scope(false);setSelected(result.id);setStudy(result);step('demands');
    window.history.replaceState(null,'','#/category-research?study='+result.id+'&step=demands');
    setNotice('已复制到我的调研，后续操作独立保存；未发起采集或模型调用。');
  }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  function select(id:string){setSelected(id);setCreating(false);setError('');setNotice('');window.history.replaceState(null,'','#/category-research?study='+encodeURIComponent(id)+'&step='+tab+(team?'&scope=team':''));}
  function step(next:string){setTab(next);if(selected)window.history.replaceState(null,'','#/category-research?study='+encodeURIComponent(selected)+'&step='+next);}
  function collect(names:string[]){if(names.some(x=>study?.data?.source_results[x]))setConfirmCollect(names);else void act('collect',names);}
  async function remove(){if(!study)return;setBusy(true);setError('');try{
    await request('/studies/'+study.id,undefined,'DELETE');setConfirmDelete(false);setSelected('');setStudy(undefined);
    const items=await request<Study[]>('/studies');setList(items);setCreating(!items.length);if(items[0])select(items[0].id);setNotice('调研已移入回收站，可以恢复。');
  }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function restore(){if(!study)return;setBusy(true);try{
    await request('/studies/'+study.id+'/restore',{});window.history.replaceState(null,'','#/category-research?study='+study.id+'&step=collect');setSelected('');setStudy(undefined);setTrash(false);setNotice('调研已恢复。');
  }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function create(){
    setBusy(true);setError('');try{
      const result=await request<Study>('/studies',{title,keywords:keywords.split(/[,，\n]/).map(x=>x.trim()).filter(Boolean),market,language,days,sources:enabled,
        asins:asins.split(/[,，\s]+/).filter(Boolean),seed_urls:seeds.split('\n').map(x=>x.trim()).filter(Boolean),
        video_limit:videoLimit,comments_per_video:commentsLimit,page_limit:pageLimit});
      setList(items=>[result,...items]);select(result.id);step('collect');setNotice('调研已建立。核对采集范围后，点击开始采集。');
    }catch(e){setError((e as Error).message);}finally{setBusy(false);}
  }
  async function act(action:string,onlySources?:string[]){
    if(!study)return;setBusy(true);setError('');setNotice('');try{
      setConfirmCollect(null);
      await request('/studies/'+study.id+'/actions',{action,accept_cost:cost,...(action==='collect'?{sources:onlySources||study.settings.sources,refresh:true}:{}),...(action==='adapt'?{product_id:product}:{})});
      setStudy(await request<Study>('/studies/'+study.id));setNotice(action==='collect'?'采集已排队，可以离开页面，稍后回来查看。':'分析已排队，使用当前账号的文字模型。');
    }catch(e){setError((e as Error).message);}finally{setBusy(false);}
  }
  function download(){if(!study)return;const blob=new Blob([JSON.stringify(study,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download='category-research-'+study.id+'.json';link.click();URL.revokeObjectURL(url);}
  return <section className="category-research" aria-labelledby="category-title">
    <header className="cr-heading"><div><span className="cr-eyebrow">RESEARCH STUDIO / 品类需求调研</span><h1 id="category-title">让每个产品决策，有据可循。</h1><p>从真实讨论出发，发现需求，再找到产品的机会。</p></div>{team?<button onClick={()=>scope(false)}>返回我的记录</button>:<button className="button-primary" disabled={trash||busy} onClick={()=>{setCreating(true);setError('');}}>＋ 新建品类调研</button>}</header>
    <ResearchRecordScope endpoint="/api/category-research" scope={team?'team':'mine'} ownerId={ownerId} disabled={busy} onChange={(next,id)=>{setOwnerId(id);scope(next==='team');}}/>
    <div className="cr-layout"><aside className="cr-studies" aria-label="品类调研记录"><h2>{trash?'回收站':team?'团队记录':'我的记录'} <small>{list.length}</small></h2><label className="cr-study-search">查找调研<input type="search" placeholder="名称或关键词" value={studySearch} onChange={e=>setStudySearch(e.target.value)}/></label>{!team&&<button className="cr-trash-link" onClick={()=>{setSelected('');setStudy(undefined);setCreating(false);setTrash(!trash);setError('');window.history.replaceState(null,'','#/category-research');}}>{trash?'← 返回研究档案':'查看回收站'}</button>}{list.filter(item=>(item.title+' '+(item.author_name||'')+' '+item.settings.keywords.join(' ')).toLowerCase().includes(studySearch.toLowerCase())).map(item=><button key={item.id} className={selected===item.id&&!creating?'active':''} onClick={()=>select(item.id)}><strong>{item.title}</strong>{team&&<small>{item.author_name}{item.is_mine?' · 我的记录':''}</small>}<span>{item.settings.market} · {statuses[item.status]||item.status}</span><small>{item.evidence_count} 条证据 · {date(item.updated_at)}</small></button>)}{!list.length&&<p>{trash?'回收站为空。':team?'暂无团队调研。':'建立第一份研究，让每个卖点有据可查。'}</p>}</aside>
    <div className="cr-content">
      {error&&<p className="feedback" role="alert">{error}</p>}{notice&&<p className="cr-notice" role="status">{notice}</p>}
      {creating?<form className="cr-panel cr-form" onSubmit={e=>{e.preventDefault();void create();}}><span className="cr-eyebrow">01 / 定义品类，不预设答案</span><h2>你想了解哪一类产品？</h2>
        <label>调研名称<input required maxLength={120} value={title} onChange={e=>setTitle(e.target.value)} placeholder="例如：美国金属车棚用户需求"/></label>
        <label>品类关键词<textarea required rows={2} value={keywords} onChange={e=>setKeywords(e.target.value)} placeholder="metal carport, steel car shelter（逗号或换行分隔，最多 5 个）"/></label>
        <div className="cr-fields"><label>目标市场<select value={market} onChange={e=>setMarket(e.target.value)}>{['US','GB','DE','FR','IT','ES','JP','CA','AU'].map(x=><option key={x}>{x}</option>)}</select></label><label>内容语言<select value={language} onChange={e=>setLanguage(e.target.value)}>{[['en','英语'],['de','德语'],['fr','法语'],['it','意大利语'],['es','西班牙语'],['ja','日语'],['zh','中文']].map(([value,label])=><option value={value} key={value}>{label}</option>)}</select></label><label>调研范围<select value={days} onChange={e=>setDays(Number(e.target.value))}>{[[30,'近 30 天'],[90,'近 90 天'],[365,'近一年'],[1095,'近三年']].map(([value,label])=><option value={value} key={value}>{label}</option>)}</select></label></div>
        <fieldset><legend>选择证据来源</legend><div className="cr-source-options">{Object.entries(sources).map(([id,label])=><label key={id} className={enabled.includes(id)?'checked':''}><input type="checkbox" checked={enabled.includes(id)} onChange={e=>setEnabled(e.target.checked?[...enabled,id]:enabled.filter(x=>x!==id))}/><strong>{label}</strong><small>{['youtube','sellersprite'].includes(id)?services[id]?'团队密钥已配置':'管理员需配置密钥':'自动搜索＋公开内容读取'}</small></label>)}</div></fieldset>
        {enabled.includes('sellersprite')&&<label>品类代表商品 ASIN<input value={asins} onChange={e=>setAsins(e.target.value)} placeholder="最多 3 个；用于品类采样，不代表我们自己的产品"/></label>}
        <details><summary>补充来源与采集范围</summary><div className="cr-fields"><label>有效视频目标<input type="number" min={1} max={15} required value={videoLimit} onChange={e=>setVideoLimit(Number(e.target.value))}/></label><label>每视频评论上限<input type="number" min={10} max={200} required value={commentsLimit} onChange={e=>setCommentsLimit(Number(e.target.value))}/></label><label>有效网页目标<input type="number" min={1} max={15} required value={pageLimit} onChange={e=>setPageLimit(Number(e.target.value))}/></label></div><label>允许公开读取的种子链接（可选）<textarea rows={3} value={seeds} onChange={e=>setSeeds(e.target.value)} placeholder="每行一个 HTTPS 链接，最多 25 个，各平台分别识别。"/></label><p>YouTube 目标 {videoLimit} 个有效视频，每个最多 {commentsLimit} 条顶层评论；每个网页或社媒来源目标 {pageLimit} 页，失败后补位，数量取决于来源可用性。</p><p>Reddit 通过独立浏览器读取官网搜索、帖子正文及已加载评论，遇到验证需在后台电脑人工完成；Facebook、Instagram 仍尝试公开帖文读取。采集均有上限，不代表完整评论。</p></details>
        <p className="cr-muted">第一步只研究品类，暂不传入产品资料。配置密钥请前往 <a href="#/admin">管理中心 → 团队数据源</a>；文字分析使用个人模型配置。</p><button className="button-primary" disabled={busy||!enabled.length}>{busy?'正在建立…':'建立调研档案'}</button>
      </form>:trash?<section className="cr-panel"><h3>{study?.title||'回收站'}</h3><p>{study?`已保留 ${study.evidence_count} 条证据及已有报告，恢复后可继续操作。`:'回收站中没有调研。'}</p>{study&&<button className="button-primary" disabled={busy} onClick={()=>void restore()}>恢复调研</button>}</section>:team?(study?<TeamResearch study={study} busy={busy} onCopy={()=>void copy()}/>:<section className="cr-panel"><p>选择一份团队调研，查看证据与分析结果。</p></section>):study?<>
        <div className="cr-study-heading"><div><span className="cr-eyebrow">{study.settings.market} / {study.settings.language.toUpperCase()} / {study.settings.days} DAYS</span><h2>{study.title}</h2><p>{study.settings.keywords.join(' · ')}</p></div><div className="cr-record-actions"><span className={'cr-state '+(working?'working':'')}>{statuses[study.status]||study.status}</span><button className="cr-delete" disabled={busy||working} onClick={()=>setConfirmDelete(true)}>删除调研</button></div></div>
        <nav aria-label="调研步骤"><ol className="cr-steps">{[['settings','采集设置'],['collect','来源采集'],['demands','品类需求'],['adapt','产品适配']].map(([id,label],i)=><li key={id} className={(tab===id||(tab==='evidence'&&id==='collect')?'current ':'')+((id==='collect'&&evidence.length)||(id==='demands'&&report)||(id==='adapt'&&adaptation)?'done':'')}><button aria-label={label} aria-current={tab===id?'step':undefined} onClick={()=>step(id)}><b>{String(i+1).padStart(2,'0')}</b><span>{label}<small>{id==='settings'?`${study.settings.sources.length} 个来源`:id==='collect'?`${evidence.length} 条累计证据`:id==='demands'?study.data?.report_stale?'待重新分析':report?`${report.demands.length} 个主题`:'等待分析':study.data?.adaptation_stale?'待重新适配':adaptation?.product.title||'有依据再提炼卖点'}</small></span></button></li>)}</ol></nav>
        <div className="cr-overview" aria-label="调研概览"><div><small>已启用来源</small><strong>{study.settings.sources.length}<span>/ 6</span></strong></div><div><small>当前可分析证据</small><strong>{activeEvidence.length}<span>条</span></strong></div><div><small>需求主题</small><strong>{report?.demands.length||0}<span>{study.data?.report_stale?'待更新':'项'}</span></strong></div><div className={blockedSources.length?'needs-attention':''}><small>需要处理的来源</small><strong>{blockedSources.length}<span>个</span></strong></div></div>
        {study.error&&<p className="feedback" role="alert">{study.error}</p>}
        {working&&<p className="cr-progress" role="status">正在{study.action==='collect'?'采集来源内容':study.action==='analyze'?'分析品类需求':'适配产品资料'}，可切换步骤查看已有结果；页面会自动更新。</p>}
        {tab==='settings'&&<CollectionEditor key={study.id} study={study} services={services} disabled={!!(busy||working)} onSaved={value=>{setStudy(value);setNotice('采集范围已保存，已有证据保留。');step('collect');}}/>}
        {(tab==='collect'||tab==='evidence')&&<section className="cr-panel cr-collection-panel"><div className="cr-actions"><div><span className="cr-eyebrow">01 / COLLECT THE EVIDENCE</span><h3>来源采集</h3><p>按来源独立运行，保留每一条有效证据。</p></div><div><button className="button-primary" disabled={busy||working||(study.settings.sources.includes('sellersprite')&&!cost)} onClick={()=>collect(study.settings.sources)}>{Object.keys(study.data?.source_results||{}).length?'重新采集已启用来源':'开始采集'}</button><button disabled={!evidence.length} onClick={download}>导出研究档案</button></div></div>
          <div className={'cr-connection-note '+(services.brave?'configured':'')}><span aria-hidden="true">{services.brave?'✓':'i'}</span><div><strong>{services.brave?'搜索接口已配置':'当前使用免费采集路径'}</strong><p>{services.brave?'配置状态不代表已获取帖子；请查看下方实际采集结果。':'Reddit 使用官网浏览器搜索并读取正文与评论，首次可能需要在后台电脑人工验证；公开论坛使用免费接口，其他社媒尽力采集。'}</p></div><a href="#/admin">团队数据源 ↗</a></div>
          {study.settings.sources.includes('sellersprite')&&<label className="cr-checkbox"><input type="checkbox" checked={cost} onChange={e=>setCost(e.target.checked)}/>我确认站内 MCP 最多调用 {study.settings.asins.length*2} 次评论查询，可能扣额度；按实际返回记录。</label>}
          <p className="cr-muted">采集目标：{study.settings.video_limit} 个视频 × 每个最多 {study.settings.comments_per_video} 条评论；每个网页或社媒来源最多 {study.settings.page_limit} 篇。实际数量取决于相关内容和访问情况。</p>
          <div className="cr-source-display"><span>本次启用 {study.settings.sources.length} 个来源</span><button aria-pressed={showAllSources} onClick={()=>setShowAllSources(!showAllSources)}>{showAllSources?'只看已启用来源':'显示全部来源'}</button></div>
          <div className="cr-source-grid">{Object.keys(sources).filter(source=>showAllSources||study.settings.sources.includes(source)).map(source=><SourceCard key={source} source={source} result={study.data?.source_results[source]} enabled={study.settings.sources.includes(source)} count={evidence.filter(x=>x.source===source).length} imported={evidence.filter(x=>x.source===source&&x.acquisition==='user_import').length} keywords={study.settings.keywords} disabled={!!(busy||working||(source==='sellersprite'&&!cost))} onCollect={()=>collect([source])} onSettings={()=>step('settings')} onImport={()=>setImportSource(source)}/>)}</div>
          {working&&<p className="cr-progress" role="status">正在{study.action==='collect'?'采集来源内容':study.action==='analyze'?'分析品类需求':'适配产品资料'}，页面会自动更新；切换页面后仍会继续。</p>}
          {!!study.data?.collection_runs?.length&&<details className="cr-run-history"><summary>最近 {study.data.collection_runs.length} 轮采集记录</summary>{study.data.collection_runs.map(run=><div key={run.id}><strong>{date(run.finished_at)}</strong>{Object.entries(run.results).map(([name,result])=><p key={name}>{sources[name]}：{statuses[result.status]||result.status} · 获取 {result.retrieved||0} 条 · 新增 {result.new_count||0} 条</p>)}</div>)}</details>}
          <div className="cr-next-step"><div><strong>{activeEvidence.length?'证据已保存，可以继续分析':'先取得原文，再生成结论'}</strong><p>{activeEvidence.length?`${activeEvidence.length} 条当前来源证据可供分析；无需等待每个平台都成功。`:'可以单独重试某个来源，或补录实际阅读到的公开原文。'}</p></div><button disabled={!activeEvidence.length} onClick={()=>step('demands')}>进入品类需求 →</button></div>
        </section>}
        {(tab==='collect'||tab==='evidence')&&importSource&&!working&&<EvidenceImport key={study.id+importSource} study={study} source={importSource} onClose={()=>setImportSource('')} onSaved={id=>{setImportSource('');setNotice('原文已保存（重复内容自动去重），可继续分析；补录来源未经系统独立核验。');setEvidenceId(id);setEvidenceSource('all');void request<Study>('/studies/'+study.id).then(setStudy).catch(e=>setError(e.message));step('evidence');}}/>}
        {(tab==='collect'||tab==='evidence')&&<nav className="cr-tabs" aria-label="采集内容"><button aria-pressed={tab==='collect'} onClick={()=>step('collect')}>来源状态</button><button aria-pressed={tab==='evidence'} onClick={()=>step('evidence')}>原始证据</button><button onClick={()=>step('demands')}>进入品类需求 →</button></nav>}
        {tab==='demands'&&<section className="cr-panel" aria-label="品类需求分析"><div className="cr-actions"><div><h3>建立品类需求</h3><p>仅分析已启用来源的证据，不传入本产品资料。当前可分析 {activeEvidence.length} 条。</p></div><button className="button-primary" disabled={busy||working||!activeEvidence.length} onClick={()=>void act('analyze')}>{busy?'提交中…':analyzing?study.status==='queued'?'分析排队中…':'正在分析…':analysisFailed?'重试分析品类需求':report?'重新分析品类需求':'分析品类需求'}</button></div>
          {analyzing&&<div className="cr-analysis-state is-running" role="status"><strong>{study.status==='queued'?'分析请求已提交，等待执行':'正在归纳需求并核对原文引用'}</strong><p>正在处理本轮证据，结果会自动更新。可以离开后返回查看，无需重复点击。</p>{report&&<small>下方保留上次成功报告，本轮完成后更新。</small>}</div>}
          {analysisFailed&&<div className="cr-analysis-state is-failed" role="alert"><strong>本次需求分析未完成</strong><p>{study.error||'分析未完成，请手动重试。'}</p><small>采集证据{report?'和上次成功报告均':'已'}保留。点击“重试分析品类需求”会重新调用文字模型，不会重新采集。</small></div>}
          {error&&<p role="alert" className="feedback">{error}</p>}
          {study.data?.report_stale&&<p className="cr-notice">来源或证据已更新，下方是上次报告，请重新分析后再适配产品。</p>}{!activeEvidence.length&&<button onClick={()=>step('collect')}>前往来源采集</button>}</section>}
        {tab==='demands'&&(report?<><section className="cr-summary"><span className="cr-eyebrow">WHAT PEOPLE CARE ABOUT</span><h3>品类洞察</h3><p>{report.summary}</p><small>{report.method}</small></section><div className="cr-filter"><button className={filter==='all'?'active':''} onClick={()=>setFilter('all')}>全部</button>{Object.entries(kinds).map(([id,label])=><button key={id} className={filter===id?'active':''} onClick={()=>setFilter(id)}>{label}</button>)}</div>{report.demands.filter(x=>filter==='all'||x.kind===filter).map(d=><article className="cr-demand cr-panel" key={d.id}><div className="cr-demand-top"><span className="cr-rank">{String(d.rank).padStart(2,'0')}</span><div><small>{kinds[d.kind]} · {d.severity==='high'?'高影响':d.severity==='medium'?'中等影响':'一般影响'}</small><h3>{d.title}</h3></div><strong className="cr-count">{d.mentions_count}<small>/ {d.sample_count} 条样本</small></strong></div><p>{d.explanation}</p><div className="cr-tags">{Object.entries(d.source_counts).map(([k,v])=><span key={k}>{sources[k]} {v}</span>)}<span>独立讨论 / 商品 {d.discussion_count}</span><span>正向 {d.sentiment_counts.positive} · 负向 {d.sentiment_counts.negative} · 混合 {d.sentiment_counts.mixed} · 中性 {d.sentiment_counts.neutral}</span></div><details><summary>查看 {d.mentions.length} 条原文依据</summary>{d.mentions.map(m=><blockquote key={m.evidence_id}><p>“{m.quote}”</p><button onClick={()=>{setEvidenceId(m.evidence_id);setTab('evidence');}}>查看来源全文与时间 →</button></blockquote>)}</details></article>)}<details className="cr-panel"><summary>研究限制</summary>{report.limitations.map((x,i)=><p key={i}>{x}</p>)}<p>本轮为有限样本，网页数量与评论数量含义不同，不代表全品类或所有消费者。</p></details></>:!analyzing&&!analysisFailed&&<div className="cr-empty"><span>02</span><h3>先让证据说话</h3><p>采集完成后，点击“分析品类需求”。系统会从原文归纳主题，不预设本产品能解决哪些问题。</p></div>)}
        {tab==='evidence'&&<section className="cr-evidence"><label>筛选证据来源<select value={evidenceSource} onChange={e=>{setEvidenceSource(e.target.value);setEvidenceId('');}}><option value="all">全部来源</option>{Object.entries(sources).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label><p className="cr-muted">累计去重 {evidence.length} 条，其中当前启用来源 {activeEvidence.length} 条。网页按篇、Reddit 与 YouTube 评论按条保存；同一帖的多条评论不代表多个独立购买者。</p>{evidenceId&&<button onClick={()=>{setEvidenceId('');setEvidenceSource('all');}}>显示全部证据</button>}{evidence.filter(x=>(!evidenceId||x.id===evidenceId)&&(evidenceSource==='all'||x.source===evidenceSource)).map(x=><article className="cr-panel" key={x.id}><div className="cr-tags"><span>{sources[x.source]}</span><span>{x.kind==='post_excerpt'?'公开帖文摘要（非完整正文）':x.kind==='post'?'公开帖文':x.kind==='page'?'网页正文':x.kind==='review'?'买家评论':x.source==='reddit'?'Reddit 评论与回复':'视频顶层评论'}</span>{x.acquisition==='user_import'&&<span className="cr-provenance">人工补录 · 未独立核验</span>}{x.acquisition==='official_public_api'&&<span>官方公开接口 · {x.provider}</span>}{x.acquisition==='official_browser'&&<span>官网浏览器采集 · Reddit</span>}{!study.settings.sources.includes(x.source)&&<span>来源已停用 · 不参与当前分析</span>}</div><h3>{x.title||'用户讨论'}</h3><a href={x.url} target="_blank" rel="noreferrer">查看原始来源 ↗</a><small>发布时间：{x.published_at?date(x.published_at):'未知（无法确认时间范围）'} · 采集时间：{date(x.collected_at)}</small>{x.scope&&<p className="cr-muted">{x.scope}</p>}<details open={!!evidenceId}><summary>读取保存的正文</summary><p className="cr-original">{x.text}</p></details></article>)}{!evidence.length&&<p className="cr-empty">尚无采集证据。</p>}</section>}
        {tab==='adapt'&&<><section className="cr-panel"><span className="cr-eyebrow">MATCH THE PRODUCT, KEEP THE FACTS</span><h3>把品类机会映射到我们的产品</h3><p>只读取产品信息卡和简介，逐项说明已支持、待核实与改进机会。</p>
          {(study.data?.report_stale||study.data?.adaptation_stale)&&<p className="cr-notice">依据已更新，下面是上次适配结果；请先更新品类需求，再重新适配。</p>}
          <div className="cr-actions"><label>选择产品<select value={product} onChange={e=>setProduct(e.target.value)}><option value="">请选择当前账号的产品资料</option>{products.map(x=><option key={x.id} value={x.id}>{x.title}</option>)}</select></label><button className="button-primary" disabled={busy||working||!report||!product||study.data?.report_stale} onClick={()=>void act('adapt')}>分析产品适配</button></div>
          {!products.length&&<p>暂无产品资料，请先到 <a href="#/products">产品资料</a> 创建产品。</p>}{(!report||study.data?.report_stale)&&<button onClick={()=>step('demands')}>前往品类需求</button>}</section>{adaptation&&<><section className="cr-summary"><h3>{adaptation.product.title}</h3><p>{adaptation.summary}</p><small>基于产品版本 {adaptation.product.revision} 的信息卡快照；产品更新后请重新适配。</small></section>{adaptation.matches.map(m=><article className="cr-panel" key={m.demand_id}><span className={'cr-fit '+m.fit}>{fits[m.fit]}</span><h3>{report?.demands.find(x=>x.id===m.demand_id)?.title}</h3>{m.claim&&<p><strong>可用卖点：</strong>{m.claim}</p>}<p>{m.recommendation}</p>{m.product_quote&&<blockquote>产品资料依据：“{m.product_quote}”</blockquote>}</article>)}</>}</>}
      </>:<p className="cr-empty">正在读取研究档案…</p>}
      {confirmDelete&&study&&<section role="alertdialog" aria-labelledby="cr-delete-title" className="cr-panel cr-confirm"><h3 id="cr-delete-title">删除“{study.title}”？</h3><p>移入回收站后从正常列表隐藏，证据与报告保留，可恢复。</p><div className="cr-actions"><button disabled={busy} onClick={()=>setConfirmDelete(false)}>取消删除</button><button className="cr-delete" disabled={busy} onClick={()=>void remove()}>确认移入回收站</button></div></section>}
      {confirmCollect&&<section role="alertdialog" aria-labelledby="cr-recollect-title" className="cr-panel cr-confirm"><h3 id="cr-recollect-title">重新采集所选来源？</h3><p>{confirmCollect.map(x=>sources[x]).join('、')}：将重新发出请求，可能消耗 API 配额或 MCP 额度。已有证据保留并去重，新增证据后旧报告会标记待更新。</p><div className="cr-actions"><button onClick={()=>setConfirmCollect(null)}>取消采集</button><button className="button-primary" disabled={busy} onClick={()=>void act('collect',confirmCollect)}>确认重新采集</button></div></section>}
    </div></div>
  </section>;
}
