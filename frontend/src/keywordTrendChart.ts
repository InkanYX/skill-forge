export const positions = [
  {key:'or',label:'自然位',color:'#326a52'}, {key:'sp',label:'SP 商品推广',color:'#c58a35'},
  {key:'sb',label:'SB 品牌推广',color:'#617ead'}, {key:'sbv',label:'品牌视频',color:'#aa6384'},
  {key:'oor',label:'自然推荐位',color:'#799646'}, {key:'sor',label:'广告推荐位',color:'#977254'},
] as const;
export interface Position {displayPosition:string;page:number|null;pageRank?:number;totalRank?:number}
export interface RankDay {date:string;displayPositions:Position[]}
export function positive(value:unknown):value is number {return typeof value==='number'&&Number.isSafeInteger(value)&&value>0;}
export function sourcePosition(value:Position) {
  return positive(value.page)&&positive(value.pageRank)?`P${value.page}-${value.pageRank}`:'页内位置未提供';
}
export function dateDays(start:string,end:string):string[] {
  const first=Date.parse(start+'T00:00:00Z'),last=Date.parse(end+'T00:00:00Z');
  if(!Number.isFinite(first)||!Number.isFinite(last)||last<first||last-first>92*86400000)return [];
  const result:string[]=[];for(let stamp=first;stamp<=last;stamp+=86400000)result.push(new Date(stamp).toISOString().slice(0,10));return result;
}
export function rankSegments(days:string[],rows:RankDay[],key:string) {
  const data=new Map(rows.map(row=>[row.date,row.displayPositions]));
  const segments:{date:string;rank:number;position:Position}[][]=[];let segment:{date:string;rank:number;position:Position}[]=[];
  for(const day of days){
    const p=data.get(day)?.find(v=>v.displayPosition===key&&positive(v.totalRank));
    if(p){segment.push({date:day,rank:p.totalRank!,position:p});}
    else if(segment.length){segments.push(segment);segment=[];}
  }
  if(segment.length)segments.push(segment);return segments;
}
