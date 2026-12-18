import {useEffect,useRef,useState} from 'react';
import {keywordRequest,rankStatus,type KeywordSnapshot,type RankStatus,type KeywordRow} from './keywordRankingApi';
import {createRequestId} from './requestId';
import {startTaskPolling} from './taskPolling';
import {dateDays,valueSegments} from './asinTrendChart';
import {rankTime} from './keywordRankDisplay';
import './keyword-traffic.css';

type Kind='traffic_summary'|'traffic'|'keyword_counts';
type Values=Record<string,number|string|null>;
interface TrafficDay {date:string;summaryTraffic:{organic:number;advertising:number};positionTraffic:Record<string,number>}
interface CountDay {cycleDate:{startDate:string;endDate:string};rankTier:{tier:string;count:number}[];organicTrafficAcquisitionRateTier:{tier:string;count:number}[]}
interface Entity extends Values {asin:string;country:string}
interface Job {id:string;kind:Kind;start_date:string;end_date:string;created_at:string;status:RankStatus;error:string;cost_credits:number|null;cache_hit?:boolean;result:{entities?:((Entity&{trends?:never})|{asin:string;country:string;trends:CountDay[]})[];trends?:TrafficDay[];dateRangeNotice?:string}|null}
const kinds:Kind[]=['traffic_summary','traffic','keyword_counts'];
const labels:Record<Kind,string>={traffic_summary:'近7天流量概览',traffic:'流量与展示位趋势',keyword_counts:'关键词数量结构'};
const palette=['#36735b','#d59b56','#6e8fae','#b88291','#8b93b0','#a4b680','#777d78'];
const pending=(j:Job)=>j.status==='queued'||j.status==='running';
const day=(d:Date)=>d.toISOString().slice(0,10);
const finite=(v:unknown):number|null=>typeof v==='number'&&Number.isFinite(v)?v:null;
const fmt=(v:unknown)=>finite(v)?.toLocaleString(undefined,{maximumFractionDigits:2})??'—';
const pct=(v:unknown)=>finite(v)===null?'—':(Number(v)*100).toFixed(1)+'%';
const positionNames:Record<string,string>={or:'OR 自然排名',sp:'SP 商品广告',sb:'SB 品牌广告',sbv:'SBV 视频广告',ac:'AC 推荐位',oor:'其他自然位',sor:'其他广告位'};

export function KeywordTrafficDetails({rows}:{rows:KeywordRow[]}){
 return <details className="kr-trend-details"><summary>逐词流量详情 · 当前筛选 {rows.length} 词</summary><p className="mi-muted">来自已加载的关键词页面，无额外付费。获流率允许超过100%；占比与获流率的分母不同。缺失值保留“—”。</p><div className="mi-table-wrap"><table><thead><tr><th>关键词 / 中文</th><th>总流量得分</th><th>自然 / 广告得分</th><th>总获流率</th><th>自然 / 广告获流率</th><th>流量环比 / 来源异动</th></tr></thead><tbody>{rows.map(r=><tr key={r.keyword}><td><strong>{r.keyword}</strong><small>{r.keyword_zh||'中文未提供'}</small></td><td>{fmt(r.traffic_score)}</td><td>{fmt(r.organic_score)} / {fmt(r.advertising_score)}</td><td>{pct(r.acquisition_rate)}</td><td>{pct(r.organic_acquisition_rate)} / {pct(r.advertising_acquisition_rate)}</td><td>{pct(r.traffic_growth)}<small>{r.source_state==='entry'?'来源标记：新增':r.source_state==='dropOff'?'来源标记：流失':r.source_state==='unchanged'?'来源标记：无变化':'未提供异动标记'}</small></td></tr>)}</tbody></table></div></details>;
}

