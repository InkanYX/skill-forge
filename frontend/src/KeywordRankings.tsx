import { useEffect, useRef, useState } from 'react';
import ResearchRecordScope from './ResearchRecordScope';
import { createRequestId } from './requestId';
import { startTaskPolling } from './taskPolling';
import { keywordRequest, exportKeywords, filterKeywords, rankChange, rankStatus, type KeywordSnapshot, type KeywordComparison } from './keywordRankingApi';
import AsinTrendPanel from './AsinTrendPanel';
import KeywordTrafficPanel, {KeywordTrafficDetails} from './KeywordTrafficPanel';
import './market-insights.css';
import './keyword-rankings.css';
import { rankTime as time } from './keywordRankDisplay';
import type { SourcePosition } from './keywordRankingApi';

function Positions({values,ads=false}:{values?:SourcePosition[];ads?:boolean}){
 const rows=(values||[]).filter(v=>ads?['sp','sb','sbv','sor'].includes(v.type):['or','ac','oor'].includes(v.type));
 return rows.length?<>{rows.map((v,i)=><div key={v.type+':'+i}><span>{v.type.toUpperCase()} · {v.page&&v.index?`P${v.page}-${v.index}`:v.page?`第${v.page}页 · 页内位置未提供`:'位置未提供'}</span><small>采集时间：{time(v.observed_at)}</small>{v.rank!=null&&<small>来源名次 {v.rank}</small>}</div>)}</>:<>未观测到<small>不等于没有排名</small></>;
}

const markets=['US','UK','DE','FR','IT','ES','JP','CA','AU','MX','BR','IN','AE'];
const number=(value:number|null|undefined)=>value==null?'—':value.toLocaleString('zh-CN',{maximumFractionDigits:2});
const pending=(value?:KeywordSnapshot|null)=>!!value&&['queued','running'].includes(value.status);

