import test from 'node:test';
import assert from 'node:assert/strict';
import {isEcomSingle, planningDestination, projectDestination} from '../src/projectProgress.mjs';
import {creationLocation} from '../src/resumeCreation.ts';

const single={id:'one',kind:'plan',skill:{mode:'isolated',workflow:'ecom-details-image',options:{scope:'single'}}};
test('single image records always return to their own workflow and persisted stage',()=>{
  assert.equal(isEcomSingle(single),true);
  for(const stage of ['brief','prompts','images'])assert.equal(projectDestination({...single,stage}),`#/ecom-single?project=one&stage=${stage}`);
  assert.equal(planningDestination(single,'prompts'),'#/ecom-single?project=one&stage=prompts');
  assert.equal(projectDestination({...single,stage:'brief',documents:{brief:{confirmed_at:'today'}}}),'#/ecom-single?project=one&stage=prompts');
  assert.equal(projectDestination({...single,documents:{prompts:{confirmed_at:'today'}}}),'#/ecom-single?project=one&stage=images');
});
test('legacy ecom series and ordinary listing routes keep their original behavior',()=>{
  const series={...single,skill:{...single.skill,options:{output:'listing'}}};
  assert.equal(isEcomSingle(series),false);
  assert.equal(projectDestination(series),'#/planning?project=one&stage=brief');
  assert.equal(planningDestination(series,'images'),'#/studio?project=one');
});
test('resume preserves each single design stage and rejects empty records',()=>{
  for(const stage of ['brief','prompts','images'])assert.equal(creationLocation(`#/ecom-single?project=one&stage=${stage}`).route,`#/ecom-single?project=one&stage=${stage}`);
  assert.equal(creationLocation('#/ecom-single?new=1'),null);
});
