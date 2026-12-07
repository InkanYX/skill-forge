import test from 'node:test';
import assert from 'node:assert/strict';
import {comparePeriodMetric,comparisonFilters} from '../src/salesPeriodMetrics.ts';

test('higher sales/conversion wins, lower ACOS and promotion ratio wins',()=>{
  assert.equal(comparePeriodMetric('sales',200,100,true).status,'better');
  assert.equal(comparePeriodMetric('unit_session_rate',.1,.2,true).status,'worse');
  assert.equal(comparePeriodMetric('acos',.1,.2,true).status,'better');
  assert.equal(comparePeriodMetric('promotion_ratio',.2,.1,true).status,'worse');
  assert.equal(comparePeriodMetric('cpc',.2,.1,true).status,'worse');
  assert.equal(comparePeriodMetric('ctr',.2,.1,true).status,'better');
  assert.equal(comparePeriodMetric('sessions',200,100,true).status,'neutral');
  assert.equal(comparePeriodMetric('spend',20,10,true).status,'neutral');
});
test('never invent zero data, compare different periods or divide by a zero baseline',()=>{
  assert.equal(comparePeriodMetric('sales',100,null,true),null);
  assert.equal(comparePeriodMetric('sales',100,undefined,true),null);
  assert.equal(comparePeriodMetric('sales',100,200,false),null);
  assert.equal(comparePeriodMetric('sales',Infinity,200,true),null);
  assert.equal(comparePeriodMetric('sales',0,0,true).status,'tie');
  assert.equal(comparePeriodMetric('sales',100,0,true).detail,'比对方高 100');
  assert.equal(comparePeriodMetric('unit_session_rate',.2,.15,true).detail,'比对方高 5 个百分点');
});
test('common comparison filters preserve site, with products and links selected independently',()=>{
  assert.deepEqual(comparisonFilters({spu:['SPC1','SPC2'],size:'3x6',marketplace:['US','CA'],department:'销售143部',sales:'甲',account:'AM01',asin:'B001',q:'x'}),{marketplace:['US','CA']});
});
