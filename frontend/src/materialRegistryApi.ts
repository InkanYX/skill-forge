import { apiFetch } from './apiFetch';

export interface MaterialRow {id:string;kind:string;data:Record<string,string>;active:boolean;deleted:boolean;revision:number;updated_at:string;source:{filename?:string;sheet?:string;row?:number;import_id?:string;raw?:{column:number;header:string;value:string}[]};product_match?:string;dimensions?:Record<string,string[]>;product_relations?:{product:MaterialRow|null;via:string;component_sku:string;bundle_id:string;bundle_source?:MaterialRow['source']}[]}
export interface MaterialField {key:string;label:string;required:boolean}
export interface MaterialSchema {kinds:Record<string,{label:string;fields:MaterialField[]}>;can_edit:boolean;can_create:boolean;can_import:boolean}
export interface ImportSheet {name:string;headers:string[];count:number;kind:string;mapping:Record<string,number>;mappings?:Record<string,Record<string,number>>;sample:string[][]}
export interface ImportPreview {id:string;filename:string;department:string;already_imported:boolean;sheets:ImportSheet[]}
export interface ImportReport {inserted:number;enriched:number;duplicates:number;invalid:number;errors:{sheet:string;row:number;message:string}[];updated?:number;skipped?:number;mode?:string}
export interface ImportBatch {id:string;filename:string;actor:string;status:string;created_at:string;report:Partial<ImportReport>}
export interface CorrectionRow {key:string;sheet:string;row:number;kind:string;status:'ready'|'invalid'|'unchanged';message:string;record_id?:string;before?:Record<string,string>;after?:Record<string,string>;changes:{field:string;before:string;after:string}[]}
export interface CorrectionCheck {items:CorrectionRow[];counts:Record<string,number>;token:string}
export interface CorrectionReport {updated:number;skipped:number;invalid:number;mode:string}
export async function downloadCorrectionTable(params:URLSearchParams){
  const response=await apiFetch('/api/material-registry/corrections/export?'+params,{cache:'no-store'});
  if(!response.ok){const data=await response.json();throw new Error(typeof data.detail==='string'?data.detail:'更正表导出失败。');}
  const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=(params.get('kind')||'links')+'-更正表.xlsx';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
export async function registryRequest<T>(path:string,method='GET',body?:unknown):Promise<T>{
  const form=body instanceof FormData;
  const response=await apiFetch('/api/material-registry'+path,{method,cache:'no-store',headers:body&&!form?{'Content-Type':'application/json'}:undefined,body:body?(form?body:JSON.stringify(body)):undefined});
  const result=await response.json();
  if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'请求未完成，请检查必填字段或刷新后重试。');
  return result;
}
