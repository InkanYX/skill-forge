export const salesDimensionChains=[
  {title:'组织归属',keys:['department','team','group','sales']},
  {title:'账号与链接',keys:['account','marketplace','link_name','asin','seller_sku']},
  {title:'产品与规格',keys:['product_type','series','branch','spu','size']},
];

import type { SalesFilters } from './salesAnalysisApi';

export function selectedValues(value:string|string[]|undefined):string[]{return Array.isArray(value)?value:value?[value]:[];}

export function changeSalesDimension(filters:SalesFilters,key:string,value:string|string[]){
  const next={...filters};
  const chain=salesDimensionChains.find(c=>c.keys.includes(key));
  if(chain)for(const child of chain.keys.slice(chain.keys.indexOf(key)+1))delete next[child];
  if(selectedValues(value).length)next[key]=value;else delete next[key];
  return next;
}
