import test from 'node:test';
import assert from 'node:assert/strict';
import {addDays,inclusiveDays,previousWeek,suggestedImportPeriod,importPeriodError} from '../src/salesImportPeriod.ts';

test('default suggests the previous completed Monday-Sunday week across years',()=>{
 assert.deepEqual(previousWeek(new Date(2026,11,3)),{start:'2026-11-23',end:'2026-11-29',period_mode:'week'});
 assert.deepEqual(previousWeek(new Date(2027,0,4)),{start:'2026-12-28',end:'2027-01-03',period_mode:'week'});
 assert.deepEqual(previousWeek(new Date(2026,10,29)),{start:'2026-11-16',end:'2026-11-22',period_mode:'week'});
});
test('keep filename ranges exactly; non-week periods select custom instead of truncating',()=>{
 assert.deepEqual(suggestedImportPeriod({start:'2026-11-01',end:'2026-11-30'}),{start:'2026-11-01',end:'2026-11-30',period_mode:'custom'});
 assert.equal(suggestedImportPeriod({start:'2026-11-01',end:'2026-11-07'}).period_mode,'week');
 assert.equal(suggestedImportPeriod({start:'2026-11-01',end:'2026-11-01'}).period_mode,'custom');
 assert.deepEqual(suggestedImportPeriod({},new Date(2026,11,3)),previousWeek(new Date(2026,11,3)));
});
test('inclusive days and weekly arithmetic handle leap days and validation',()=>{
 assert.equal(addDays('2028-02-26',6),'2028-03-03');
 assert.equal(inclusiveDays('2028-02-01','2028-02-29'),29);
 assert.equal(importPeriodError('2026-11-01','2026-11-30','custom'),'');
 assert.equal(importPeriodError('2026-11-01','2026-11-01','custom'),'');
 assert.ok(importPeriodError('2026-11-30','2026-11-01','custom'));
 assert.ok(importPeriodError('2026-02-30','2026-03-01','custom'));
 assert.ok(importPeriodError('','','week'));
 assert.ok(importPeriodError('2026-11-01','2026-11-30','week'));
 assert.equal(importPeriodError('2026-11-01','2026-11-07','week'),'');
});
