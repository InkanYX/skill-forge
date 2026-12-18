import { apiFetch } from './apiFetch';

export type RankStatus='queued'|'running'|'succeeded'|'failed'|'unknown';
export interface SourcePosition {type:string;page:number|null;index:number|null;rank:number|null;observed_at:string|null}
export interface KeywordRow {keyword:string;natural_rank:number|null;ad_rank:number|null;search_volume:number|null;traffic_share:number|null;traffic_types:string[];updated_at:string|null;ad_rank_at:string|null;positions?:SourcePosition[];natural_rank_at?:string|null;keyword_zh?:string|null;traffic_score?:number|null;organic_score?:number|null;advertising_score?:number|null;acquisition_rate?:number|null;organic_acquisition_rate?:number|null;advertising_acquisition_rate?:number|null;traffic_growth?:number|null;source_state?:string|null}
export interface KeywordPage {id:string;cursor:number;status:RankStatus;error:string;created_at:string;updated_at:string;billing:{chargedUnits?:number;remainingUnits?:number;requestId?:string}|null;source_time:string|null;cost_credits?:number}
export interface KeywordSnapshot {id:string;owner_id:string;author:string;shared:boolean;can_edit:boolean;created_at:string;asin:string;marketplace:string;provider?:'sellersprite'|'xiyou';query_period?:unknown;data_range:'LAST_30_DAYS'|'LAST_7_DAYS'|'MONTH';month:string;traffic_type:'ALL'|'ORGANIC'|'ADS';status:RankStatus;loaded_count:number;loaded_pages:number;next_cursor:number|null;truncated:boolean;data_month:string|null;source_time:string|null;period_start:string|null;period_end:string|null;summary:{allAnalyzed?:boolean;keywordCount?:number;asins?:{asin:string;analyzed:boolean}[]};error:string;items?:KeywordRow[];pages?:KeywordPage[];cache_hit?:boolean}
export interface KeywordComparison {provider?:'sellersprite'|'xiyou';baseline_id:string;current_id:string;note:string;items:{positions_before?:SourcePosition[];positions_after?:SourcePosition[];keyword:string;observation:'both'|'new'|'missing';natural_rank_before:number|null;natural_rank_after:number|null;natural_rank_change:number|null;ad_rank_before:number|null;ad_rank_after:number|null;ad_rank_change:number|null;updated_at_before?:string|null;updated_at_after?:string|null;ad_rank_at_before?:string|null;ad_rank_at_after?:string|null}[]}
export async function keywordRequest<T>(path:string,method='GET',body?:unknown,signal?:AbortSignal):Promise<T>{
 const response=await apiFetch('/api/keyword-rankings'+path,{method,cache:'no-store',signal:signal||AbortSignal.timeout(20000),headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
 const value=await response.json();
 if(!response.ok)throw new Error(typeof value.detail==='string'?value.detail:'请求未完成，请检查ASIN、站点和月份。');
 return value;
}
export async function exportKeywords(id:string){
 const response=await apiFetch('/api/keyword-rankings/snapshots/'+id+'/export',{cache:'no-store',signal:AbortSignal.timeout(20000)});
 if(!response.ok)throw new Error('导出失败，请刷新记录后重试。');
 const url=URL.createObjectURL(await response.blob());const link=document.createElement('a');link.href=url;link.download='keywords-'+id+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
export const rankStatus:Record<RankStatus,string>={queued:'排队中',running:'查询中',succeeded:'已完成',failed:'失败',unknown:'结果待确认'};
export function rankChange(value:number|null){return value===null?'无法比较':value>0?`↑ ${value} 位`:value<0?`↓ ${Math.abs(value)} 位`:'持平';}
export function filterKeywords(rows:KeywordRow[],text:string,rank:'all'|'top10'|'top50'|'unranked',field:keyof Pick<KeywordRow,'natural_rank'|'ad_rank'|'search_volume'|'traffic_share'|'keyword'>,descending:boolean){
 return rows.filter(row=>row.keyword.toLowerCase().includes(text.trim().toLowerCase())&&(rank==='all'||rank==='unranked'?rank!=='unranked'||row.natural_rank===null:row.natural_rank!==null&&row.natural_rank<=(rank==='top10'?10:50))).sort((a,b)=>{
  const x=a[field],y=b[field];if(x===null)return y===null?0:1;if(y===null)return -1;
  const order=typeof x==='string'?x.localeCompare(String(y)):x-Number(y);return descending?-order:order;
 });
}
