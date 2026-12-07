import { useEffect, useState } from 'react';
import { salesRequest as request, type AnalysisQuery, type SalesPeriodComparison as Comparison, type ComparisonSettings, type ComparisonLinkOptions, type ComparisonPreset, type SalesFilters } from './salesAnalysisApi';
import { SalesSearchSelect } from './SalesSearchSelect';
import { SalesMultiSelect } from './SalesMultiSelect';
import { SalesPanel } from './SalesPanel';
import { changeSalesDimension, selectedValues } from './salesDimensionFilters';
import { comparisonFilters, comparePeriodMetric, periodBusinessMetrics, periodAdMetrics } from './salesPeriodMetrics';
import './sales-period-comparison.css';

type Format=(value:number|null|undefined,key:string,currency?:string)=>string;
export function SalesPeriodComparison({query,epoch,labels,format,applyQuery}:{query:AnalysisQuery;epoch:number;labels:Record<string,string>;format:Format;applyQuery:(patch:Partial<AnalysisQuery>)=>void}){
  const [base,setBase]=useState(''),[peer,setPeer]=useState(''),[period,setPeriod]=useState('');
  const [options,setOptions]=useState<string[]>([]),[ownSales,setOwnSales]=useState<string[]>([]);
  const [data,setData]=useState<Comparison|null>(null),[busy,setBusy]=useState(true),[error,setError]=useState(''),[optionError,setOptionError]=useState(''),[retry,setRetry]=useState(0);
  const [baseFilters,setBaseFilters]=useState<SalesFilters>({}),[peerFilters,setPeerFilters]=useState<SalesFilters>({});
  const [baseLinks,setBaseLinks]=useState<string[]>([]),[peerLinks,setPeerLinks]=useState<string[]>([]);
  const [linkOptions,setLinkOptions]=useState<ComparisonLinkOptions>({base:[],peer:[],base_fields:{},peer_fields:{}}),[linkBusy,setLinkBusy]=useState(false);
  const [presets,setPresets]=useState<ComparisonPreset[]>([]),[presetId,setPresetId]=useState(''),[presetName,setPresetName]=useState(''),[presetBusy,setPresetBusy]=useState(false),[presetMessage,setPresetMessage]=useState(''),[presetError,setPresetError]=useState('');
  const filters=JSON.stringify(comparisonFilters(query.filters));
  const settings:ComparisonSettings={start:query.start,end:query.end,currency:query.currency,filters:JSON.parse(filters),base_sales:base,peer_sales:peer,base_filters:baseFilters,peer_filters:peerFilters,base_links:baseLinks,peer_links:peerLinks};
  const payload=JSON.stringify(settings),linkPayload=JSON.stringify({...settings,base_links:[],peer_links:[]});
  useEffect(()=>{let live=true;request<ComparisonPreset[]>('/comparison-presets').then(v=>{if(live)setPresets(v);}).catch(e=>{if(live)setPresetError(e.message);});return()=>{live=false;};},[]);
  useEffect(()=>{
    let live=true;setLinkBusy(true);setOptionError('');
    const timer=setTimeout(()=>{request<ComparisonLinkOptions>('/period-comparison/links','POST',JSON.parse(linkPayload)).then(v=>{if(live)setLinkOptions(v);}).catch(e=>{if(live)setOptionError(e.message);}).finally(()=>{if(live)setLinkBusy(false);});},200);
    return()=>{live=false;clearTimeout(timer);};
  },[linkPayload,epoch,retry]);
  async function savePreset(){
    setPresetBusy(true);setPresetError('');setPresetMessage('');
    try{const v=await request<ComparisonPreset>('/comparison-presets','POST',{name:presetName.trim(),settings});setPresets(p=>[v,...p]);setPresetId(v.id);setPresetName('');setPresetMessage('对比方案已保存，下次打开会重新读取当前有权查看的数据。');}
    catch(e){setPresetError((e as Error).message);}finally{setPresetBusy(false);}
  }
  function loadPreset(id:string){
    setPresetId(id);const v=presets.find(p=>p.id===id);if(!v)return;
    const s=v.settings;setBase(s.base_sales);setPeer(s.peer_sales);setBaseFilters(s.base_filters);setPeerFilters(s.peer_filters);setBaseLinks(s.base_links);setPeerLinks(s.peer_links);setPeriod('');
    applyQuery({start:s.start,end:s.end,currency:s.currency,filters:s.filters});setPresetMessage('已应用对比方案，正在按当前权限更新数据。');
  }
  async function deletePreset(){
    if(!presetId)return;setPresetBusy(true);setPresetError('');
    try{await request('/comparison-presets/'+presetId,'DELETE');setPresets(p=>p.filter(v=>v.id!==presetId));setPresetId('');setPresetMessage('对比方案已删除，当前筛选和原始报表保留。');}
    catch(e){setPresetError((e as Error).message);}finally{setPresetBusy(false);}
  }
  useEffect(()=>{
    let live=true;setOptionError('');
    request<{sales:string[];own_sales:string[]}>('/period-comparison/options','POST',{start:query.start,end:query.end,currency:query.currency,filters:JSON.parse(filters)})
      .then(v=>{if(live){setOptions(v.sales);setOwnSales(v.own_sales);}}).catch(e=>{if(live){setOptions([]);setOwnSales([]);setOptionError(e.message);}});
    return()=>{live=false;};
  },[query.start,query.end,query.currency,filters,epoch,retry]);
  useEffect(()=>{
    let live=true;setBusy(true);setData(null);setError('');
    const timer=setTimeout(()=>{request<Comparison>('/period-comparison','POST',JSON.parse(payload))
      .then(v=>{if(live)setData(v);}).catch(e=>{if(live)setError(e.message);}).finally(()=>{if(live)setBusy(false);});},200);
    return()=>{live=false;clearTimeout(timer);};
  },[payload,epoch,retry]);
  const selected=data?.periods.find(p=>p.period===period)||data?.periods.find(p=>p.comparable)||data?.periods[0];
  const adComparable=!!selected?.comparable&&!!selected.base?.ad_days&&selected.base.ad_days===selected.peer?.ad_days;
  const metricKeys=[...periodBusinessMetrics,...periodAdMetrics];
  function badge(key:string){return comparePeriodMetric(key,selected?.base?.metrics[key],selected?.peer?.metrics[key],!!selected?.comparable&&(!periodAdMetrics.includes(key)||adComparable));}
  const scores=metricKeys.map(badge),wins=scores.filter(v=>v?.status==='better').length,losses=scores.filter(v=>v?.status==='worse').length;
  const activeFilters=Object.entries(JSON.parse(filters) as SalesFilters);
  return <SalesPanel className="sa-period-comparison" title="销售周期与竞对对比" header={<><div><small>SALES PERIOD / HEAD TO HEAD</small><h2>销售周期<span>看见表现，也看见差距</span></h2><p>双方分别勾选参与对比的链接，支持一对多、多对多，按同一统计周期汇总。</p></div><span className={'spc-mode '+(peer?'comparing':'')}>{peer?'竞对对比中':'我的数据'}</span></>}>
    <div className="spc-presets"><SalesSearchSelect label="已保存的对比方案" value={presetId} options={presets.map(p=>({value:p.id,label:p.name}))} emptyLabel="选择已保存的对比方案" disabled={presetBusy} onChange={loadPreset}/><input aria-label="对比方案名称" placeholder="例如：车棚同尺寸链接对比" maxLength={120} value={presetName} onChange={e=>setPresetName(e.target.value)}/><button className="button-secondary" disabled={presetBusy||!presetName.trim()} onClick={()=>void savePreset()}>保存当前方案</button>{presetId&&<button className="button-secondary" disabled={presetBusy} onClick={()=>void deletePreset()}>删除所选方案</button>}{presetMessage&&<span role="status">{presetMessage}</span>}</div>
    {presetError&&<div className="sa-feedback error" role="alert">{presetError}</div>}
    <div className="spc-controls">
      <div className="spc-selector"><span>本方销售</span><SalesSearchSelect label="本方销售" value={base} emptyLabel="我的数据 · 本人上传" options={options.filter(v=>v!==peer).map(v=>({value:v,label:v}))} onChange={v=>{setBase(v);setBaseFilters({});setBaseLinks([]);if(v===peer)setPeer('');setPeriod('');}}/></div>
      <span className="spc-versus" aria-hidden="true">VS</span>
      <div className="spc-selector"><span>对比销售</span><SalesSearchSelect label="对比销售" value={peer} emptyLabel="不对比 · 仅看本方" options={options.filter(v=>v!==base).map(v=>({value:v,label:v}))} onChange={v=>{setPeer(v);setPeerFilters({});setPeerLinks([]);setPeriod('');}}/></div>
      <label className="spc-period"><span>统计周期（含首尾日）</span><select aria-label="对比统计周期" value={selected?.period||''} disabled={!data?.periods.length||busy} onChange={e=>setPeriod(e.target.value)}>{!data?.periods.length?<option value="">暂无统计周期</option>:data.periods.map(p=><option key={p.period} value={p.period}>{p.period}{peer?(!p.base?' · 本方缺数据':!p.peer?' · 对方缺数据':''):''}</option>)}</select></label>
      {peer&&<button className="button-secondary spc-stop" onClick={()=>{setPeer('');setPeerLinks([]);setPeerFilters({});setPeriod('');}}>结束对比</button>}
    </div>
    <div className="spc-link-controls">{(['base',...(peer?['peer']:[])] as ('base'|'peer')[]).map(side=>{
      const values=side==='base'?baseLinks:peerLinks,setValues=side==='base'?setBaseLinks:setPeerLinks,sideFilters=side==='base'?baseFilters:peerFilters,setSideFilters=side==='base'?setBaseFilters:setPeerFilters;
      const available=linkOptions[side],fields=side==='base'?linkOptions.base_fields:linkOptions.peer_fields,title=side==='base'?'本方':'对方';
      return <section className={'spc-link-side '+side} key={side}><h3>{title}参与对比的链接<small>{linkBusy?'更新选项中…':values.length?`已选 ${values.length} 个`:`全部 ${available.length} 个`}</small></h3>
        <SalesMultiSelect label={title+'链接'} value={values} options={available.map(v=>({value:v.id,label:[v.name,v.account,v.marketplace,v.spus.join('/'),v.sizes.join('/')].filter(Boolean).join(' · ')}))} onChange={v=>{setValues(v);setPeriod('');}} emptyLabel="全部链接（可搜索并勾选多个）"/>
        <div className="spc-link-filters">{[['product_type','产品类型'],['spu','SPU'],['size','尺寸'],['account','店铺账号']].map(([key,name])=><div key={key}><span>{name}</span><SalesMultiSelect label={title+name} value={selectedValues(sideFilters[key])} options={(fields[key]||[]).map(v=>({value:v,label:v}))} onChange={v=>{setSideFilters(changeSalesDimension(sideFilters,key,v));setValues([]);setPeriod('');}}/></div>)}</div>
        <p>筛选仅作用于{title}。清空链接限制后统计该侧全部匹配链接；切换销售或规格后需重新选择链接。</p>
      </section>;
    })}</div>
    <div className="spc-context"><span>共同口径：{query.currency} · {query.start||query.end?`${query.start||'最早'} 至 ${query.end||'最新'}`:'全部已上传周期'}{activeFilters.map(([k,v])=><span key={k}> · {selectedValues(v).join('、')}</span>)}</span><span>沿用日期、币种及站点；双方产品规格与链接分别选择。</span></div>
    {(error||optionError)&&<div className="sa-feedback error" role="alert">{error||optionError}<button onClick={()=>setRetry(v=>v+1)}>重试对比</button></div>}
    {busy?<div className="spc-loading" role="status"><i/>正在整理销售周期与同期广告…</div>:data&&<>
      {data.overlap&&<p className="spc-warning" role="status">双方范围包含相同业务链接，请调整本方销售或勾选互不重叠的链接后再判断优劣。</p>}
      {peer&&!data.overlap&&selected&&!selected.comparable&&<p className="spc-warning" role="status">当前周期只有一方有数据，暂不判断优劣。请切换共同周期或补充相同起止日期的报表。</p>}
      {peer&&selected?.comparable&&<div className="spc-score"><span><i className="spc-dot"/>本方更优 <b>{wins}</b> 项</span><span><i className="spc-dot peer"/>对方更优 <b>{losses}</b> 项</span><small>↑ ↓ 表示数值方向；颜色表示优劣。流量和广告花费仅比较高低。</small></div>}
      <div className={'spc-cards '+(peer?'paired':'')}>
        {(['base',...(peer?['peer']:[])] as ('base'|'peer')[]).map(side=>{
          const subject=side==='base'?data.base:data.peer,point=selected?.[side];
          return <article className={'spc-card '+side} key={side} aria-label={side==='base'?'本方数据':'对方数据'}>
            <header><div><small>{side==='base'?'01 / YOUR PERFORMANCE':'02 / COMPETITOR'}</small><h3>{subject?.name||peer}</h3><p>{selected?.period||'暂无统计周期'}</p><p className="spc-link-count">{side==='base'?baseLinks.length?`指定 ${baseLinks.length} 个链接`:'全部匹配链接':peerLinks.length?`指定 ${peerLinks.length} 个链接`:'全部匹配链接'} · 当前范围有数据 {subject?.data.links?.length||0} 个</p></div><span>{side==='base'?'本方':'对方'}</span></header>
            {!point?<div className="spc-empty">{side==='base'?'本方':'对方'}在当前周期暂无可用销售报表。</div>:<>
              <div className="spc-main-value"><span>业务销售额 · {query.currency}</span><div><strong>{format(point.metrics.sales,'sales',query.currency)}</strong>{side==='base'&&peer&&badge('sales')&&<MetricBadge value={badge('sales')!}/>}</div></div>
              {[{title:'流量与转化',keys:periodBusinessMetrics.filter(k=>k!=='sales')},{title:'同期广告',keys:periodAdMetrics}].map(group=><section className="spc-metric-group" key={group.title}><h4>{group.title}{group.title==='同期广告'&&<span>{point.ad_rows?`${point.ad_rows} 行 · ${point.ad_days} 天有记录`:'未匹配到广告'}</span>}</h4><dl>{group.keys.map(key=>{const comparison=side==='base'&&peer?badge(key):null;return <div key={key} data-metric={key}><dt>{labels[key]}</dt><dd>{format(point.metrics[key],key,query.currency)}</dd>{comparison&&<MetricBadge value={comparison}/>}</div>;})}</dl></section>)}
            </>}
          </article>;
        })}
        {!peer&&<aside className="spc-invite"><span aria-hidden="true">⇄</span><h3>和另一位销售，同周期对照</h3><p>选择上方“对比销售”，展示两边数据以及本方领先、落后的指标。</p><small>仅使用本人、已共享或管理权限允许查看的报表。</small>{!base&&ownSales.length>1&&<small>你的报表包含 {ownSales.length} 位销售，可先指定本方销售。</small>}</aside>}
      </div>
      {peer&&selected?.comparable&&!adComparable&&<p className="spc-warning">两边广告有记录天数不一致或缺少广告，广告指标暂不标优劣；销售与转化指标正常比较。</p>}
      {(data.base.data.warnings.filter(w=>w.includes('排除')).length>0||data.peer?.data.warnings.some(w=>w.includes('排除')))&&<div className="spc-warning">{[...new Set([...data.base.data.warnings,...(data.peer?.data.warnings||[])].filter(w=>w.includes('排除')))].map(w=><p key={w}>{w}</p>)}</div>}
      <details className="spc-history"><summary>查看本方全部周期数据<span>{data.base.data.trend.length} 个周期</span></summary><div className="sa-table-wrap" tabIndex={0} role="region" aria-label="本方销售周期历史"><table><thead><tr><th>统计周期（含首尾日）</th>{metricKeys.map(k=><th key={k}>{labels[k]}</th>)}<th>广告记录</th></tr></thead><tbody>{[...data.base.data.trend].reverse().map(t=><tr key={t.period}><th scope="row">{t.period}</th>{metricKeys.map(k=><td key={k}>{format(t.metrics[k],k,query.currency)}</td>)}<td>{t.ad_rows?`${t.ad_days} 天有记录`:'未匹配'}</td></tr>)}</tbody></table></div></details>
    </>}
    <p className="spc-footnote">转化率 = 订购数量 ÷ 会话数。销售额、订购数量、订单、转化率、广告归因销售额及 CTR 按高者更优；推广占比、ACOS、CPC 按低者更优。不同周期不比较，缺失值不当零；广告仅反映已上传记录。</p>
  </SalesPanel>;
}
function MetricBadge({value}:{value:NonNullable<ReturnType<typeof comparePeriodMetric>>}){
  return <span className={'spc-badge '+value.status} title={value.detail} aria-label={value.text+'，'+value.detail}><span aria-hidden="true">{value.icon}</span>{value.text}</span>;
}
