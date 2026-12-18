import { useState } from 'react';

export type RatingSignal={status:string;value?:number;count?:number;count_text?:string;count_kind?:string;count_reason?:string;delta?:number;previous_value?:number;reason?:string;scope?:string;alert?:boolean};
export type VariationSignal={status:string;method?:string;parents?:Record<string,string>;expected?:string[];present?:string[];missing?:string[];options?:{asin?:string;label:string;available:boolean}[];reason?:string;parent?:string;details?:Record<string,{reason?:string;source?:string;verified?:boolean}>};
const names:Record<string,string>={disabled:'未启用',unverified:'待核实',baseline:'首次建立基准',changed:'有变化',unchanged:'未变化',intact:'变体组完整',parent_changed:'父体变化，仍在同一组',suspected_split:'疑似拆分，待复查',split:'已复查确认拆分'};
export function AsinListInput({value,onChange}:{value:string[];onChange:(values:string[])=>void}){
  const [text,setText]=useState(value.join('\n'));
  return <textarea aria-label="确认应在同一组的子 ASIN" value={text} placeholder={'每行一个 ASIN，或用逗号分隔\n至少两个，最多二十个'} onChange={e=>{setText(e.target.value);onChange(e.target.value.split(/[\s,，;；]+/).filter(Boolean));}}/>;
}
export default function MonitorSignals({rating,variations}:{rating?:RatingSignal;variations?:VariationSignal}){
  if((!rating||rating.status==='disabled')&&(!variations||variations.status==='disabled'))return null;
  const sizeMethod=variations?.method==='visible-size-options-v1';
  const variationName=sizeMethod?({intact:'尺寸变体齐全',suspected_split:'疑似尺寸变体缺失，待复查',split:'已复查确认尺寸变体缺失'} as Record<string,string>)[variations?.status||'']:undefined;
  return <section className="cm-signal-grid" aria-label="评分与变体关系">
    {rating&&rating.status!=='disabled'&&<article className={rating.alert?'is-abnormal':''}><span className="cm-eyebrow">RATING WATCH</span><h3>商品评分</h3><strong>{rating.value==null?'—':(rating.value/100).toFixed(2)}<small> / 5</small></strong><p>{names[rating.status]||rating.status}{rating.delta!=null&&rating.delta!==0&&<b> · {rating.delta>0?'↑':'↓'} {Math.abs(rating.delta/100).toFixed(2)} 星</b>}</p><div>{rating.count_kind==='review'?'评论':'评分'}数量：{rating.count?.toLocaleString()??rating.count_text??'未能核实'}</div>{rating.count==null&&rating.count_reason&&<small>{rating.count_reason}</small>}<small>{rating.reason||`对比范围：${rating.scope||'当前商品'}。父体变化后重新建立评分基准。`}</small></article>}
    {variations&&variations.status!=='disabled'&&<article className={['split','suspected_split'].includes(variations.status)?'is-abnormal':''}><span className="cm-eyebrow">VARIATION WATCH</span><h3>{sizeMethod?'尺寸变体检查':'变体关系'}</h3><strong className="cm-variation-title">{variationName||names[variations.status]||variations.status}</strong><p>{variations.reason}</p>{sizeMethod&&!!variations.options?.length&&<div className="cm-size-options" aria-label="当前页面尺寸选项">{variations.options.map((option,index)=><span key={`${option.asin||option.label}-${index}`} title={option.asin||'选项未提供 ASIN'}>{option.label}{!option.available&&<small>暂不可售，仍算存在</small>}</span>)}</div>}<div className="cm-relation-list">{variations.expected?.map(asin=><div key={asin}><code>{asin}</code><span>→</span><span><code>{sizeMethod?(variations.present?.includes(asin)?'仍在尺寸选项中':'尺寸选项中待核实'):variations.parents?.[asin]||'父体待核实'}</code>{variations.details?.[asin]?.reason&&<small>{variations.details[asin].reason}</small>}{variations.details?.[asin]?.source==='amazon-current-group-map'&&<small>来源：已核实商品的变体映射</small>}</span></div>)}</div><small>{sizeMethod?'按商品页尺寸按钮或下拉选项检查；缺货不等于被拆。完整页面出现缺失时，约两分钟后自动复查一次。':'读取失败不等于拆分；首次出现不同父体时，约两分钟后自动复查一次。'}</small></article>}
  </section>;
}
