import { useEffect, useRef, useState, type FormEvent } from 'react';
import { marketRequest, type Data } from './marketInsightApi';
import { createRequestId } from './requestId';
import { formatTaskTime } from './imageTaskApi';
import './market-research.css';

interface Config { title:string;marketplace:string;topic:string;category:string;start_month:string;end_month:string;keywords:string[];seed_asins:string[];questions:string;sample_limit:number;review_limit:number }
interface Candidate {asin:string;parent_asin:string;title?:string;brand?:string;price?:number;sales?:number;selected:boolean;relevance:string}
interface Source {id:string;provider:string;tool:string;status:string;billing?:Data;arguments:Data;created_at:string}
interface Version {version:number;created_at:string;summary:string;verdict:string;data_status?:string;data_status_label?:string}
interface ReportDiagnostic {created_at:string;status:string;error?:string;issues?:{path:string;reference:unknown;message:string}[]}
interface Run {id:string;title:string;owner_id:string;config:Config;status:string;phase:string;error:string;can_edit:boolean;created_at:string;updated_at:string;usage:Record<string,number>;versions:Version[];candidates?:Candidate[];selected_asins?:string[];calls?:Source[];collection_notes?:string;collection_round?:number;refresh_history?:{created_at:string;phase:string;collection_round:number;evidence_count:number}[];sample_history?:{created_at:string;selected_asins:string[]}[];report_diagnostics?:ReportDiagnostic[]}
const phases=['discovery','sample','enrichment','report','complete'];
const names:Record<string,string>={discovery:'发现样本',sample:'确认样本',enrichment:'联合调研',report:'编写报告',complete:'报告完成'};
const statuses:Record<string,string>={queued:'等待执行',running:'正在处理',partial:'等待下一步',succeeded:'已完成',failed:'未完成',unknown:'结果或费用待确认'};
const runStatus=(run:Run)=>run.status==='succeeded'&&run.versions.at(-1)?.data_status==='partial'?'阶段性报告已生成':statuses[run.status]||run.status;
const active=(r?:Run|null)=>!!r&&['queued','running'].includes(r.status);
const message=(e:unknown)=>e instanceof Error?e.message:'操作未完成，请稍后重试。';
const url=(id:string)=>'#/market-research?run='+encodeURIComponent(id);
const artifact=(id:string,file:string,version=0,download=false)=>`/api/market-insights/research/${id}/artifacts/${file}?version=${version}${download?'&download=true':''}`;
function defaults():Config {const end=new Date();end.setDate(1);end.setMonth(end.getMonth()-1);const start=new Date(end);start.setMonth(start.getMonth()-11);const month=(d:Date)=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}`;return {title:'',marketplace:'US',topic:'',category:'',start_month:month(start),end_month:month(end),keywords:[],seed_asins:[],questions:'',sample_limit:40,review_limit:100};}

export default function MarketResearch({route}:{route:string}) {
  const id=new URLSearchParams(route.split('?')[1]).get('run')||'';
  const [scope,setScope]=useState('mine'),[records,setRecords]=useState<Run[]>([]),[run,setRun]=useState<Run|null>(null);
  const [config,setConfig]=useState<Config>(defaults),[keywords,setKeywords]=useState(''),[asins,setAsins]=useState('');
  const [accept,setAccept]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [selected,setSelected]=useState<string[]>([]),[version,setVersion]=useState(0),[refresh,setRefresh]=useState(0);
  const [charge,setCharge]=useState('0'),[resolution,setResolution]=useState('');
  const [viewPhase,setViewPhase]=useState('');
  const [services,setServices]=useState<{sellersprite:boolean;xiyou:boolean}|null>(null),[skill,setSkill]=useState<{sha256:string;provenance:{commit:string};files:string[]}|null>(null);
  const request=useRef<{key:string;id:string}|null>(null);
  useEffect(()=>{let live=true;Promise.all([marketRequest<{sellersprite:boolean;xiyou:boolean}>('/services'),marketRequest<{sha256:string;provenance:{commit:string};files:string[]}>('/research/skills')]).then(([s,k])=>{if(live){setServices(s);setSkill(k);}}).catch(e=>{if(live)setError(message(e));});return()=>{live=false;};},[]);
  useEffect(()=>{let live=true;marketRequest<Run[]>('/research?scope='+scope).then(rows=>{if(live)setRecords(rows);}).catch(e=>{if(live)setError(message(e));});return()=>{live=false;};},[scope,refresh]);
  useEffect(()=>{
    let live=true,timer:ReturnType<typeof setTimeout>;setRun(null);setError('');setNotice('');setVersion(0);
    if(!id)return;
    const poll=async()=>{try{const data=await marketRequest<Run>('/research/'+id);if(!live)return;setRun(data);setRecords(rows=>[data,...rows.filter(r=>r.id!==data.id)]);if(active(data))timer=setTimeout(poll,2500);}catch(e){if(live)setError(message(e));}};
    void poll();return()=>{live=false;clearTimeout(timer);};
  },[id,refresh]);
  useEffect(()=>{if(run){setSelected(run.selected_asins?.length?run.selected_asins:(run.candidates||[]).filter(c=>c.selected).map(c=>c.asin));setViewPhase(run.phase);}},[run?.id,run?.phase]);
  const update=<K extends keyof Config>(key:K,value:Config[K])=>setConfig(previous=>({...previous,[key]:value}));
  async function start(event:FormEvent){event.preventDefault();setBusy(true);setError('');try{
    const body={...config,keywords:keywords.split(/[,，\n]/).map(s=>s.trim()).filter(Boolean),seed_asins:asins.split(/[\s,，]+/).filter(Boolean).map(s=>s.toUpperCase()),accept_cost:accept};
    const key=JSON.stringify(body);if(request.current?.key!==key)request.current={key,id:createRequestId()};
    const created=await marketRequest<Run>('/research','POST',{...body,request_id:request.current.id});
    setRefresh(n=>n+1);window.location.hash=url(created.id);
  }catch(e){setError(message(e));}finally{setBusy(false);}}
  async function proceed(action:string,phase?:string,forceRewrite=false){if(!run)return;setBusy(true);setError('');try{
    await marketRequest('/research/'+run.id+'/continue','POST',{action,phase,selected_asins:selected,accept_cost:accept,...(action==='report'?{force_rewrite:forceRewrite}:{})});
    setNotice(action==='report'?(forceRewrite?'已提交整篇重写，成功后另存新版报告，不会重新查询 MCP。':'已提交报告处理，资料与规范未变化时优先校验、修复已有草稿，不会重新查询 MCP。'):action==='refresh'?'新一轮数据更新已提交，历史数据和报告版本会保留。':'任务已提交，可以离开页面，稍后从调研记录继续。');setRefresh(n=>n+1);
  }catch(e){setError(message(e));}finally{setBusy(false);}}
  async function resolveCharge(){if(!run)return;setBusy(true);setError('');try{
    const pending=run.calls?.find(c=>['pending','unknown'].includes(c.status));
    if(pending)await marketRequest('/research/'+run.id+'/resolve-charge','POST',{call_id:pending.id,charged:Number(charge),note:resolution});
    else await marketRequest('/queries/'+run.id+'/resolve','POST');
    setRefresh(n=>n+1);
  }catch(e){setError(message(e));}finally{setBusy(false);}}
  const ready=!!services?.sellersprite&&!!services?.xiyou;
  const viewVersion=version||run?.versions.at(-1)?.version||0;
  const viewing=viewPhase||run?.phase||'discovery';
  const hasEvidence=!!run?.calls?.some(c=>c.status==='succeeded');
  const canView=(phase:string)=>phase==='discovery'||phase==='sample'&&!!run?.candidates?.length||phase==='enrichment'&&!!run?.selected_asins?.length||phase==='report'&&hasEvidence||phase==='complete'&&!!run?.versions.length;
  return <div className="mr-page">
    <header className="mr-header"><div><span className="mr-kicker">RESEARCH INTELLIGENCE</span><h1>市场研究室<span>卖家精灵 × 西柚</span></h1><p>从细分市场到进入策略，把每个判断落到可追溯的数据上。</p></div><a className="mr-new" href="#/market-research">＋ 新建市场调研</a></header>
    {error&&<div className="mr-feedback mr-error" role="alert">{error}<button type="button" onClick={()=>setRefresh(n=>n+1)}>刷新记录</button></div>}
    {notice&&<p className="mr-feedback" role="status">{notice}</p>}
    <div className="mr-layout"><aside className="mr-records"><div className="mr-scope" role="group" aria-label="调研记录范围"><button type="button" aria-pressed={scope==='mine'} onClick={()=>setScope('mine')}>我的调研</button><button type="button" aria-pressed={scope==='team'} onClick={()=>setScope('team')}>团队调研</button></div>
      <p className="mr-record-count">{records.length} 份研究档案</p>{records.map(item=><a key={item.id} className={`mr-record ${id===item.id?'is-current':''}`} href={url(item.id)}><span>{item.config.marketplace} · {runStatus(item)}</span><strong>{item.title}</strong><small>{item.config.start_month} — {item.config.end_month}</small><small>{names[item.phase]} · {formatTaskTime(item.updated_at)}</small></a>)}
      {!records.length&&<p className="mr-empty">还没有调研记录。设定一个细分市场，开始第一份研究。</p>}
      <details className="mr-skill"><summary>已加载研究技能</summary><p>SellerSprite Amazon Research<br/>Xiyou Insight<br/>八章市场报告规范</p><small>上游版本 {skill?.provenance.commit.slice(0,8)||'读取中'}</small><small>保留 {skill?.files.length||6} 份规范，按发现、调研、写作和修正阶段加载相关章节。</small></details>
    </aside><section className="mr-main">
    {!id?<form onSubmit={start} className="mr-form"><div className="mr-section-heading"><span>01 / RESEARCH SCOPE</span><h2>先定义市场，再寻找机会</h2><p>选择明确的站点与完整月份，按研究需要采集，完成后汇总实际消耗。</p></div>
      <div className="mr-grid"><label className="mr-wide">调研名称<input required maxLength={120} value={config.title} onChange={e=>update('title',e.target.value)} placeholder="例如：美国 Bike Tent 近一年市场研究"/></label>
      <label>站点<select value={config.marketplace} onChange={e=>update('marketplace',e.target.value)}>{['US','UK','DE','FR','IT','ES','JP','CA','AU','MX','BR','IN','AE'].map(x=><option key={x}>{x}</option>)}</select></label>
      <label>产品关键词<input required maxLength={200} value={config.topic} onChange={e=>update('topic',e.target.value)} placeholder="bike tent"/></label>
      <label>开始月份<input type="month" required value={config.start_month} onChange={e=>update('start_month',e.target.value)}/></label><label>结束月份<input type="month" required value={config.end_month} onChange={e=>update('end_month',e.target.value)}/></label>
      <label className="mr-wide">类目范围（选填）<input value={config.category} maxLength={200} onChange={e=>update('category',e.target.value)} placeholder="例如 Storage Sheds 下的软质自行车储物帐篷，排除硬质棚"/></label>
      <label>补充关键词（逗号分隔）<textarea value={keywords} onChange={e=>setKeywords(e.target.value)} placeholder="bike storage tent, outdoor bike shelter"/></label>
      <label>参考 ASIN（选填）<textarea value={asins} onChange={e=>setAsins(e.target.value)} placeholder="每行或逗号分隔，最多 10 个"/></label>
      <label className="mr-wide">重点问题<textarea maxLength={3000} value={config.questions} onChange={e=>update('questions',e.target.value)} placeholder="希望验证什么？目标价位、人群、产品痛点或差异化方向……"/></label></div>
      <div className="mr-method"><h3>研究将怎样进行</h3><ol><li><b>发现与筛选</b><span>工具实时核对 → 关键词与类目发现 → 相关性筛选</span></li><li><b>确认样本</b><span>你选择纳入的商品，再按父体关系核对、去重</span></li><li><b>联合调研</b><span>销量、搜索、评论、价格、流量与广告交叉分析</span></li><li><b>图表报告</b><span>网页阅读 + HTML、Markdown、原始 JSON 下载</span></li></ol></div>
      <label>最多纳入的商品样本<input type="number" min={3} max={100} value={config.sample_limit} onChange={e=>update('sample_limit',+e.target.value)}/></label>
      <div className="mr-services"><span data-ready={!!services?.sellersprite}>● 卖家精灵 {services?.sellersprite?'已配置':'未配置'}</span><span data-ready={!!services?.xiyou}>● 西柚 {services?.xiyou?'已配置':'未配置'}</span><small>使用团队 MCP 与当前账号文字模型；开始后先核对实时工具权限。</small></div>
      <label className="mr-check"><input type="checkbox" checked={accept} onChange={e=>setAccept(e.target.checked)}/>我已确认研究范围，允许按阶段采集数据，实际消耗将在记录和报告中汇总。</label>
      <button className="mr-primary" disabled={busy||!accept||!ready} type="submit">{busy?'正在创建…':'开始发现样本 →'}</button>
    </form>:!run?<p className="mr-loading">正在读取研究档案…</p>:<>
      <div className="mr-run-title"><div><span className="mr-kicker">{run.config.marketplace} / {run.config.start_month} — {run.config.end_month}</span><h2>{run.title}</h2><p>{run.config.topic}{run.config.category?' · '+run.config.category:''}</p></div><span className={`mr-status ${active(run)?'is-working':''}`}>{runStatus(run)}</span></div>
      {run.versions.find(v=>v.version===viewVersion)?.data_status==='partial'&&<p className="mr-report-status" role="status">部分数据待补齐 · 具体覆盖范围见报告中的“统计口径与数据覆盖”。</p>}
      <ol className="mr-steps" aria-label="研究步骤">{phases.map((phase,index)=><li key={phase} data-current={phase===viewing} data-done={phases.indexOf(run.phase)>index}><button type="button" aria-label={'查看'+names[phase]} aria-current={phase===viewing?'step':undefined} disabled={!canView(phase)} onClick={()=>setViewPhase(phase)}><span>{index+1}</span>{names[phase]}{phase===run.phase&&<small>当前进度</small>}</button></li>)}</ol>
      <div className="mr-step-context"><span>正在查看：{names[viewing]}</span>{viewing!==run.phase&&<button type="button" onClick={()=>setViewPhase(run.phase)}>返回当前进度</button>}</div>
      <div className="mr-usage"><span>卖家精灵 <b>{run.usage.sellersprite||0}</b> 次</span><span>西柚 <b>{run.usage.xiyou||0}</b> Credits</span><small>已知实际扣费 · {run.calls?.length||0} 个请求已记录</small></div>
      {run.error&&<p className="mr-feedback mr-error" role="alert">{run.error}</p>}
      {run.status==='unknown'&&run.can_edit&&<section className="mr-resolution"><h3>核对待确认请求</h3><p>请先在服务商后台核对账单。确认费用后保留该请求记录，缺失的结果不参与报告，也不会自动重发。</p>{run.calls?.some(c=>['pending','unknown'].includes(c.status))?<><p>待核对：{run.calls.find(c=>['pending','unknown'].includes(c.status))?.id}</p><label>该请求实际扣费<input type="number" min={0} max={10000} step="any" value={charge} onChange={e=>setCharge(e.target.value)}/></label><label>核对说明<input maxLength={1000} value={resolution} onChange={e=>setResolution(e.target.value)} placeholder="例如：已核对服务商调用记录，本次扣费为……"/></label><button type="button" disabled={busy||resolution.trim().length<3||charge===''} onClick={resolveCharge}>保存已核对的费用</button></>:<button type="button" disabled={busy} onClick={resolveCharge}>确认没有待核对的来源请求，恢复后续处理</button>}</section>}
      {active(run)&&<div className="mr-progress" role="status"><i/><div><strong>{names[run.phase]}进行中</strong><p>正在逐步选择工具并保存证据，可切换页面。返回这份档案即可继续查看。</p></div></div>}
      {viewing==='discovery'&&<section className="mr-stage-card"><span className="mr-kicker">RESEARCH SCOPE</span><h3>发现范围与已有样本</h3><p>{run.config.topic} · {run.config.category||'按产品相关性筛选'}</p><p>{run.candidates?.length||0} 个已发现商品 · {run.config.start_month} — {run.config.end_month}</p><small>继续发现会复用已保存证据；更新样本数据会开启新一轮查询，保留原始记录。</small></section>}
      {viewing==='enrichment'&&<section className="mr-stage-card"><span className="mr-kicker">JOINT RESEARCH</span><h3>联合调研数据</h3><p>已确认 {run.selected_asins?.length||0} 个商品 · 已保存 {run.calls?.filter(c=>c.status==='succeeded').length||0} 次成功查询</p><p>继续调研会保留成功数据，补采未完成项，并对可重试的失败或空结果每项补试一次；限流时等待冷却。更新数据另开一轮，历史记录保留。</p></section>}
      {viewing==='report'&&!run.versions.length&&<section className="mr-stage-card"><h3>根据已有数据生成报告</h3><p>复用已采集数据，生成图表和分析。需要补齐数据时，返回联合调研继续采集。</p></section>}
      {!!run.candidates?.length&&viewing==='sample'&&<section className="mr-samples"><div className="mr-section-heading"><span>OBSERVED SAMPLE</span><h3>确认需要研究的商品</h3><p>可以回到此处重新选择样本。旧数据和旧报告保留，新报告按本次选择分析。</p></div>
        {run.can_edit&&!active(run)&&run.status!=='unknown'&&<div className="mr-sample-tools"><button type="button" onClick={()=>setSelected(run.candidates!.map(c=>c.asin))}>全选</button><button type="button" onClick={()=>setSelected([])}>清空</button><span>已选 {selected.length} / {run.candidates.length}</span></div>}
        <div className="mr-table-scroll"><table><thead><tr><th>纳入</th><th>商品 / ASIN</th><th>父体 / 品牌</th><th>筛选依据</th></tr></thead><tbody>{run.candidates.map(c=><tr key={c.asin}><td><input type="checkbox" aria-label={'纳入 '+c.asin} checked={selected.includes(c.asin)} disabled={!run.can_edit||active(run)||run.status==='unknown'} onChange={e=>setSelected(old=>e.target.checked?[...old,c.asin]:old.filter(a=>a!==c.asin))}/></td><td><strong>{c.title||c.asin}</strong><small>{c.asin}</small></td><td>{c.parent_asin||'父体尚未核实'}<small>{c.brand||'品牌未提供'}</small></td><td>{c.relevance}</td></tr>)}</tbody></table></div>
      </section>}
      {run.can_edit&&!active(run)&&run.status!=='unknown'&&<section className="mr-actions">
        {['discovery','sample','enrichment'].includes(viewing)&&<label className="mr-check"><input type="checkbox" checked={accept} onChange={e=>setAccept(e.target.checked)}/>允许采集并记录实际消耗，包含失败或空结果的有限补采。</label>}
        <div className="mr-buttons">
          {viewing==='sample'&&<button className="mr-primary" type="button" disabled={busy||!accept||!selected.length} onClick={()=>proceed('confirm_sample')}>确认 {selected.length} 个样本，开始联合调研</button>}
          {['discovery','enrichment'].includes(viewing)&&<><button className="mr-primary" type="button" disabled={busy||!accept} onClick={()=>proceed('continue',viewing)}>继续{names[viewing]}</button><button type="button" disabled={busy||!accept} onClick={()=>proceed('refresh',viewing)}>更新{viewing==='discovery'?'样本':'调研'}数据（另存一轮）</button></>}
          {hasEvidence&&<button className={viewing==='report'?'mr-primary':''} disabled={busy} type="button" onClick={()=>proceed('report',undefined,run.status==='succeeded')}>{run.status==='succeeded'&&run.versions.length?'根据现有数据另存一版报告':run.report_diagnostics?.length?'继续编写报告（优先复用草稿）':'用已有数据生成报告'}</button>}
          {hasEvidence&&run.status!=='succeeded'&&!!run.report_diagnostics?.length&&<button disabled={busy} type="button" title="不沿用已有草稿，重新调用文字模型生成正文" onClick={()=>proceed('report',undefined,true)}>重新完整编写</button>}
        </div>
      </section>}
      {!!run.versions.length&&['report','complete'].includes(viewing)&&<section className="mr-report"><div className="mr-report-toolbar"><h3>可视化研究报告</h3><label>报告版本<select value={viewVersion} onChange={e=>setVersion(+e.target.value)}>{run.versions.map(v=><option key={v.version} value={v.version}>V{v.version} · {formatTaskTime(v.created_at)}</option>)}</select></label><div>{[['market_report.html','HTML'],['market_report.md','Markdown'],['research_data.json','原始数据']].map(([file,label])=><a key={file} href={artifact(run.id,file,viewVersion,true)} download>{label} ↓</a>)}</div></div>
        <iframe key={run.id+':'+viewVersion} title="市场研究可视化报告" src={artifact(run.id,'market_report.html',viewVersion)} sandbox="allow-scripts allow-downloads" referrerPolicy="no-referrer"/>
      </section>}
      <details className="mr-technical"><summary>调研记录与数据来源<span>采集过程、校验及费用明细</span></summary>
      {run.collection_notes&&<details className="mr-notes"><summary>采集说明</summary><p>{run.collection_notes}</p></details>}
      {!!run.report_diagnostics?.length&&<details className="mr-notes mr-diagnostics"><summary>报告校验记录（{run.report_diagnostics.length}）</summary>{run.report_diagnostics.map((d,i)=><div key={i}><p>{formatTaskTime(d.created_at)} · {d.status==='succeeded'?'校验通过':d.status==='validating'?'校验中':'本次草稿未通过'}</p>{d.error&&<p>{d.error}</p>}{d.issues?.map((issue,j)=><p key={j}><code>{issue.path}</code>：{issue.message}<br/>引用：{JSON.stringify(issue.reference)}</p>)}</div>)}</details>}
      {(!!run.refresh_history?.length||!!run.sample_history?.length)&&<details className="mr-notes"><summary>数据更新与样本选择历史</summary>{run.refresh_history?.map((h,i)=><p key={'r'+i}>第 {h.collection_round} 轮更新 · {names[h.phase]} · {formatTaskTime(h.created_at)} · 更新前保存 {h.evidence_count} 次查询</p>)}{run.sample_history?.map((h,i)=><p key={'s'+i}>样本快照 · {formatTaskTime(h.created_at)} · {h.selected_asins.length} 个已选商品</p>)}</details>}
      <details className="mr-source-log"><summary>来源、工具参数与费用记录（{run.calls?.length||0}）</summary>{run.calls?.map(c=><details key={c.id}><summary>{c.id} · {c.provider==='sellersprite'?'卖家精灵':'西柚'} · {c.tool} · {statuses[c.status]||c.status}</summary><pre>{JSON.stringify({arguments:c.arguments,billing:c.billing,collected_at:c.created_at},null,2)}</pre></details>)}<a href={artifact(run.id,'research_data.json',0,true)} download>下载当前采集数据 ↓</a></details>
      </details>
    </>}
    </section></div>
  </div>;
}

