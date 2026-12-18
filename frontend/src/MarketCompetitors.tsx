import { useEffect, useRef, useState } from 'react';
import { array, display, marketRequest, object, type Data, type MarketQuery } from './marketInsightApi';
import { createRequestId } from './requestId';
import { formatTaskTime } from './imageTaskApi';
import { useAuth } from './AuthGate';
import './market-competitors.css';

const states = {queued:'等待采集',running:'采集中',succeeded:'本轮采集完成',partial:'部分完成',failed:'未完成',unknown:'费用或结果待确认'};
const modes:Record<string,string> = {overview:'竞品概览',deep:'竞品深度研究',campaign:'单活动下钻'};
type Review = {keyword:string;relevance:string;intent:string;own_coverage:string;basis:string};
interface Report {title:string;generated_at:string;asin:string;country:string;status:string;cost_credits:number|null;limitations:string;error:string;findings:{title:string;observation:string;basis:string;meaning:string;validation:string;confidence:string;evidence_refs:string[]}[];sources:MarketQuery[];market_source_records?:MarketQuery[];market_report?:{scope:Data;sections:{title:string;observations:string[];source_ids:string[];available:boolean}[];limitations:string;warnings:string[];sources:Data[]}}
function download(name:string, value:string, type:string) {
  const url=URL.createObjectURL(new Blob([value],{type:type+';charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download=name;a.click();URL.revokeObjectURL(url);
}
function reportMarkdown(r:Report) {
  return [`# ${r.title}`,`${r.country} · ${r.asin} · ${r.generated_at}`,`采集状态：${r.status}；累计费用：${r.cost_credits??'待确认'} Credits`,r.error,r.limitations,
    ...r.findings.flatMap(f=>[`## ${f.title}`,`观察：${f.observation}`,`依据：${f.basis}`,`含义：${f.meaning}`,`验证：${f.validation}`,`置信度：${f.confidence}`,`来源：${f.evidence_refs.join('；')}`]),
    ...(r.market_report?['## 同项目类目研究（独立统计范围）',JSON.stringify(r.market_report.scope),r.market_report.limitations,...r.market_report.sections.flatMap(s=>[`### ${s.title}`,...(s.available?s.observations:['资料不足，待补充']),`来源：${s.source_ids.join('；')}`]),...r.market_report.warnings,'### 类目来源索引','```json',JSON.stringify(r.market_report.sources,null,2),'```']:[]),
    '## 来源索引',...[...r.sources,...(r.market_source_records||[])].flatMap(q=>[`### ${q.id}`,`${q.tool} · ${q.updated_at}`,'```json',JSON.stringify(q,null,2),'```'])].join('\n\n');
}

export default function MarketCompetitors({studyId,marketplace,enabled,queries,onSubmitted,category}:{studyId:string;marketplace:string;enabled:boolean;queries:MarketQuery[];onSubmitted:(query:MarketQuery)=>void;category?:{id:string;provider:string;month:string}}) {
  const {user}=useAuth();
  const runs=queries.filter(q=>q.tool==='local.competitor.collect');
  const [asin,setAsin]=useState(''),[mode,setMode]=useState('overview'),[goal,setGoal]=useState('');
  const [budget,setBudget]=useState(30),[pages,setPages]=useState(5),[accept,setAccept]=useState(false);
  const [selected,setSelected]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [products,setProducts]=useState<{id:string;title:string}[]>([]),[productId,setProductId]=useState(''),[facts,setFacts]=useState(''),[share,setShare]=useState(false);
  const [reviews,setReviews]=useState<Record<string,Review>>({}),[search,setSearch]=useState(''),[termPage,setTermPage]=useState(0);
  const [report,setReport]=useState<Report|null>(null),[opportunityId,setOpportunityId]=useState('');
  const request=useRef<{key:string;id:string}|null>(null), reportEpoch=useRef(0);
  const panelRef=useRef<HTMLElement>(null);
  const run=runs.find(q=>q.id===selected)||runs[0];
  const result=object(run?.result),modules=object(result.modules),overview=object(modules.overview||run?.arguments.anchor),scope=object(overview.scope),period=object(overview.period);
  const isCampaign=run?.arguments.mode==='campaign';
  const keywords=array(object(modules[isCampaign?'campaign_keywords':'keywords'])[isCampaign?'keywords':'list']);
  const campaigns=array(object(modules.campaigns).campaigns);
  const active=run?.status==='queued'||run?.status==='running';
  const opportunity=queries.find(q=>q.id===opportunityId&&q.arguments.source_id===run?.id)||queries.find(q=>q.section==='opportunities'&&q.arguments.source_id===run?.id);
  const uncertainLedger=array(result.calls).some(c=>c.status==='pending'||c.status==='unknown');
  const filtered=keywords.filter(k=>String(k.searchTerm||k.keyword||'').toLowerCase().includes(search.toLowerCase()));
  const termPages=Math.ceil(filtered.length/20);
  useEffect(()=>{let live=true;marketRequest<typeof products>('/competitor-products').then(v=>{if(live)setProducts(v);}).catch(()=>{if(live)setNotice('个人产品列表暂不可用，仍可手动填写产品事实。');});return()=>{live=false;};},[]);
  useEffect(()=>{setReviews({});setSearch('');setTermPage(0);setOpportunityId('');setReport(null);reportEpoch.current++;setShare(false);},[run?.id]);
  useEffect(()=>{setReport(null);reportEpoch.current++;},[run?.updated_at,opportunity?.id]);
  useEffect(()=>{setReport(null);reportEpoch.current++;},[category?.id,category?.provider,category?.month]);
  async function act(fn:()=>Promise<void>) {if(busy)return;setBusy(true);setError('');setNotice('');try{await fn();}catch(e){setError(e instanceof Error?e.message:'操作未完成');}finally{setBusy(false);}}
  async function collect(campaign?:Data) {
    const body={asin:campaign?String(run?.arguments.asin):asin.trim().toUpperCase(),mode:campaign?'campaign':mode,max_credits:budget,max_pages:pages,
      user_task:campaign?String(run?.arguments.user_task):goal.trim(),accept_cost:accept,
      ...(campaign?{source_id:run?.id,campaign_id:campaign.id,campaign_type:campaign.type}:{})};
    const key=JSON.stringify(body);
    if(!request.current||request.current.key!==key)request.current={key,id:createRequestId()};
    const q=await marketRequest<MarketQuery>(`/studies/${studyId}/competitors`,'POST',{...body,request_id:request.current.id});
    request.current=null;onSubmitted(q);setSelected(q.id);setAccept(false);setNotice('调研已进入后台队列，可离开页面后返回查看。');
  }
  function review(k:Data):Review {const word=String(k.searchTerm||k.keyword||'');return reviews[word]||{keyword:word,relevance:'unknown',intent:'other',own_coverage:'unknown',basis:''};}
  function update(k:Data,patch:Partial<Review>) {const value=review(k);setReviews(old=>({...old,[value.keyword]:{...value,...patch}}));}
  async function saveOpportunities() {
    if(!run)return;
    const body={source_id:run.id,product_id:productId||null,product_facts:facts,terms:Object.values(reviews),confirm_team_share:share};
    const key=JSON.stringify(body);
    if(!request.current||request.current.key!==key)request.current={key,id:createRequestId()};
    const q=await marketRequest<MarketQuery>(`/studies/${studyId}/opportunities`,'POST',{...body,request_id:request.current.id});
    request.current=null;onSubmitted(q);setOpportunityId(q.id);setNotice('关键词判断已保存为新版本；现在可以整理竞品研究报告。');
  }
  async function generateReport() {
    if(!run)return;
    const epoch=++reportEpoch.current;
    const r=await marketRequest<Report>(`/studies/${studyId}/competitor-report?`+new URLSearchParams({source_id:run.id,...(opportunity?{opportunity_id:opportunity.id}:{}),...(category?{category_id:category.id,provider:category.provider,month:category.month}:{})}));
    if(epoch===reportEpoch.current)setReport(r);
  }
  return <section className="mi-panel mi-competitors" aria-label="竞品深度研究" ref={panelRef}>
    <div className="mi-section-heading"><div><span className="mi-report-kicker">COMPETITIVE INTELLIGENCE</span><h3>竞品研究 → 关键词机会 → 证据报告</h3></div><span>{marketplace} · 西柚洞察</span></div>
    <p className="mi-muted">概览看清产品与父体范围；深度研究增加活动清单、目标子体关键词和日趋势。单活动详情与词表由你另行选择，不会自动扫描全部活动。</p>
    {error&&<p className="feedback feedback-warning" role="alert">{error}</p>}{notice&&<p className="mi-notice" role="status">{notice}</p>}
    <form onSubmit={e=>{e.preventDefault();void act(()=>collect());}}>
      <div className="mi-search-grid"><label>竞品子 ASIN<input value={asin} onChange={e=>{setAsin(e.target.value.toUpperCase());setAccept(false);}} pattern="[A-Z0-9]{10}" maxLength={10} placeholder="输入 10 位 ASIN" required/></label>
      <label>研究深度<select value={mode} onChange={e=>{setMode(e.target.value);setAccept(false);}}><option value="overview">概览 · 商品 / 父体 / 子体流量</option><option value="deep">深度 · 另含活动 / 词表 / 日趋势</option></select></label>
      <label>本轮累计预算（Credits）<input type="number" min={8} max={1000} value={budget} onChange={e=>{setBudget(Number(e.target.value));setAccept(false);}} required/></label>
      <label>每张清单最多页数<input type="number" min={1} max={50} value={pages} onChange={e=>{setPages(Number(e.target.value));setAccept(false);}} required/></label></div>
      <label className="mi-research-goal">本次研究目标<textarea rows={2} maxLength={2000} value={goal} onChange={e=>setGoal(e.target.value)} placeholder="例如：研究这款车棚覆盖哪些需求词、哪些内容适合我的产品" required/></label>
      <div className="mi-cost"><label><input type="checkbox" checked={accept} onChange={e=>setAccept(e.target.checked)}/>确认按以上上限采集。概览预留约 8 Credits；深度和活动下钻按实际分页扣费，费用以来源返回为准。</label></div>
      <button disabled={busy||!accept||!enabled}>{busy?'正在提交…':'开始竞品研究 →'}</button>
    </form>
    {!!runs.length&&<>
      <div className="mi-competitor-toolbar"><label>查看研究版本<select value={run?.id||''} onChange={e=>setSelected(e.target.value)}>{runs.map(q=><option key={q.id} value={q.id}>{String(q.arguments.asin)} · {modes[String(q.arguments.mode)]} · {states[q.status]} · {formatTaskTime(q.created_at)}</option>)}</select></label><span className="mi-tag">{run&&states[run.status]}</span></div>
      <div className="mi-metrics"><div><span>已发生费用</span><strong>{display(result.cost_credits)} <small>Credits</small></strong></div><div><span>累计预算</span><strong>{display(result.max_credits)}</strong></div><div><span>父体 / 实际变体</span><strong>{scope.parentAsin?String(scope.parentAsin):'—'}</strong><small>{Array.isArray(scope.includedVariationAsins)?scope.includedVariationAsins.length:'—'} 个 · {scope.truncated===false?'范围未截断':scope.truncated===true?'范围已截断':'完整性未知'}</small></div><div><span>父体实际统计期间</span><p>{String(period.startDate||'未提供')}<br/>{String(period.endDate||'未提供')}</p></div></div>
      {run?.error&&<p role="alert" className="feedback feedback-warning">{run.error}</p>}
      {run?.arguments.mode==='overview'&&!active&&<button className="button-secondary" onClick={()=>{setAsin(String(run.arguments.asin));setGoal(String(run.arguments.user_task));setMode('deep');setAccept(false);panelRef.current?.scrollIntoView({behavior:'smooth',block:'start'});}}>继续研究此竞品的活动与关键词 →</button>}
      {run?.status==='unknown'&&<p className="mi-muted">请先由发起人核对服务商任务和扣费。此状态不会自动重发请求。</p>}
      {run?.status==='unknown'&&(run.owner_id===user.id||user.role==='admin')&&<button className="button-secondary" disabled={busy} onClick={()=>void act(async()=>{const q=await marketRequest<MarketQuery>(`/queries/${run.id}/resolve`,'POST',{});onSubmitted(q);setNotice('已解除待确认锁定。原费用记录保留；存在不明调用的旧版不能续采，如需重查请显式新建研究并确认预算。');})}>我已核对服务商状态，解除待确认</button>}
      {run&&(run.status==='partial'||run.status==='failed')&&(run.owner_id===user.id||user.role==='admin')&&!uncertainLedger&&<button className="button-secondary" disabled={busy||!accept||!enabled||budget<Number(result.cost_credits||0)} onClick={()=>void act(async()=>{const q=await marketRequest<MarketQuery>(`/queries/${run.id}/resume-competitor`,'POST',{max_credits:budget,max_pages:pages,accept_cost:accept});onSubmitted(q);setAccept(false);setNotice('已提交续采；成功响应会复用，预算按该版本累计计算。');})}>按上方预算与页数继续采集</button>}
      <div className="mi-report-grid">{array(object(modules.product).entities).map((p,i)=><article key={'product'+i}><span className="mi-report-kicker">PRODUCT EVIDENCE</span><h4>{String(p.title||p.asin)}</h4><p>{String(p.brand||'品牌未提供')} · {p.currency?String(p.currency):'币种未提供'} {display(p.price)} · 评分 {display(p.stars)} / 评价数 {display(p.ratings)}</p>{Array.isArray(p.bulletPoint)&&p.bulletPoint.map((b,j)=><p key={j}>{String(b)}</p>)}</article>)}
      {array(object(modules.traffic).entities).map((p,i)=><article key={'traffic'+i}><h4>目标子体 · 近七天流量快照</h4><p>自然流量得分 {display(p.organicTraffic)} · 广告流量得分 {display(p.advertisingTraffic)}</p><p className="mi-muted">得分不是实际点击或订单；来源未给出准确日期时，不默认等于父体统计期间。</p></article>)}</div>
      {!!array(overview.trafficDistribution).length&&<div className="mi-metrics">{array(overview.trafficDistribution).map((p,i)=><div key={i}><span>父体 · {String(p.source)}</span><strong>{display(p.shareOfTotalTraffic,true)}</strong><small>流量得分 {display(p.traffic)}</small></div>)}</div>}
      {Object.entries(object(result.coverage)).map(([k,v])=>{const c=object(v);return <p className="mi-muted" key={k}>{k==='campaigns'?'活动清单':k==='keywords'?'子体词表':k==='trend'?'日趋势':'活动词表'}：{String(c.received??0)} / {String(c.total??'未知')} {k==='trend'?'天':'条'} · {c.complete?'所请求清单完整':'部分覆盖'}</p>;})}
      {modules.trend!=null&&<details className="mi-source"><summary>查看目标子体日趋势 · 自然与广告分列</summary><p>{String(object(modules.trend).dateRangeNotice||'实际日期见下表；未返回日期不填零。')}</p><table><thead><tr><th>日期</th><th>自然流量得分</th><th>广告流量得分</th></tr></thead><tbody>{array(object(modules.trend).trends).map((d,i)=><tr key={i}><td>{String(d.date)}</td><td>{display(object(d.summaryTraffic).organic)}</td><td>{display(object(d.summaryTraffic).advertising)}</td></tr>)}</tbody></table></details>}
      {modules.campaign_detail!=null&&<details className="mi-source"><summary>活动详情与变体贡献</summary><p>活动 {String(run?.arguments.campaign_id)} / {String(run?.arguments.campaign_type)}。未提供广告组层。未返回贡献与明确为零分开解释。</p><table><thead><tr><th>变体</th><th>本活动流量得分</th><th>贡献状态</th></tr></thead><tbody>{array(object(modules.campaign_detail).variations).map((v,i)=><tr key={i}><td>{String(v.asin)}</td><td>{display(v.traffic)}</td><td>{typeof v.traffic==='number'?(v.traffic>0?'有正贡献':v.traffic===0?'明确为零':'数值异常'):'未知'}</td></tr>)}</tbody></table></details>}
      {!!campaigns.length&&<details className="mi-source"><summary>广告活动清单 · {campaigns.length} 条 · 选择活动下钻</summary><p>使用来源实际活动 ID 与类型。下钻会产生新的费用，按上方预算单独计费，请先勾选费用确认。</p><div className="mi-table-wrap"><table><thead><tr><th>活动</th><th>类型 / 身份</th><th>广告流量得分</th><th>父体广告份额</th><th>操作</th></tr></thead><tbody>{campaigns.map((c,i)=><tr key={i}><td>{String(c.name||'未命名')}</td><td>{String(c.type)}<small>{String(c.id)}</small></td><td>{display(c.traffic)}</td><td>{display(c.shareOfParentAdTraffic,true)}</td><td><button className="button-secondary" disabled={busy||active||!accept||!enabled||run?.status==='unknown'} onClick={()=>void act(()=>collect(c))}>研究此活动</button></td></tr>)}</tbody></table></div></details>}
      {!!keywords.length&&<div className="mi-opportunities"><div className="mi-section-heading"><div><span className="mi-report-kicker">KEYWORD OPPORTUNITIES</span><h4>用产品事实筛选机会</h4></div><span>已选择 {Object.keys(reviews).length} / 500 个词</span></div>
        <div className="mi-search-grid"><label>自家产品资料<select value={productId} onChange={e=>{setProductId(e.target.value);setShare(false);}}><option value="">手动填写产品事实</option>{products.map(p=><option key={p.id} value={p.id}>{p.title}</option>)}</select></label><label>筛选已采集关键词<input value={search} onChange={e=>{setSearch(e.target.value);setTermPage(0);}} placeholder="搜索关键词"/></label></div>
        {!productId&&<label className="mi-research-goal">产品事实与适用边界<textarea value={facts} maxLength={24000} rows={3} onChange={e=>{setFacts(e.target.value);setShare(false);}} placeholder="填写真实尺寸、材质、功能与用途，为相关性判断提供依据"/></label>}
        <p className="mi-muted">选择已确认分析的个人产品，或填写事实。相关性与自家覆盖由你确认；不把竞品观测当成自家订单、花费或已验证盈利。</p>
        <div className="mi-table-wrap"><table className="mi-term-table"><thead><tr><th>选择 / 关键词</th><th>相关性 / 意图</th><th>自家覆盖</th><th>判断依据</th></tr></thead><tbody>{filtered.slice(termPage*20,termPage*20+20).map((k,i)=>{const r=review(k);return <tr key={i}><td><label><input type="checkbox" aria-label={'选择关键词 '+r.keyword} checked={!!reviews[r.keyword]} disabled={!reviews[r.keyword]&&Object.keys(reviews).length>=500} onChange={e=>{if(e.target.checked)update(k,{});else setReviews(old=>{const next={...old};delete next[r.keyword];return next;});}}/>{r.keyword}</label><small>观测流量占比 {display(object(object(k.trafficSummary).trafficRatio).total??object(k.trafficSummary).trafficRatio,true)}</small></td><td><select aria-label={r.keyword+' 相关性'} value={r.relevance} onChange={e=>update(k,{relevance:e.target.value})}><option value="unknown">待确认</option><option value="relevant">相关</option><option value="unrelated">不相关</option></select><select aria-label={r.keyword+' 意图'} value={r.intent} onChange={e=>update(k,{intent:e.target.value})}>{Object.entries({category:'品类',size:'尺寸',material:'材质',scene:'场景',function:'功能',brand:'品牌',other:'其他'}).map(([v,t])=><option key={v} value={v}>{t}</option>)}</select></td><td><select aria-label={r.keyword+' 自家覆盖'} value={r.own_coverage} onChange={e=>update(k,{own_coverage:e.target.value})}><option value="unknown">未知</option><option value="covered">已覆盖</option><option value="missing">未覆盖</option><option value="paused">已暂停</option></select></td><td><textarea aria-label={r.keyword+' 判断依据'} value={r.basis} maxLength={1000} rows={2} onChange={e=>update(k,{basis:e.target.value})} placeholder="对应哪个产品事实？"/></td></tr>;})}</tbody></table></div>
        <div className="mi-competitor-toolbar"><button className="button-secondary" disabled={termPage===0} onClick={()=>setTermPage(p=>p-1)}>上一页</button><span>{termPage+1} / {Math.max(1,termPages)} 页 · 共 {filtered.length} 词</span><button className="button-secondary" disabled={termPage+1>=termPages} onClick={()=>setTermPage(p=>p+1)}>下一页</button></div>
        <div className="mi-cost"><label><input type="checkbox" checked={share} onChange={e=>setShare(e.target.checked)}/>确认将本次所选产品的已确认分析事实、关键词判断与研究结果共享给团队。</label></div>
        <button className="button-secondary" disabled={busy||active||!share||!Object.keys(reviews).length} onClick={()=>void act(saveOpportunities)}>保存关键词机会分析</button>
      </div>}
      {opportunity&&<div className="mi-opportunity-results"><h4>已保存的机会判断</h4><label>机会分析版本<select value={opportunity.id} onChange={e=>setOpportunityId(e.target.value)}>{queries.filter(q=>q.section==='opportunities'&&q.arguments.source_id===run?.id).map(q=><option key={q.id} value={q.id}>{String(object(q.result.product).title||'产品事实')} · {formatTaskTime(q.created_at)}</option>)}</select></label><p className="mi-muted">{String(object(opportunity.result.product).title||'')} · {formatTaskTime(opportunity.created_at)} · {String(opportunity.result.limitations||'')}</p><div className="mi-table-wrap"><table><thead><tr><th>词</th><th>建议动作</th><th>依据</th></tr></thead><tbody>{array(opportunity.result.items).map((t,i)=><tr key={i}><td>{String(t.keyword)}</td><td>{String(t.action)}</td><td>{String(t.basis||'待补充')}</td></tr>)}</tbody></table></div><details className="mi-source"><summary>所选词中的需求短语 · 不代表市场搜索量</summary>{array(opportunity.result.phrase_counts).map((p,i)=><p key={i}>{String(p.phrase)} · 出现在 {String(p.selected_keyword_count)} 个已选词中</p>)}</details></div>}
      <div className="mi-competitor-toolbar"><button className="button-secondary" disabled={busy||active} onClick={()=>void act(generateReport)}>整理竞品研究报告</button><span className="mi-muted">基于已保存证据整理，不消耗 MCP 额度。</span></div>
      {report&&<div className="mi-report"><div className="mi-section-heading"><h4>{report.title}</h4><div className="mi-competitor-toolbar"><button className="button-secondary" onClick={()=>download('竞品研究-'+report.asin+'.md',reportMarkdown(report),'text/markdown')}>导出竞品报告</button><button className="button-secondary" onClick={()=>download('竞品研究证据-'+report.asin+'.json',JSON.stringify(report,null,2),'application/json')}>导出完整证据</button></div></div><p className="mi-muted">{report.limitations}</p><div className="mi-report-grid">{report.findings.map((f,i)=><article key={i}><span className="mi-tag">{f.confidence}</span><h4>{f.title}</h4><p>{f.observation}</p><p>依据：{f.basis}</p><p>{f.meaning}</p><p>下一步：{f.validation}</p><small>来源：{f.evidence_refs.join('；')}</small></article>)}</div>{report.market_report&&<details className="mi-source"><summary>已合入同项目类目研究 · 独立统计口径</summary><p>{report.market_report.limitations}</p>{report.market_report.sections.map((s,i)=><div key={i}><h4>{s.title}</h4>{(s.available?s.observations:['资料不足，待补充']).map((t,j)=><p key={j}>{t}</p>)}</div>)}</details>}</div>}
      <details className="mi-source"><summary>本版原始响应与逐次费用记录</summary><pre>{JSON.stringify(result,null,2)}</pre></details>
    </>}
    {!runs.length&&<p className="mi-module-empty">输入一个目标子 ASIN，先建立竞品证据，再筛选适合自家产品的机会。</p>}
  </section>;
}
