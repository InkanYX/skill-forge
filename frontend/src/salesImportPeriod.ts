export type PeriodMode='week'|'custom';
const dayMs=86400000;
function parseDay(value:string):Date|null{
  if(!/^\d{4}-\d{2}-\d{2}$/.test(value))return null;
  const day=new Date(value+'T00:00:00Z');
  return Number.isFinite(day.getTime())&&day.toISOString().slice(0,10)===value?day:null;
}
export function addDays(value:string,days:number):string{
  const day=parseDay(value);if(!day)return '';
  day.setUTCDate(day.getUTCDate()+days);
  return day.toISOString().slice(0,10);
}
export function inclusiveDays(start:string,end:string):number{
  const a=parseDay(start),b=parseDay(end);
  return a&&b?Math.round((b.getTime()-a.getTime())/dayMs)+1:0;
}
export function previousWeek(now=new Date()){
  const localDay=new Date(Date.UTC(now.getFullYear(),now.getMonth(),now.getDate()));
  const monday=new Date(localDay);monday.setUTCDate(monday.getUTCDate()-(monday.getUTCDay()+6)%7-7);
  const start=monday.toISOString().slice(0,10);
  return {start,end:addDays(start,6),period_mode:'week' as PeriodMode};
}
export function suggestedImportPeriod(suggested:Record<string,string>,now=new Date()){
  const days=inclusiveDays(suggested.start||'',suggested.end||'');
  if(days>0)return {start:suggested.start,end:suggested.end,period_mode:(days===7?'week':'custom') as PeriodMode};
  return previousWeek(now);
}
export function importPeriodError(start:string,end:string,mode:PeriodMode):string{
  if(!parseDay(start)||!parseDay(end))return '请填写有效的统计开始和结束日期。';
  const days=inclusiveDays(start,end);
  if(days<1)return '统计开始日期不能晚于结束日期。';
  if(mode==='week'&&days!==7)return '按周上传需连续 7 天，请调整开始日期或改用自定义范围。';
  return '';
}
