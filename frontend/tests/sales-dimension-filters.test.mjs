import test from 'node:test';
import assert from 'node:assert/strict';
import {changeSalesDimension,selectedValues} from '../src/salesDimensionFilters.ts';

test('changing SPU clears size, preserves product ancestors and organization filters',()=>{
 const before={product_type:'车棚',series:'铁皮',spu:'SPC01',size:'3x6',sales:'甲'};
 assert.deepEqual(changeSalesDimension(before,'spu','SPC02'),{product_type:'车棚',series:'铁皮',spu:'SPC02',sales:'甲'});
 assert.equal(before.size,'3x6');
});

test('multi-valued parents clear descendants and preserve unrelated selections',()=>{
 const before={sales:['甲','乙'],spu:['SPC01'],size:['3x6'],product_type:['车棚']};
 assert.deepEqual(changeSalesDimension(before,'spu',['SPC02','SPC03']),{sales:['甲','乙'],spu:['SPC02','SPC03'],product_type:['车棚']});
 assert.deepEqual(changeSalesDimension(before,'spu',[]),{sales:['甲','乙'],product_type:['车棚']});
 assert.deepEqual(selectedValues('SPC01'),['SPC01']);
 assert.deepEqual(selectedValues(undefined),[]);
});
test('clearing a parent resets descendants, changing size preserves SPU',()=>{
 const before={department:'143',team:'A',group:'1',sales:'甲',spu:'SPC01',size:'3x6'};
 assert.deepEqual(changeSalesDimension(before,'department',''),{spu:'SPC01',size:'3x6'});
 assert.deepEqual(changeSalesDimension(before,'size','3x9'),{...before,size:'3x9'});
 assert.deepEqual(changeSalesDimension({product_type:'车棚',series:'铁皮',branch:'A',spu:'01',size:'M'},'product_type','凉亭'),{product_type:'凉亭'});
});