function Structure({title,unit,items,note}:{title:string;unit:string;items:{label:string;value:number|null}[];note:string}){
 const total=items.reduce((s,v)=>s+(v.value??0),0),known=items.some(v=>v.value!==null);let offset=0;
 return <article className="kt-structure"><header><h3>{title}</h3><span>{unit}</span></header><div className="kt-structure-body"><svg viewBox="0 0 120 120" role="img" aria-label={title+'，'+(known?items.map(i=>i.label+' '+fmt(i.value)).join('，'):'尚未采集')}><circle cx="60" cy="60" r="43" fill="none" stroke="#e9ede6" strokeWidth="17"/>{total>0&&items.map((v,i)=>{const part=(v.value??0)/total*100,start=offset;offset+=part;return <circle key={i} cx="60" cy="60" r="43" pathLength="100" fill="none" stroke={palette[i%palette.length]} strokeWidth="17" strokeDasharray={`${part} ${100-part}`} strokeDashoffset={-start} transform="rotate(-90 60 60)"/>;})}<text x="60" y="59" textAnchor="middle">{known?fmt(total):'—'}</text><text x="60" y="76" textAnchor="middle" className="kt-ring-unit">{unit}</text></svg><ul>{items.map((v,i)=><li key={v.label}><i style={{background:palette[i%palette.length]}}/><span>{v.label}</span><strong>{fmt(v.value)}</strong><small>{v.value!==null&&total>0?pct(v.value/total):'—'}</small></li>)}</ul></div><p>{note}</p></article>;
}

