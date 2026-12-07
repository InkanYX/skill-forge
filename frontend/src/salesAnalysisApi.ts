import { apiFetch } from './apiFetch';

export type Metrics=Record<string,number|null>;
export interface SalesBatch {id:string;owner_id:string;author:string;filename:string;status:string;kind:string;account:string;marketplace:string;currency:string;start:string;end:string;shared:boolean;archived:boolean;can_edit:boolean;created_at:string;report:{rows?:number;matches?:Record<string,number>};metadata:{sheets?:SalesSheet[]}}
export interface SalesSheet {sheet:string;kind:string;headers:string[];mapping:Record<string,number>;rows:number;suggested:Record<string,string>;date_basis:string;context_basis:string;sample:string[][]}
export interface SalesPreview {id:string;filename:string;sheets:SalesSheet[]}
export interface SalesSettings {sheet:string;kind:string;account:string;marketplace:string;currency:string;start:string;end:string;period_mode?:'week'|'custom';mapping:Record<string,number>;shared:boolean;selected_sales:string[]}
export interface SalesSelection {options:{name:string;rows:number}[];source_rows:number;unassigned_rows:number;selected_rows?:number;excluded_rows?:number}
export interface Attribution {status:string;dimensions:Record<string,string>;ambiguous:Record<string,string[]>;evidence:string[];candidate_links:{id:string;data:Record<string,string>}[];candidate_products:{id:string;data:Record<string,string>}[];selected_link:string;selected_product:string}
export interface SalesFact {id:string;import_id:string;filename:string;row:number;start:string;end:string;data:Record<string,string>;metrics:Record<string,string>;attribution:Attribution;revision:number;can_edit:boolean;audit:unknown[]}
export interface SalesOptions {can_view_all:boolean;groups:Record<string,string>;metrics:Record<string,string>;fields:Record<string,string[]>;owners:{id:string;name:string}[];currencies:string[]}
export type SalesFilters=Record<string,string|string[]>;
export interface SalesLinkOption {id:string;name:string;sales:string;account:string;marketplace:string;spus:string[];sizes:string[]}
export interface ComparisonSettings {start:string;end:string;currency:string;filters:SalesFilters;base_sales:string;peer_sales:string;base_filters:SalesFilters;peer_filters:SalesFilters;base_links:string[];peer_links:string[]}
export interface ComparisonPreset {id:string;name:string;settings:ComparisonSettings}
export interface ComparisonLinkOptions {base:SalesLinkOption[];peer:SalesLinkOption[];base_fields:Record<string,string[]>;peer_fields:Record<string,string[]>}
export interface AnalysisQuery {scope:string;kind:string;start:string;end:string;currency:string;owner_id:string;batch_id:string;group_by:string;filters:SalesFilters;q:string;metric:string;compare:string[];grain:string}
export interface SalesAnalysisResult {kind:string;currency:string;rows:number;totals:Metrics;links:SalesLinkOption[];groups:{name:string;rows:number;metrics:Metrics}[];group_count:number;trend:{period:string;ad_rows:number;ad_days:number;metrics:Metrics;cohorts:Record<string,Metrics>}[];cohorts:string[];matches:Record<string,number>;excluded:Record<string,number>;warnings:string[];imports:SalesBatch[];period:{start:string;end:string}}
export interface SalesCheck {rows:number;duplicates:number;invalid:number;errors:{row:number;message:string}[];matches:Record<string,number>;totals:Metrics;selection:SalesSelection;sample:{row:number;data:Record<string,string>;attribution:Attribution}[]}
export interface SalesPeriodComparison {
  base:{name:string;sales:string;data:SalesAnalysisResult};
  peer:{name:string;sales:string;data:SalesAnalysisResult}|null;
  overlap:boolean;
  periods:{period:string;base:SalesAnalysisResult['trend'][number]|null;peer:SalesAnalysisResult['trend'][number]|null;comparable:boolean}[];
}
export async function salesRequest<T>(path:string,method='GET',body?:unknown):Promise<T>{
  const form=body instanceof FormData;
  const response=await apiFetch('/api/sales-analysis'+path,{method,cache:'no-store',headers:body&&!form?{'Content-Type':'application/json'}:undefined,body:body?(form?body:JSON.stringify(body)):undefined});
  const result=await response.json();
  if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'请求未完成，请检查日期、列映射和必填信息。');
  return result;
}