export default function KeywordRankings({route}:{route:string}){
 const params=new URLSearchParams(route.split('?')[1]);
 const [asin,setAsin]=useState(params.get('asin')||'');const [market,setMarket]=useState(params.get('marketplace')||'US');
 const [range,setRange]=useState<'LAST_30_DAYS'|'LAST_7_DAYS'|'MONTH'>('LAST_7_DAYS');const [month,setMonth]=useState('');const [traffic,setTraffic]=useState<'ALL'|'ORGANIC'|'ADS'>('ALL');
 const [scope,setScope]=useState<'mine'|'team'>('mine');const [records,setRecords]=useState<KeywordSnapshot[]>([]);const [hasMore,setHasMore]=useState(false);
 const [ownerId,setOwnerId]=useState('');
 const [selected,setSelected]=useState(params.get('snapshot')||'');const [snapshot,setSnapshot]=useState<KeywordSnapshot|null>(null);
 const [trendConfigured,setTrendConfigured]=useState(false);
 const [configured,setConfigured]=useState(false);const [serviceLoaded,setServiceLoaded]=useState(false);
 const [accepted,setAccepted]=useState(false);const [refresh,setRefresh]=useState(false);const [busy,setBusy]=useState(false);const [loading,setLoading]=useState(false);
 const [error,setError]=useState('');const [notice,setNotice]=useState('');const [filter,setFilter]=useState('');const [rank,setRank]=useState<'all'|'top10'|'top50'|'unranked'>('all');
 const [sort,setSort]=useState<'natural_rank'|'ad_rank'|'search_volume'|'traffic_share'|'keyword'>('traffic_share');const [desc,setDesc]=useState(true);
 const [baseline,setBaseline]=useState('');const [comp,setComp]=useState<KeywordComparison|null>(null);const [checked,setChecked]=useState(false);
 const submission=useRef<{key:string;id:string}|null>(null);const lock=useRef(false);const selection=useRef(selected);selection.current=selected;
 const poller=useRef<ReturnType<typeof startTaskPolling<KeywordSnapshot>>|null>(null);
 useEffect(()=>{const p=new URLSearchParams(route.split('?')[1]);setSelected(p.get('snapshot')||'');if(p.has('asin'))setAsin(p.get('asin')!);if(p.has('marketplace'))setMarket(p.get('marketplace')!);},[route]);
 useEffect(()=>{let active=true;keywordRequest<{configured:boolean;xiyou_configured?:boolean}>('/services').then(v=>{if(active){setConfigured(!!v.xiyou_configured);setTrendConfigured(!!v.xiyou_configured);}}).catch(err=>{if(active)setError(err.message);}).finally(()=>{if(active)setServiceLoaded(true);});return()=>{active=false;};},[]);
 useEffect(()=>{let active=true;keywordRequest<{items:KeywordSnapshot[];has_more:boolean}>('/snapshots?scope='+scope+'&owner_id='+encodeURIComponent(ownerId)).then(v=>{if(active){setRecords(v.items);setHasMore(v.has_more);}}).catch(err=>{if(active)setError(err.message);});return()=>{active=false;};},[scope,ownerId]);
 useEffect(()=>{let active=true;setSnapshot(null);setComp(null);setBaseline('');setChecked(false);if(!selected)return;setLoading(true);keywordRequest<KeywordSnapshot>('/snapshots/'+selected).then(v=>{if(active){setSnapshot(v);setAsin(v.asin);setMarket(v.marketplace);setRange(v.data_range==='LAST_30_DAYS'?'LAST_7_DAYS':v.data_range);setMonth(v.month);setTraffic(v.traffic_type);}}).catch(err=>{if(active)setError(err.message);}).finally(()=>{if(active)setLoading(false);});return()=>{active=false;};},[selected]);
 useEffect(()=>{if(!pending(snapshot))return;const task=startTaskPolling<KeywordSnapshot>({load:signal=>keywordRequest('/snapshots/'+snapshot!.id,'GET',undefined,signal),pending,onData:value=>{setSnapshot(value);if(!pending(value))void reloadList().catch(err=>setError(err.message));},onError:err=>setError((err instanceof Error?err.message:'读取进度失败')+'。自动刷新已暂停，请点击“刷新结果”；不会重新下单。'),interval:2500,timeout:15000});poller.current=task;return()=>{task.stop();poller.current=null;};},[snapshot?.id,snapshot?.status]); // eslint-disable-line react-hooks/exhaustive-deps
 useEffect(()=>{setComp(null);},[snapshot?.id,snapshot?.loaded_pages]);
 async function reloadList(append=false){const value=await keywordRequest<{items:KeywordSnapshot[];has_more:boolean}>(`/snapshots?scope=${scope}&owner_id=${encodeURIComponent(ownerId)}&offset=${append?records.length:0}`);setRecords(old=>append?[...old,...value.items]:value.items);setHasMore(value.has_more);}
 async function act(work:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');try{await work();}catch(err){setError(err instanceof Error?err.message:'操作未完成');}finally{lock.current=false;setBusy(false);}}
 async function refreshResult(){await act(async()=>{if(poller.current){await poller.current.refresh();return;}const id=selected;if(!id)return;const value=await keywordRequest<KeywordSnapshot>('/snapshots/'+id);if(selection.current===id)setSnapshot(value);});}
 function open(id:string){setError('');setNotice('');setSelected(id);window.history.replaceState(null,'','#/keywords?snapshot='+id);}
 async function submit(){await act(async()=>{
  const body={provider:'xiyou',asin:asin.trim().toUpperCase(),marketplace:market,data_range:range==='LAST_30_DAYS'?'LAST_7_DAYS':range,month:range==='MONTH'?month:'',traffic_type:traffic,refresh,accept_cost:accepted};
  const key=JSON.stringify(body);if(submission.current?.key!==key)submission.current={key,id:createRequestId()};
  const value=await keywordRequest<KeywordSnapshot>('/queries','POST',{...body,request_id:submission.current!.id});submission.current=null;
  if(selected!==value.id){setSelected(value.id);window.history.replaceState(null,'','#/keywords?snapshot='+value.id);}setSnapshot(value);setRefresh(false);setComp(null);setBaseline('');
  setNotice(value.cache_hit?'已打开已有记录，本次未提交新的付费查询。数据时间见下方。':'查询已提交后台，可离开页面，稍后从查询记录继续查看。');await reloadList();
 });}
 async function more(){if(!snapshot||snapshot.next_cursor===null)return;const id=snapshot.id,cursor=snapshot.next_cursor;await act(async()=>{
  const key=id+':'+cursor;if(submission.current?.key!==key)submission.current={key,id:createRequestId()};
  const value=await keywordRequest<KeywordSnapshot>('/snapshots/'+id+'/pages','POST',{request_id:submission.current!.id,cursor,accept_cost:accepted});submission.current=null;
  if(selection.current===id)setSnapshot(value);setNotice(value.cache_hit?'该页已有查询记录，本次未重复调用。':'正在查询下一页，本次可能消耗额度。');await reloadList();
 });}
 const rows=filterKeywords(snapshot?.items||[],filter,rank,sort,desc);
 const candidates=records.filter(v=>v.id!==snapshot?.id&&v.loaded_pages>0&&(['asin','marketplace','data_range','month','traffic_type','provider'] as const).every(key=>v[key]===snapshot?.[key]));
 const blocked=busy||loading||pending(snapshot)||snapshot?.status==='unknown';
 const stateEmpty=snapshot?.summary.allAnalyzed===false?'来源尚未完成该ASIN的分析，暂未返回有效关键词。':'该ASIN在当前站点和查询范围暂无收录数据；不代表没有流量或没有排名。';
 return <div className="mi-page kr-page">
  <header className="mi-hero kr-hero"><div><span className="eyebrow">KEYWORD OBSERVATORY</span><h1>找到流量的入口，<br/><em>看清商品的位置。</em></h1><p>用 ASIN 反查流量词，从西柚读取自然与广告实际位置。保存每一次查询，观察变化，而非猜测。</p></div><aside className="mi-hero-aside"><span>RANKING SNAPSHOTS</span><strong>01<span> / ASIN</span></strong><small>西柚近7天 · 手动分页</small><div><i className={configured?'is-on':''}/>{!serviceLoaded?'检查连接配置中':configured?'西柚 MCP 已配置':'请管理员配置西柚 MCP'}</div></aside></header>
  {error&&<p className="feedback feedback-error" role="alert">{error}<button type="button" onClick={()=>setError('')} aria-label="关闭错误提示">×</button></p>}
  {notice&&<p className="mi-notice" role="status">{notice}</p>}
  <ResearchRecordScope endpoint="/api/keyword-rankings" scope={scope} ownerId={ownerId} disabled={busy} onChange={(next,id)=>{setScope(next);setOwnerId(id);setRecords([]);setSelected('');setSnapshot(null);setHasMore(false);window.history.replaceState(null,'','#/keywords');}}/>
  <div className="kr-layout"><aside className="mi-panel kr-query"><div className="mi-section-heading"><h2>查询条件</h2><span>XIYOU MCP</span></div>
   <form onSubmit={event=>{event.preventDefault();void submit();}}><fieldset disabled={busy||loading}>
    <label>亚马逊站点<select value={market} onChange={e=>setMarket(e.target.value)}>{markets.map(v=><option key={v}>{v}</option>)}</select></label>
    <label>ASIN<input required pattern="[A-Za-z0-9]{10}" maxLength={10} value={asin} onChange={e=>setAsin(e.target.value.toUpperCase())} placeholder="输入10位ASIN" autoComplete="off"/></label>
    <label>数据周期<select value={range} onChange={e=>{setRange(e.target.value as typeof range);setMonth('');}}><option value="LAST_7_DAYS">西柚近7天观测</option><option value="MONTH">历史归档月</option></select></label>
    {range==='MONTH'&&<label>归档月份<input type="month" required aria-label="归档月份" value={month} onChange={e=>setMonth(e.target.value)}/><small>请选择要查询的具体月份。</small></label>}
    <label>流量范围<select value={traffic} onChange={e=>setTraffic(e.target.value as typeof traffic)}><option value="ALL">全部流量词</option><option value="ORGANIC">自然流量词</option><option value="ADS">广告流量词</option></select></label>
    <div className="mi-cost"><label><input type="checkbox" checked={refresh} onChange={e=>setRefresh(e.target.checked)}/>重新请求西柚，不复用24小时内记录</label><label><input type="checkbox" checked={accepted} onChange={e=>setAccepted(e.target.checked)}/>同意本次查询及手动翻页可能消耗西柚 credits，实际扣费以返回记录为准。</label></div>
    <button className="button-primary" type="submit" disabled={!configured||!accepted||!/^[A-Z0-9]{10}$/.test(asin.trim())||busy}>{busy?'正在提交…':'查询关键词'}<span aria-hidden="true">↗</span></button>
    <p className="mi-muted">每页50条，只查询当前ASIN，不自动展开变体。刷新网页不会重复下单。</p>
   </fieldset></form>
   <div className="kr-records"><div className="mi-section-heading"><h3>查询记录</h3><button type="button" disabled={busy} onClick={()=>void act(()=>reloadList())}>刷新列表</button></div>
    <p className="mi-muted">所有查询记录自动共享给团队，包含历史记录；其他成员可查看、对比和导出。</p>
    {records.map(v=><button type="button" className={'kr-record'+(v.id===selected?' is-selected':'')} key={v.id} onClick={()=>open(v.id)}><span><strong>{v.asin}</strong><b>{v.marketplace}</b></span><small>{time(v.created_at)}</small><small>{rankStatus[v.status]} · {v.loaded_count}词 · {v.author}</small></button>)}
    {!records.length&&<p className="mi-muted">{scope==='mine'?'还没有查询记录。':'团队暂无查询记录。'}</p>}{hasMore&&<button type="button" disabled={busy} onClick={()=>void act(()=>reloadList(true))}>更多历史记录</button>}
   </div>
  </aside><div className="mi-content">
   {loading?<section className="mi-panel" role="status">正在读取查询记录…</section>:!snapshot?<section className="mi-empty"><span>START WITH AN ASIN</span><h2>每个关键词，<br/>都有一个可观察的位置。</h2><p>输入站点和 ASIN 开始查询。结果来自服务商收录快照，不是实时搜索页面；空值不会被当作排名为零。</p><div><span>自然与广告分开</span><span>手动加载控制额度</span><span>历史快照可对比</span></div>{selected&&<button type="button" className="button-secondary" disabled={busy} onClick={()=>void refreshResult()}>重新读取记录</button>}</section>:<>
    <KeywordTrafficPanel key={'traffic:'+snapshot.id} snapshot={snapshot} configured={trendConfigured}/>
    <AsinTrendPanel key={snapshot.id} snapshot={snapshot} configured={trendConfigured}/>
    <section className="mi-panel"><header className="kr-result-heading"><div><span className="mi-tag">{snapshot.provider==='xiyou'?'西柚':'卖家精灵历史记录'} · {snapshot.marketplace} · {snapshot.traffic_type==='ALL'?'全部':snapshot.traffic_type==='ADS'?'广告':'自然'}流量词</span><h2>{snapshot.asin}<small>{rankStatus[snapshot.status]}</small></h2><p className="mi-muted">创建于 {time(snapshot.created_at)} · {snapshot.author} · {snapshot.can_edit?'我的记录 · 自动团队共享':'团队记录 · 只读'}</p></div><div className="kr-actions"><button className="button-secondary" type="button" disabled={busy} onClick={()=>void refreshResult()}>刷新结果</button><button className="button-secondary" type="button" disabled={busy||!snapshot.loaded_pages} onClick={()=>void act(()=>exportKeywords(snapshot.id))}>导出已加载 CSV</button></div></header>
     <div className="mi-metrics"><div><span>已加载关键词</span><strong>{snapshot.loaded_count}</strong></div><div><span>来源收录词数 · 当前变体</span><strong>{number(snapshot.summary.keywordCount)}</strong></div><div><span>已加载数据页</span><strong>{snapshot.loaded_pages}</strong></div><div><span>{snapshot.data_range==='MONTH'?'实际归档月':'收录窗口'}</span><strong className="kr-period">{snapshot.data_range==='MONTH'?snapshot.data_month||'待返回':snapshot.data_range==='LAST_7_DAYS'?'近7天':'近30天'}</strong></div></div>
     <p className="mi-muted">查询时间：{time(snapshot.created_at)}。{snapshot.provider==='xiyou'?'位置按西柚返回的页码和页内位置展示，各位置采集时间见表格；近7天观测不等于实时。':'历史卖家精灵记录未提供实际页内位置，旧名次仅供参考。'} 默认可复用24小时内记录。</p>
     {snapshot.period_start&&<p className="mi-muted">来源统计窗口：{time(snapshot.period_start)} 至 {time(snapshot.period_end)}</p>}
     {pending(snapshot)&&<p className="mi-notice" role="status">正在后台查询，可离开此页后从记录继续查看。不会自动翻页。</p>}
     {snapshot.error&&<p className="feedback feedback-warning" role="alert">{snapshot.error}</p>}
     {snapshot.status==='unknown'&&snapshot.can_edit&&<div className="mi-cost"><label><input type="checkbox" checked={checked} onChange={e=>setChecked(e.target.checked)}/>我已核对服务商任务、返回结果及扣费记录，确认可以解除重复请求保护。</label><button type="button" className="button-secondary" disabled={!checked||busy} onClick={()=>void act(async()=>{const page=[...(snapshot.pages||[])].reverse().find(v=>v.status==='unknown');if(!page)return;const v=await keywordRequest<KeywordSnapshot>('/pages/'+page.id+'/resolve','POST',{checked_provider:true});if(selection.current===v.id)setSnapshot(v);setChecked(false);setNotice('保护已解除。需要重新查询时请主动提交，不会自动重试。');await reloadList();})}>核对后解除保护</button></div>}
    </section>
    <section className="mi-panel"><div className="mi-section-heading"><h3>关键词与位置</h3><span>筛选排序仅作用于已加载数据</span></div><div className="kr-filters"><label>搜索已加载关键词<input value={filter} onChange={e=>setFilter(e.target.value)} placeholder="输入关键词片段"/></label><label>自然排名<select aria-label="自然排名" value={rank} onChange={e=>setRank(e.target.value as typeof rank)}><option value="all">全部</option><option value="top10">前10名</option><option value="top50">前50名</option><option value="unranked">暂无自然排名</option></select></label><label>排序<select aria-label="关键词排序" value={sort} onChange={e=>{const v=e.target.value as typeof sort;setSort(v);setDesc(v==='search_volume'||v==='traffic_share');}}><option value="traffic_share">流量占比</option><option value="natural_rank">自然排名</option><option value="ad_rank">广告排名</option><option value="search_volume">月搜索量</option><option value="keyword">关键词</option></select></label><button type="button" className="button-secondary" onClick={()=>setDesc(v=>!v)}>{desc?'降序 ↓':'升序 ↑'}</button></div>
     <div className="kr-position-setting"><p className="mi-muted">OR 自然位 · SP 商品广告 · SB 品牌广告 · SBV 视频广告 · SOR 来源广告类型。仅使用来源实际页码和页内位置；字段缺失时不换算。</p></div><div className="mi-table-wrap"><table className="kr-table"><thead><tr><th>关键词 / 流量类型</th><th>自然位置 · 来源观测</th><th>广告位置 · 来源观测</th><th>月搜索量 · 估算</th><th>流量占比</th></tr></thead><tbody>{rows.map(v=><tr key={v.keyword.toLowerCase()}><td><strong>{v.keyword}</strong><small>{v.traffic_types.map(t=>t==='ORGANIC'?'自然':t==='ADS'?'广告':t).join(' · ')||'未提供类型'}</small></td><td><>{snapshot.provider==='xiyou'?<Positions values={v.positions}/>:<>原始名次 {number(v.natural_rank)}<small>实际位置和采集时间未提供</small></>}</></td><td><>{snapshot.provider==='xiyou'?<Positions values={v.positions} ads/>:<>原始名次 {number(v.ad_rank)}<small>实际位置未提供</small><small>更新时间：{time(v.ad_rank_at)}</small></>}</></td><td>{number(v.search_volume)}</td><td>{v.traffic_share==null?'—':(v.traffic_share*100).toFixed(2)+'%'}</td></tr>)}</tbody></table></div>
     {snapshot.provider==='xiyou'&&!!rows.length&&<KeywordTrafficDetails rows={rows}/>}
     {!rows.length&&<p className="mi-module-empty">{pending(snapshot)?'等待服务商返回数据…':snapshot.loaded_count?'当前筛选没有匹配结果。':stateEmpty}</p>}
     <div className="kr-page-footer"><small>已显示 {rows.length} / {snapshot.loaded_count} 个已加载词。{snapshot.truncated?'来源或接口有截断上限，尚未获取全部关键词。':'暂无排名用“—”表示。'}</small>{snapshot.can_edit&&snapshot.next_cursor!==null&&<button type="button" className="button-secondary" disabled={!!blocked||!accepted} onClick={()=>void more()}>{snapshot.status==='failed'?'重试下一页查询':'加载更多 · 可能扣费'}</button>}</div>
     {snapshot.status==='failed'&&!snapshot.loaded_pages&&<p className="mi-muted">可在左侧点击“查询关键词”重新提交；请先确认失败原因。</p>}
     {!snapshot.can_edit&&<p className="mi-muted">此记录为团队只读快照，新增采集请使用你自己的查询条件。</p>}
    </section>
    <section className="mi-panel"><div className="mi-section-heading"><h3>历史位置对比</h3><span>按同站点、ASIN与查询范围匹配</span></div><div className="kr-compare-controls"><label>选择对照记录<select value={baseline} disabled={busy} onChange={e=>{setBaseline(e.target.value);setComp(null);}}><option value="">请选择同范围记录</option>{candidates.map(v=><option value={v.id} key={v.id}>查询 {time(v.created_at)} · {v.loaded_count}词 · {v.author}</option>)}</select></label><button type="button" className="button-secondary" disabled={busy||!baseline||!snapshot.loaded_pages} onClick={()=>void act(async()=>{const id=snapshot.id;const v=await keywordRequest<KeywordComparison>('/snapshots/'+id+'/compare/'+baseline);if(selection.current===id)setComp(v);})}>比较已加载数据</button></div>
     {!candidates.length&&<p className="mi-muted">当前列表暂无同范围记录。可加载更多历史记录，或重新采集后比较；不会自动购买历史数据。</p>}
     {comp&&<><p className="mi-muted">{comp.note}</p><div className="mi-table-wrap"><table><thead><tr><th>关键词</th><th>自然位置 · 对照 → 当前</th><th>自然变化</th><th>广告位置 · 对照 → 当前</th><th>广告变化</th></tr></thead><tbody>{comp.items.map(v=><tr key={v.keyword}><td>{v.keyword}<small>{v.observation==='new'?'本次新增收录':v.observation==='missing'?'本次未返回':'两次均有收录'}</small></td><td>{comp.provider==='xiyou'?<><Positions values={v.positions_before}/><small>↓ 当前</small><Positions values={v.positions_after}/></>:<>名次 {number(v.natural_rank_before)} → {number(v.natural_rank_after)}</>}<small>对照关键词快照：{time(v.updated_at_before)}</small><small>当前关键词快照：{time(v.updated_at_after)}</small></td><td>{rankChange(v.natural_rank_change)}</td><td>{comp.provider==='xiyou'?<><Positions values={v.positions_before} ads/><small>↓ 当前</small><Positions values={v.positions_after} ads/></>:<>名次 {number(v.ad_rank_before)} → {number(v.ad_rank_after)}</>}<small>对照更新：{time(v.ad_rank_at_before)}</small><small>当前更新：{time(v.ad_rank_at_after)}</small></td><td>{rankChange(v.ad_rank_change)}</td></tr>)}</tbody></table></div></>}
    </section>
    <section className="mi-panel"><div className="mi-section-heading"><h3>调用与额度记录</h3><span>逐页保留 · 不自动重试</span></div>{snapshot.pages?.map(v=><div className="kr-billing" key={v.id}><div><strong>第 {Math.floor(v.cursor/50)+1} 页 · {rankStatus[v.status]}</strong><small>{time(v.created_at)}</small>{v.error&&<p>{v.error}</p>}</div><div><span>{v.cost_credits!=null?`本次扣 ${v.cost_credits} credits`:v.billing?.chargedUnits!=null?`本次扣 ${v.billing.chargedUnits} 次`:['queued','running'].includes(v.status)?'等待服务商返回':'扣费未返回，请以服务商记录为准'}</span>{v.billing?.remainingUnits!=null&&<small>该次调用后剩余 {v.billing.remainingUnits} 次（历史值）</small>}</div></div>)}</section>
   </>}
  </div></div>
 </div>;
}
