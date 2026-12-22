import {useEffect,useState} from 'react';
import './historical-operations.css';
import KeywordLibrary from './KeywordLibrary';

export const views:Record<string,string>={terms:'关键词库',roots:'词根与需求',products:'产品反查',waste:'超目标花费',negative:'否词候选',budget:'预算试算',trend:'运营趋势',detail:'传统明细'};
const cycles={dynamic:'智能动态周期',month:'自然月',quarter:'自然季度',opsQuarter:'运营季度 · 2 月起',half:'自然半年',opsHalf:'运营半年 · 2 月起',year:'自然年度',opsYear:'运营年度 · 8 月起',custom:'整个所选区间'};
const metrics:Record<string,string>={purchases:'购买量',sales:'广告销售额',spend:'花费',clicks:'点击量',impressions:'展示量'};
const names:Record<string,string>={...metrics,terms:'搜索词数',products:'关联 ASIN',selling:'有订单的推广 ASIN',ctr:'CTR',cpc:'CPC',cvr:'CVR',acos:'ACOS',direct:'推广销售额',halo:'光环销售额',direct_acos:'推广 ACOS',risk:'待核或排除行',gap:'超目标金额',zero_probability:'零单概率'};
type Range=Record<string,[number,number]>;
type Point={start:string;end:string;days:number;partial:boolean;raw:Range;safe:Range;raw_change:string;safe_change:string};
type Row={name:string}&Record<string,number|null>;
type Result={points:Point[];overall:Point|null;items:Row[];total:number};
type Query={raw:boolean;q:string;asin:string;currency:string;match_mode:string;start:string;end:string};
export type Props={view:string;query:Query;request:<T>(path:string,method:string,body:unknown)=>Promise<T>;jump:(view:string,patch:Partial<Query>)=>void};
const fmt=(n:number|null,k='')=>n==null?'—':['ctr','cvr','acos','direct_acos','zero_probability'].includes(k)?(n*100).toFixed(2)+'%':n.toLocaleString('zh-CN',{maximumFractionDigits:2});
const range=([a,b]:number[])=>a===b?fmt(a):`${fmt(a)} – ${fmt(b)}`;
const coverage=([a,b]:number[])=>b?fmt(a/b,'ctr'):'—';
function Band({points,raw,metric}:{points:Point[];raw:boolean;metric:string}){
  const [hover,setHover]=useState<number>();
  const mode=raw?'raw':'safe', max=Math.max(1,...points.map(p=>p[mode][metric][1]));
  const n=points.length,step=924/n,x=(i:number)=>66+(i+.5)*step,y=(v:number)=>218-190*v/max;
  const line=(side:number)=>points.map((p,i)=>`${x(i)},${y(p[mode][metric][side])}`);
  const index=hover??n-1,p=points[index]||points[n-1],v=p[mode];
  return <><div className="hop-plot" onMouseLeave={()=>setHover(undefined)}>
    <svg viewBox="0 0 1000 255" aria-label="各期指标下限与上限">
      {[0,.25,.5,.75,1].map(f=><g key={f}><text x="59" y={y(max*f)+4} textAnchor="end">{Intl.NumberFormat('zh-CN',{notation:'compact'}).format(max*f)}</text><path d={`M66 ${y(max*f)}H990`} stroke="#dfe7e1"/></g>)}
      <polygon points={[...line(0),...line(1).reverse()].join(' ')} fill="#d2e9de"/>
      {[0,1].map(j=><polyline key={j} points={line(j).join(' ')} fill="none" stroke={j?'#b46a25':'#13654e'} strokeDasharray={j?'5 4':undefined} strokeWidth="2"/>)}
      {points.map((d,i)=><g key={d.start}>
        {i%Math.ceil(n/9)===0&&<text x={x(i)} y="242" textAnchor="middle">{d.start.slice(2)}</text>}
        {[0,1].map(j=><circle key={j} cx={x(i)} cy={y(d[mode][metric][j])} r={i===index?4:n<70?2:0} fill={j?'#b46a25':'#13654e'}/>)}
        <rect x={x(i)-step/2} y="15" width={step} height="210" fill={index===i?'#195f4810':'transparent'} tabIndex={0} aria-label={d.start+' '+range(d[mode][metric])} onFocus={()=>setHover(i)} onMouseEnter={()=>setHover(i)}/>
      </g>)}
    </svg>
    {hover!=null&&<div role="status" className="hop-tip" style={index<n/2?{left:`${x(index)/10}%`}:{right:`${100-x(index)/10}%`}}><b>{p.start} 至 {p.end}</b>
      {Object.entries(metrics).map(([k,t])=><div key={k}>{t}<strong>{range(v[k])}</strong></div>)}
      <div>完整归期 CTR / CVR<strong>{fmt(v.impressions[0]?v.clicks[0]/v.impressions[0]:null,'ctr')} / {fmt(v.clicks[0]?v.purchases[0]/v.clicks[0]:null,'cvr')}</strong></div>
      <div>待核或排除行<strong>{p.raw.risk[1]}</strong></div></div>}
  </div>
  <div className="hop-summary"><b>{p.start} 至 {p.end} · {p.days} 天{p.partial?' · 非完整期':''}</b><span>{metrics[metric]} {range(v[metric])}</span><span>归期覆盖 {coverage(v[metric])}</span><strong>日均购买量 · {raw?p.raw_change:p.safe_change}</strong></div>
  <details className="ha-notes"><summary>逐期对照原始累加与严格去重</summary><div className="ha-table-wrap"><table><thead><tr>{['起止日期','天数','原始 '+metrics[metric],'严格 '+metrics[metric],'待核或排除行','原始日均购买变化','严格日均购买变化'].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{points.map(d=><tr key={d.start}><td>{d.start} 至 {d.end}{d.partial?' *':''}</td><td>{d.days}</td><td>{range(d.raw[metric])}</td><td>{range(d.safe[metric])}</td><td>{d.raw.risk[1]}</td><td>{d.raw_change}</td><td>{d.safe_change}</td></tr>)}</tbody></table></div></details></>;
}

const defaults={min_clicks:0,min_orders:0,min_spend:0,min_cvr:0,max_cpc:0,target:30,baseline:5};
const inputs={min_clicks:'最低点击',min_orders:'最低购买',min_spend:'最低花费',min_cvr:'最低 CVR %',max_cpc:'最高 CPC',target:'目标 ACOS %',baseline:'基准 CVR %'};
export function Operations(props:Props){
  const [cycle,setCycle]=useState('dynamic'),[metric,setMetric]=useState('purchases');
  const [root,setRoot]=useState(''),[unit,setUnit]=useState('word');
  const {view,query}=props;
  if(view==='budget')return <Budget currency={query.currency}/>;
  if(view==='terms')return <KeywordLibrary {...props} root={root} unit={unit} changeRoot={(r,u)=>{setRoot(r);setUnit(u);}}/>;
  return <Explorer {...props} key={JSON.stringify([view,query,root,unit,cycle])} {...{cycle,setCycle,metric,setMetric,root,setRoot,unit,setUnit}}/>;
}
type SetText=(s:string)=>void;
function Explorer({query,view,request,jump,cycle,setCycle,metric,setMetric,root,setRoot,unit,setUnit}:Props&{cycle:string;setCycle:SetText;metric:string;setMetric:SetText;root:string;setRoot:SetText;unit:string;setUnit:SetText}){
  const trend=view==='trend',roots=view==='roots',negative=view==='negative';
  const [params,setParams]=useState({...defaults,min_clicks:negative?30:0}),[draft,setDraft]=useState(params);
  const [page,setPage]=useState(1),[segment,setSegment]=useState('all');
  const [data,setData]=useState<Result>(),[error,setError]=useState(''),[retry,setRetry]=useState(0);
  const filter=view==='terms'?root:'';
  useEffect(()=>{let live=true;setError('');setData(undefined);
    request<Result>('/operations','POST',{...query,view,cycle,page,segment,unit,root:filter,...params,min_cvr:params.min_cvr/100,target:params.target/100,baseline:params.baseline/100})
      .then(r=>{if(live)setData(r);}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};
  },[query,view,cycle,page,segment,unit,filter,params,retry,request]);
  const mode=query.raw?'raw':'safe';
  const columns=[...(negative?['zero_probability']:view==='waste'?['gap']:[]),'clicks','purchases','spend','sales','acos','cvr','cpc','ctr','impressions',...(roots?['terms','products']:['direct','halo','direct_acos',...(view==='products'?['terms']:['products','selling'])]),'risk'];
  function exportRows(rows:Row[]){
    const text=JSON.stringify({view:views[view],filters:{...query,root:filter,unit,segment,...params,page},columns:names,rows},null,2);
    const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type:'application/json'}));a.download='历史广告-需求证据.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  return <section className="ha-chart-panel hop"><div className="ha-section-title"><div><small>{query.currency} / {query.raw?'原始累加':'严格去重'} / {query.asin||'全部商品'}</small><h2>{views[view]} {query.q&&`· ${query.match_mode==='exact'?'精准':'包含'} “${query.q}”`}</h2></div>
    {trend&&<div className="hop-controls"><label>周期<select value={cycle} onChange={e=>setCycle(e.target.value)}>{Object.entries(cycles).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label><label>趋势指标<select value={metric} onChange={e=>setMetric(e.target.value)}>{Object.entries(metrics).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></div>}
    {roots&&<select aria-label="词根类型" value={unit} onChange={e=>{setRoot('');setUnit(e.target.value);}}><option value="word">单词</option><option value="phrase">双词短语</option><option value="attribute">需求属性与尺寸</option></select>}
    {view==='terms'&&<><select aria-label="关键词分类" value={segment} onChange={e=>{setPage(1);setSegment(e.target.value);}}><option value="all">全部搜索词</option><option value="efficient">ACOS 达标</option><option value="multi">多个推广商品有订单</option><option value="long">成交长尾词 · 至少三词</option></select>{filter&&<button onClick={()=>setRoot('')}>清除词根 · {filter} ×</button>}</>}
  </div>
  {trend?<><p>实线为完整落入周期的记录，虚线为所有相交记录。上下限按所选口径计算，各期上限不可相加。相邻两期日均购买量范围不重叠时才判断涨跌。</p>
    {cycle==='dynamic'&&<p>在 7 至 180 天的候选周期中，优先选择销售额、购买量和花费归期覆盖高、样本充足的短周期。横轴按期排列，每期天数可能不同。</p>}
    {data?.overall&&<><div className="ha-kpis">{['purchases','sales','spend','clicks'].map(k=><article key={k}><span>{metrics[k]} · 全区间</span><strong>{range(data.overall![mode][k])}</strong><small>{query.raw?'严格去重':'原始累加'} {range(data.overall![query.raw?'safe':'raw'][k])}</small></article>)}</div>
      <Band points={data.points} raw={query.raw} metric={metric}/></>}
  </>:<><form className="hop-controls" onSubmit={e=>{e.preventDefault();setPage(1);setParams({...draft});}}>
    {(Object.keys(inputs) as (keyof typeof inputs)[]).filter(k=>negative?['min_clicks','min_spend','baseline'].includes(k):roots?['min_clicks','min_orders','min_spend'].includes(k):k!=='baseline').map(k=><label key={k}>{inputs[k]}<input type="number" required min={['target','baseline'].includes(k)?.01:0} max={k==='baseline'||k==='min_cvr'?100:k==='target'?1000:undefined} step={['min_clicks','min_orders'].includes(k)?1:'any'} value={draft[k]} onChange={e=>setDraft({...draft,[k]:Number(e.target.value)})}/></label>)}<button className="button-primary">筛选结果</button></form>
    <p>合并所选同币种范围，仅计完整落在日期内的记录。{roots?'同一搜索词内重复词根只计一次，各行不可相加。点击查看来源搜索词。':'缺少推广或光环金额时显示 —。最高 CPC 为 0 表示不限。'}{negative?' 零购买、零销售供人工复核。零单概率基于独立点击和基准 CVR，不能直接判定应否词。':''}{view==='waste'?' 超目标金额为花费减销售额乘目标 ACOS，仅表示差额。':''}</p>
    {data&&data.total>0&&<><div className="hop-summary"><b>共 {data.total.toLocaleString()} 项</b><button onClick={()=>exportRows(data.items)}>导出本页需求证据</button></div>
      <div className="ha-table-wrap"><table><thead><tr><th>{roots?'词根':view==='products'?'推广 ASIN':'搜索词'}</th>{columns.map(k=><th key={k}>{names[k]}</th>)}</tr></thead><tbody>{data.items.map(row=><tr key={row.name}><td>{!row.name?'未提供':<><button className="ha-term-link" onClick={()=>{if(roots){setRoot(row.name);jump('terms',{});}else if(view==='products'){setRoot('');jump('terms',{asin:row.name,q:''});}else jump('trend',{q:row.name,match_mode:'exact'});}}>{row.name}</button>{!roots&&view!=='products'&&<button className="hop-link" onClick={()=>jump('products',{q:row.name,match_mode:'exact'})}>关联商品 ↗</button>}</>}</td>{columns.map(k=><td key={k}>{fmt(row[k],k)}</td>)}</tr>)}</tbody></table></div>
      <div className="ha-pager"><button disabled={page===1} onClick={()=>setPage(page-1)}>上一页</button>{page} / {Math.ceil(data.total/100)}<button disabled={page*100>=data.total} onClick={()=>setPage(page+1)}>下一页</button></div></>}
  </>}
  {error?<p role="alert">{error} <button onClick={()=>setRetry(retry+1)}>重试</button></p>:!data?<div className="ha-empty">正在汇总历史记录…</div>:(trend?!data.overall:!data.total)&&<div className="ha-empty">当前条件没有记录，请调整筛选。</div>}</section>;
}

function Budget({currency}:{currency:string}){
  const [vals,set]=useState([100,30,5,10]);const [price,target,cvr,orders]=vals,cpa=price*target/100;
  return <section className="ha-chart-panel hop"><h2>预算试算 · {currency}</h2><p>按每单一件、固定售价和预期转化率试算。可承受 CPC 是平均点击成本上限，不能直接当作竞价。</p>
    <div className="hop-controls">{['售价','目标 ACOS %','预期 CVR %','目标订单'].map((t,i)=><label key={t}>{t}<input type="number" min="0" value={vals[i]} onChange={e=>set(vals.map((v,j)=>i===j?Math.max(0,Number(e.target.value)):v))}/></label>)}</div>
    {cvr>0&&cvr<=100&&Number.isInteger(orders)?<div className="ha-kpis">{[cpa*cvr/100,cpa,Math.ceil(orders*100/cvr),cpa*orders].map((v,i)=><article key={i}><span>{['可承受 CPC','目标 CPA','所需点击','目标预算'][i]}</span><strong>{fmt(v)}</strong></article>)}</div>:<p>请输入有效转化率和整数订单量。</p>}</section>;
}
