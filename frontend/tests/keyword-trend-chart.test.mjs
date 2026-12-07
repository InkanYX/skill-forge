import test from 'node:test';
import assert from 'node:assert/strict';
import {dateDays,rankSegments,sourcePosition} from '../src/keywordTrendChart.ts';

test('rank series keeps missing days and unobserved ranks as gaps',()=>{
 const days=dateDays('2026-11-25','2026-11-29');
 const row=(date,totalRank)=>({date,displayPositions:[{displayPosition:'or',totalRank,page:2,pageRank:3}]});
 const segments=rankSegments(days,[row(days[0],51),row(days[1],49),row(days[3],0),row(days[4],5)],'or');
 assert.deepEqual(segments.map(s=>s.map(p=>p.rank)),[[51,49],[5]]);
 assert.equal(sourcePosition(segments[0][0].position),'P2-3');
 assert.equal(sourcePosition({page:null,pageRank:3,totalRank:51}),'页内位置未提供');
 assert.deepEqual(rankSegments(days,[row(days[0],51)],'sp'),[]);
});

test('date axes include every date over a month boundary and reject oversized ranges',()=>{
 assert.deepEqual(dateDays('2026-11-30','2026-12-02'),['2026-11-30','2026-12-01','2026-12-02']);
 assert.deepEqual(dateDays('2026-12-02','2026-11-30'),[]);
 assert.deepEqual(dateDays('',''),[]);
 assert.deepEqual(dateDays('2026-01-01','2026-12-01'),[]);
});
