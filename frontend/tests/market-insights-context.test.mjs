import test from 'node:test';
import assert from 'node:assert/strict';
import { matchingSearch, queryMonth } from '../src/marketInsightContext.ts';

test('search results follow provider, keyword and Xiyou month', () => {
  const queries = [
    {id:'new',status:'succeeded',section:'search',provider:'xiyou',arguments:{query:'shelter',cycleFilter:{startDate:'2026-11-01'}}},
    {id:'old',status:'succeeded',section:'search',provider:'xiyou',arguments:{query:'shelter',cycleFilter:{startDate:'2026-10-01'}}},
    {id:'ss',status:'succeeded',section:'search',provider:'sellersprite',arguments:{keyword:'carports'}},
  ];
  assert.equal(matchingSearch(queries,'xiyou','shelter','2026-10').id,'old');
  assert.equal(matchingSearch(queries,'sellersprite',' carports ','2026-10').id,'ss');
  assert.equal(matchingSearch(queries,'sellersprite','shelter',''),undefined);
  assert.equal(matchingSearch(queries,'xiyou','shelter','2026-09'),undefined);
});

test('saved queries restore exact requested month instead of guessing current date',()=>{
  assert.equal(queryMonth({provider:'sellersprite',arguments:{currentMonth:202610}}),'2026-10');
  assert.equal(queryMonth({provider:'sellersprite',arguments:{dataMonth:'202611'}}),'2026-11');
  assert.equal(queryMonth({provider:'sellersprite',arguments:{dataRange:'LAST_24_MONTHS'}}),'');
});
