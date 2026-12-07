export function dateDays(start:string,end:string):string[] {
 const first=Date.parse(start+'T00:00:00Z'),last=Date.parse(end+'T00:00:00Z');
 if(!Number.isFinite(first)||!Number.isFinite(last)||last<first||last-first>92*86400000)return [];
 const result:string[]=[];for(let stamp=first;stamp<=last;stamp+=86400000)result.push(new Date(stamp).toISOString().slice(0,10));return result;
}
export interface Prices {display:string;origin:string;strikethrough:string;deal:string;prime:string;coupon:string[];promotion:string[];subscribe:string[];other:string[]}
export interface AsinDay {date:string;priceDistribution?:Prices;values?:{categoryId:string;rank:number|null}[];added?:{campaignId:string;campaignName:string;campaignType:string}[];previous?:{title:string;image:{url:string}}|null;current?:{title:string;image:{url:string}}|null}
export interface AsinEvent {date:string;type:'price'|'promo'|'ads'|'listing';label:string;details:string[];row:AsinDay}
// Parse only an unambiguous single price. Never turn a discount or price range into a price.
export function priceNumber(raw:string|undefined,country:string):number|null {
 if(!raw||/[%–—]|\d\s*-\s*\d/.test(raw))return null;
 let value=raw.trim().replace(/^(?:US\$|CA\$|AU\$|R\$|USD|CAD|AUD|EUR|GBP|JPY|MXN|BRL|[$€£¥￥])\s*/i,'').replace(/\s*(?:USD|CAD|AUD|EUR|GBP|JPY|MXN|BRL)$/i,'').trim();
 const decimalComma=['DE','FR','IT','ES','BR'].includes(country);
 if(decimalComma){if(!/^(?:\d{1,3}(?:[.\s]\d{3})+|\d+)(?:,\d{1,2})?$/.test(value))return null;value=value.replace(/[.\s]/g,'').replace(',','.');}
 else {if(!/^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?$/.test(value))return null;value=value.replace(/,/g,'');}
 const number=Number(value);return Number.isFinite(number)&&number>=0?number:null;
}
export function valueSegments(days:string[],value:(day:string)=>number|null|undefined){
 const result:{date:string;value:number}[][]=[];let part:{date:string;value:number}[]=[];
 for(const date of days){const v=value(date);if(v!=null&&Number.isFinite(v))part.push({date,value:v});else if(part.length){result.push(part);part=[];}}
 if(part.length)result.push(part);return result;
}
export function asinEvents(info:AsinDay[],ads:AsinDay[],listing:AsinDay[]):AsinEvent[]{
 const events:AsinEvent[]=[];const sorted=[...info].sort((a,b)=>a.date.localeCompare(b.date));
 sorted.forEach((row,i)=>{const p=row.priceDistribution;if(!p)return;const previous=sorted[i-1];const adjacent=previous&&Date.parse(row.date)-Date.parse(previous.date)===86400000;const old=adjacent?previous.priceDistribution:undefined;
  if(old?.display&&p.display&&old.display!==p.display)events.push({date:row.date,type:'price',label:'展示价变化',details:[old.display+' → '+p.display],row});
  const offers=(v:Prices)=>[...v.coupon.map(x=>'优惠券 '+x),...v.promotion.map(x=>'促销 '+x),...v.subscribe.map(x=>'订阅 '+x),...v.other,...(v.deal?['Deal '+v.deal]:[]),...(v.prime?['Prime '+v.prime]:[])];
  const current=offers(p);if(current.length)events.push({date:row.date,type:'promo',label:old&&JSON.stringify(offers(old))!==JSON.stringify(current)?'优惠信息变化':'观测到优惠活动',details:current,row});
 });
 for(const row of ads)if(row.added?.length)events.push({date:row.date,type:'ads',label:'观测到新增广告',details:row.added.map(v=>`${v.campaignName||v.campaignId} · ${v.campaignType}`),row});
 for(const row of listing){const before=row.previous,after=row.current;if(!before||!after)continue;const details=[];if(before.image.url!==after.image.url)details.push('主图变更');if(before.title!==after.title)details.push('标题：'+before.title+' → '+after.title);if(details.length)events.push({date:row.date,type:'listing',label:details.includes('主图变更')?'主图变更':'标题变更',details,row});}
 return events.sort((a,b)=>b.date.localeCompare(a.date));
}
