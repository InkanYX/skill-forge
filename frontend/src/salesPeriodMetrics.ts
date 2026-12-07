export const periodBusinessMetrics=['sales','sessions','page_views','units','orders','unit_session_rate'];
export const periodAdMetrics=['spend','promotion_ratio','ad_sales','clicks','impressions','ctr','cpc','acos'];
const higher=new Set(['sales','units','orders','unit_session_rate','ad_sales','ctr']);
const lower=new Set(['promotion_ratio','acos','cpc']);
const rates=new Set(['unit_session_rate','promotion_ratio','ctr','acos']);
import type { SalesFilters } from './salesAnalysisApi';
export function comparisonFilters(filters:SalesFilters){
  const allowed=new Set(['marketplace']);
  return Object.fromEntries(Object.entries(filters).filter(([k,v])=>allowed.has(k)&&(Array.isArray(v)?v.length>0:!!v)));
}
export function comparePeriodMetric(key:string,base:number|null|undefined,peer:number|null|undefined,comparable:boolean){
  if(!comparable||base==null||peer==null||!Number.isFinite(base)||!Number.isFinite(peer))return null;
  const difference=base-peer;
  if(Math.abs(difference)<=1e-9*Math.max(1,Math.abs(base),Math.abs(peer)))return {status:'tie',icon:'=',text:'持平',detail:'两边数值相同'};
  const up=difference>0;
  const directional=higher.has(key)||lower.has(key);
  const better=higher.has(key)?up:!up;
  const change=rates.has(key)?`${(Math.abs(difference)*100).toLocaleString('zh-CN',{maximumFractionDigits:2})} 个百分点`:
    `${Math.abs(difference).toLocaleString('zh-CN',{maximumFractionDigits:2})}`;
  return {status:directional?(better?'better':'worse'):'neutral',icon:up?'↑':'↓',
    text:directional?(better?'本方更优':'对方更优'):(up?'本方更高':'本方更低'),
    detail:`比对方${up?'高':'低'} ${change}${directional?'':'；此指标高低不直接代表优劣'}`};
}