export default function KeywordTrafficPanel({snapshot,configured}:{snapshot:KeywordSnapshot;configured:boolean}){
 const initialEnd=snapshot.data_range==='MONTH'&&/^\d{4}-\d{2}$/.test(snapshot.month)?new Date(Date.UTC(Number(snapshot.month.slice(0,4)),Number(snapshot.month.slice(5)),0)):new Date();
 const [end,setEnd]=useState(day(initialEnd)),[start,setStart]=useState(snapshot.data_range==='MONTH'?snapshot.month+'-01':day(new Date(initialEnd.getTime()-6*86400000)));
 const [jobs,setJobs]=useState<Job[]>([]),[accepted,setAccepted]=useState(false),[refresh,setRefresh]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[countDate,setCountDate]=useState(''),[hover,setHover]=useState(''),[checked,setChecked]=useState<string[]>([]);
 const mounted=useRef(true),lock=useRef(false),ids=useRef(new Map<string,string>());
 const path='/snapshots/'+snapshot.id+'/trends';
 useEffect(()=>{mounted.current=true;const c=new AbortController();keywordRequest<{items:Job[]}>(path,'GET',undefined,c.signal).then(v=>{if(!c.signal.aborted)setJobs(v.items.filter(j=>kinds.includes(j.kind)));}).catch(e=>{if(!c.signal.aborted)setError(e.message);});return()=>{mounted.current=false;c.abort();};},[path]);
 const hasPending=jobs.some(pending);
 useEffect(()=>{if(!hasPending)return;const p=startTaskPolling<{items:Job[]}>({load:signal=>keywordRequest(path,'GET',undefined,signal),pending:v=>v.items.filter(j=>kinds.includes(j.kind)).some(pending),onData:v=>setJobs(v.items.filter(j=>kinds.includes(j.kind))),onError:e=>setError(String(e)+'；请刷新记录，不会重复下单。'),interval:2500,timeout:15000});return()=>p.stop();},[path,hasPending]);
 const latest=(kind:Kind)=>jobs.find(j=>j.kind===kind&&(kind==='traffic_summary'||j.start_date===start&&j.end_date===end));
 const result=(kind:Kind)=>latest(kind)?.status==='succeeded'?latest(kind)?.result:null;
 const summary=result('traffic_summary')?.entities?.[0] as Entity|undefined;
 const traffic=result('traffic')?.trends||[],days=dateDays(start,end);
 const countEntity=result('keyword_counts')?.entities?.[0];
 const counts=(countEntity&&'trends' in countEntity?countEntity.trends:[])||[];
 const countDates=counts.map(v=>v.cycleDate.startDate).sort();
 const selectedCount=countDates.includes(countDate)?countDate:countDates.at(-1);
 const distribution=counts.find(v=>v.cycleDate.startDate===selectedCount);
 const selectedDay=traffic.find(v=>v.date===hover);
 const series=['organic','advertising'] as const;
 const chartParts=series.map(k=>valueSegments(days,d=>traffic.find(v=>v.date===d)?.summaryTraffic[k]));
 const max=Math.max(1,...chartParts.flat(2).map(v=>v.value))*1.1;
 const x=(d:string)=>55+(days.length<2?395:days.indexOf(d)/(days.length-1)*790),y=(v:number)=>208-v/max*175;
 const sumPosition=(key:string)=>traffic.length?traffic.reduce((s,v)=>s+v.positionTraffic[key],0):null;
 const groupValue=(items:{tier:string;count:number}[]|undefined,key:string)=>items?.find(v=>v.tier===key)?.count??null;
 async function act(work:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');try{await work();}catch(e){if(mounted.current)setError(e instanceof Error?e.message:'操作失败');}finally{lock.current=false;if(mounted.current)setBusy(false);}}
 async function query(){await act(async()=>{const failures:string[]=[];let submitted=0;for(const kind of kinds){const old=latest(kind);if(old&&(pending(old)||old.status==='unknown'||old.status==='succeeded'&&!refresh))continue;
   const today=day(new Date());const body={kind,start_date:kind==='traffic_summary'?today:start,end_date:kind==='traffic_summary'?today:end,accept_cost:accepted,refresh};const key=JSON.stringify(body);if(!ids.current.has(key))ids.current.set(key,createRequestId());
   try{const v=await keywordRequest<Job>(path,'POST',{...body,request_id:ids.current.get(key)});ids.current.delete(key);if(mounted.current)setJobs(all=>[v,...all.filter(j=>j.id!==v.id)]);if(!v.cache_hit)submitted++;}catch(e){failures.push(labels[kind]+'：'+(e instanceof Error?e.message:'提交失败'));}}
   if(mounted.current){setRefresh(false);setNotice(submitted?`已提交 ${submitted} 项来源查询，分项保存。`:'已读取已有记录，无新增来源调用。');setError(failures.join('；'));}});}
 const canQuery=kinds.some(k=>{const j=latest(k);return !j||j.status==='failed'||refresh&&j.status==='succeeded';});
 return <section className="mi-panel kt-panel" aria-label="流量得分与结构">
  <header className="kr-result-heading"><div><span className="eyebrow">TRAFFIC ANATOMY · XIYOU</span><h2>流量的规模，与构成。</h2><p className="mi-muted">{snapshot.asin} · {snapshot.marketplace} · 单个ASIN的全量来源统计，独立于下方关键词分页和筛选</p></div><span className="mi-tag">流量得分 ≠ 实际点击</span></header>
  {snapshot.data_range==='MONTH'&&<p className="mi-notice">当前关键词记录为 {snapshot.month}。近7天概览是另行采集的近期数据；下方趋势和结构按所选日期展示。</p>}
  <div className="kt-scoreboard"><div className="kt-score"><span>近7天总流量得分</span><strong>{fmt(summary?.totalTraffic)}</strong><small>较前7天 <b className={Number(summary?.totalTrafficGrowthRate)>0?'kt-positive':'kt-negative'}>{pct(summary?.totalTrafficGrowthRate)}</b></small><small>前7天：{fmt(summary?.previous7DaysTotalTraffic)}</small></div><div><span>自然流量得分</span><strong>{fmt(summary?.organicTraffic)} <small>{pct(summary?.organicTrafficRatio)}</small></strong><small>自然关键词 {fmt(summary?.organicSearchTermCount)} 个 · 环比 {pct(summary?.organicTrafficGrowthRate)}</small></div><div><span>广告流量得分</span><strong>{fmt(summary?.advertisingTraffic)} <small>{pct(summary?.advertisingTrafficRatio)}</small></strong><small>广告关键词 {fmt(summary?.advertisingSearchTermCount)} 个 · 环比 {pct(summary?.advertisingTrafficGrowthRate)}</small></div></div>
  <p className="mi-muted">概览采集时间：{latest('traffic_summary')?rankTime(latest('traffic_summary')!.created_at):'尚未采集'}。关键词可能同时拥有自然和广告排名，两类词数不相加。</p>
  <div className="kr-trend-controls"><label>流量统计开始<input aria-label="流量统计开始" type="date" value={start} max={end} onChange={e=>{setStart(e.target.value);setHover('');}}/></label><label>流量统计结束<input aria-label="流量统计结束" type="date" value={end} min={start} max={day(new Date())} onChange={e=>{setEnd(e.target.value);setHover('');}}/></label><label>快捷范围<select aria-label="流量快捷范围" defaultValue="" onChange={e=>{if(e.target.value){setEnd(day(new Date()));setStart(day(new Date(Date.now()-(Number(e.target.value)-1)*86400000)));setHover('');}}}><option value="">自定义</option>{[7,30,90].map(n=><option value={n} key={n}>近{n}天</option>)}</select></label><button type="button" className="button-secondary" disabled={busy} onClick={()=>void act(async()=>setJobs((await keywordRequest<{items:Job[]}>(path)).items.filter(j=>kinds.includes(j.kind))))}>刷新流量记录</button></div>
  {error&&<p role="alert" className="feedback feedback-error">{error}</p>}{notice&&<p role="status" className="mi-notice">{notice}</p>}
  {snapshot.can_edit?<><div className="mi-cost"><label><input type="checkbox" checked={accepted} onChange={e=>setAccepted(e.target.checked)}/>同意查询消耗团队西柚 Credits：最多3项接口，日期越长可能消耗越多；不会自动重试。</label><label><input type="checkbox" checked={refresh} onChange={e=>setRefresh(e.target.checked)}/>重新采集已完成数据（可能再次扣费）</label></div><button className="button-primary" disabled={busy||!accepted||!configured||!days.length||!canQuery} onClick={()=>void query()}>{busy?'正在提交…':'查询流量得分与结构'}</button></>:<p className="mi-muted">团队共享只读，可查看已保存的流量数据。</p>}
  <div className="kr-source-status">{kinds.map(k=><span key={k}>{labels[k]} · {latest(k)?rankStatus[latest(k)!.status]:'未查询'}</span>)}</div>
  {kinds.map(k=>latest(k)?.error?<p className="feedback feedback-warning" key={k}>{labels[k]}：{latest(k)!.error}</p>:null)}
  <div className="kt-structures">
   <Structure title="自然 / 广告" unit="近7天得分" items={[{label:'自然',value:finite(summary?.organicTraffic)},{label:'广告',value:finite(summary?.advertisingTraffic)}]} note="固定为采集时近7天；全ASIN概览。"/>
   <Structure title="展示位流量" unit="所选期间得分" items={Object.entries(positionNames).map(([k,label])=>({label,value:sumPosition(k)}))} note={`${start} 至 ${end}；已返回 ${traffic.length}/${days.length} 天，按已返回日期累加。`}/>
   <Structure title="头部 / 腰部 / 长尾" unit="关键词数" items={[['head','头部词'],['midTail','腰部词'],['longTail','长尾词']].map(([k,label])=>({label,value:groupValue(distribution?.rankTier,k)}))} note={`${selectedCount||'待采集'} 单日快照；沿用来源ABA分类，不等于流量得分。`}/>
   <Structure title="自然获流率分档" unit="关键词数" items={[['tier1','第一档 ≥40%'],['tier2','第二档 10–40%'],['tier3','第三档 3–10%'],['tier4','第四档 <3%'],['tierNone','纯广告']].map(([k,label])=>({label,value:groupValue(distribution?.organicTrafficAcquisitionRateTier,k)}))} note={`${selectedCount||'待采集'} 单日快照；3%、10%、40% 归入更高一档，纯广告单列。`}/>
  </div>
  {!!countDates.length&&<label className="kt-count-date">查看关键词结构日期<select aria-label="查看关键词结构日期" value={selectedCount} onChange={e=>setCountDate(e.target.value)}>{countDates.map(d=><option key={d}>{d}</option>)}</select></label>}
  <div className="kt-trend"><div className="mi-section-heading"><h3>每日流量得分趋势</h3><span>自然 / 广告 · 悬停节点查看</span></div>{traffic.length?<><div className="kt-plot" onMouseLeave={()=>setHover('')} onKeyDown={e=>{if(e.key==='Escape')setHover('');}}><svg viewBox="0 0 900 250" role="group" aria-label="自然与广告流量得分趋势">{[0,.5,1].map(v=><g key={v}><line x1="55" x2="845" y1={y(max*v)} y2={y(max*v)} stroke="#e3e8de" strokeDasharray="4 5"/><text x="45" y={y(max*v)+4} textAnchor="end">{Math.round(max*v)}</text></g>)}{chartParts.map((parts,i)=>parts.map((part,j)=><g key={i+':'+j}><polyline points={part.map(p=>`${x(p.date)},${y(p.value)}`).join(' ')} stroke={palette[i]} strokeWidth="2.5" fill="none"/>{part.map(p=><circle key={p.date} cx={x(p.date)} cy={y(p.value)} r="3" fill={palette[i]}/>)}</g>))}{days.filter((_,i)=>i===0||i===days.length-1||i===Math.floor(days.length/2)).map(d=><text key={d} x={x(d)} y="240" textAnchor="middle">{d.slice(5)}</text>)}{traffic.map(v=><rect key={v.date} x={x(v.date)-395/Math.max(1,days.length)} y="25" width={790/Math.max(1,days.length)} height="190" fill="transparent" role="button" tabIndex={0} aria-label={v.date+' 流量详情'} onMouseEnter={()=>setHover(v.date)} onFocus={()=>setHover(v.date)} onBlur={()=>setHover('')} onClick={()=>setHover(v.date)} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setHover(v.date);}}}/>)}{selectedDay&&<line x1={x(hover)} x2={x(hover)} y1="25" y2="210" stroke="#8a9a83" strokeDasharray="3 4"/>}</svg>{selectedDay&&<div className="kt-tooltip" role="tooltip"><strong>{selectedDay.date}</strong><p>自然 {fmt(selectedDay.summaryTraffic.organic)} · 广告 {fmt(selectedDay.summaryTraffic.advertising)}</p><p>总分 {fmt(selectedDay.summaryTraffic.organic+selectedDay.summaryTraffic.advertising)}</p>{Object.entries(selectedDay.positionTraffic).map(([k,v])=><small key={k}>{positionNames[k]||k}：{fmt(v)}</small>)}</div>}</div><p className="mi-muted"><i className="kt-legend" style={{background:palette[0]}}/>自然 <i className="kt-legend" style={{background:palette[1]}}/>广告 · 缺失日期保留断点。{result('traffic')?.dateRangeNotice}</p></>:<p className="mi-module-empty">查询后展示每日自然、广告与展示位得分，缺失数据不会记为零。</p>}</div>
  <details className="kr-trend-billing"><summary>流量口径、调用与费用记录</summary><p className="mi-muted">得分为西柚来源流量指标，不是亚马逊后台的点击、订单或广告花费。头腰尾和获流率结构为来源词数；各图时间和单位已单独标注。{result('keyword_counts')?.dateRangeNotice}</p>{jobs.map(j=><div className="kr-billing" key={j.id}><div><strong>{labels[j.kind]} · {rankStatus[j.status]}</strong><small>{j.kind==='traffic_summary'?'采集时近7天':j.start_date+' 至 '+j.end_date} · {rankTime(j.created_at)}</small>{j.error&&<p>{j.error}</p>}{j.status==='unknown'&&snapshot.can_edit&&<div className="mi-cost"><label><input type="checkbox" checked={checked.includes(j.id)} onChange={e=>setChecked(v=>e.target.checked?[...v,j.id]:v.filter(id=>id!==j.id))}/>已核对服务商任务和扣费，确认可解除保护</label><button type="button" className="button-secondary" disabled={busy||!checked.includes(j.id)} onClick={()=>void act(async()=>{const v=await keywordRequest<Job>('/trends/'+j.id+'/resolve','POST',{checked_provider:true});if(mounted.current)setJobs(all=>all.map(old=>old.id===v.id?v:old));})}>核对后解除流量保护</button></div>}</div><span>{j.cost_credits!=null?`该次调用 ${j.cost_credits} Credits`:pending(j)?'费用待返回':'费用未返回，请核对服务商'}</span></div>)}</details>
 </section>;
}
