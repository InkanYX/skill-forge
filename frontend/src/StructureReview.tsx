import type {ImageRecord} from './imageTaskApi';

export default function StructureReview({item}:{item:ImageRecord}){
  if(!item.image_url)return null;
  const review=item.execution_result?.agent_review;
  const structure=review?.checks.filter(check=>['structure','quantity','proportion'].includes(check.item))||[];
  const state=structure.some(check=>check.status==='rework')?'rework':['structure','quantity','proportion'].every(key=>structure.some(check=>check.item===key&&check.status==='passed'))&&review?.compared_reference?'passed':'uncertain';
  return <div role="status"><span className={`job-status job-${state==='passed'?'succeeded':state==='rework'?'failed':'unknown'}`}>{state==='passed'?'结构自动核验通过':state==='rework'?'结构需修改':'结构待核验'}</span><small>{review?.compared_reference_count!==undefined?`已对照 ${review.compared_reference_count} 张产品／结构参考`:'历史记录未保存实际核对数量'} · 生成完成不代表验收通过</small></div>;
}
