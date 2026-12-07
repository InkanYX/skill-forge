import test from 'node:test';
import assert from 'node:assert/strict';
import {priceNumber,valueSegments,asinEvents,dateDays} from '../src/asinTrendChart.ts';
const prices=(values={})=>({display:'$29.99',origin:'',strikethrough:'',deal:'',prime:'',coupon:[],promotion:[],subscribe:[],other:[],...values});
test('price parsing respects country decimal separators and refuses discounts and ranges',()=>{
 assert.equal(priceNumber('$1,299.99','US'),1299.99);assert.equal(priceNumber('1.299,99 €','DE'),null);
 assert.equal(priceNumber('€1.299,99','DE'),1299.99);assert.equal(priceNumber('29,99','DE'),29.99);
 for(const raw of ['10% off','$20-$30','from $20','unknown',''])assert.equal(priceNumber(raw,'US'),null);
});
test('price and BSR gaps remain disconnected; selected categories stay separate',()=>{
 const days=dateDays('2026-11-20','2026-11-22');
 assert.deepEqual(valueSegments(days,d=>d==='2026-11-21'?null:25).map(v=>v.length),[1,1]);
 const row={date:days[0],values:[{categoryId:'a',rank:25},{categoryId:'b',rank:200}]};
 assert.equal(valueSegments(days,d=>d===row.date?row.values.find(v=>v.categoryId==='b').rank:null)[0][0].value,200);
});
test('same day actions combine without inventing a promotion start or end across gaps',()=>{
 const info=[{date:'2026-11-20',priceDistribution:prices({coupon:['10%']})},{date:'2026-11-22',priceDistribution:prices({display:'$19.99'})},{date:'2026-11-23',priceDistribution:prices({display:'$18.99',deal:'$15.99'})}];
 const events=asinEvents(info,[{date:'2026-11-23',added:[{campaignId:'1',campaignName:'SP',campaignType:'SP'}]}],[{date:'2026-11-23',previous:{title:'old',image:{url:'same'}},current:{title:'new',image:{url:'same'}}}]);
 assert.equal(events.filter(e=>e.date==='2026-11-23').length,4);
 assert.equal(events.find(e=>e.type==='listing').label,'标题变更');assert(!events.some(e=>e.date==='2026-11-22'));
 assert(!events.some(e=>/开始|结束/.test(e.label)));
});
