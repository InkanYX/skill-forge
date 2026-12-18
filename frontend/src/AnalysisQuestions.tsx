import {useEffect,useState} from 'react';
import type {Project} from './creationProjectApi';

export type AnswerInput={question_id:string;answer:string};

export default function AnalysisQuestions({project,locked,canApply,onDirty,onSave}:{project:Project;locked:boolean;canApply:boolean;onDirty:(value:boolean)=>void;onSave:(answers:AnswerInput[],apply:boolean)=>Promise<boolean>}){
  const view=project.analysis_questions;
  const items=view?.items||[];
  const signature=JSON.stringify(view);
  const [answers,setAnswers]=useState<Record<string,string>>({});
  const [expanded,setExpanded]=useState(true);
  useEffect(()=>{setAnswers(Object.fromEntries(items.map(item=>[item.id,item.answer])));},[project.id,signature]); // eslint-disable-line react-hooks/exhaustive-deps
  const active=items.filter(item=>item.active);
  const archived=items.filter(item=>!item.active);
  const dirty=active.some(item=>(answers[item.id]??item.answer)!==item.answer);
  const pending=active.filter(item=>(answers[item.id]??item.answer).trim()&&((answers[item.id]??item.answer)!==item.answer||item.status==='draft'));
  useEffect(()=>{onDirty(dirty);return()=>onDirty(false);},[dirty,onDirty]);
  if(!items.length)return null;
  const payload=()=>active.map(item=>({question_id:item.id,answer:answers[item.id]??item.answer}));
  return <section className="analysis-questions" aria-labelledby="analysis-questions-title">
    <header><div><p className="eyebrow">YOUR PRODUCT · YOUR ANSWERS</p><h4 id="analysis-questions-title">回答待确认问题</h4><p>补充你掌握的信息。AI 会据此更新事实与卖点，保留尚未解决的问题。</p></div><div className="analysis-question-toolbar"><span>{active.length} 项待确认</span><button type="button" className="button-secondary" aria-expanded={expanded} aria-controls={'analysis-question-body-'+project.id} onClick={()=>setExpanded(value=>!value)}>{expanded?'收起问题':'展开问题'}</button></div></header>
    <div id={'analysis-question-body-'+project.id} hidden={!expanded}>
    {project.busy&&<p className="research-scope-note" role="status">当前分析正在进行，完成后即可填写和提交回答。</p>}
    <fieldset disabled={locked}>
      {active.map((item,index)=><article className="analysis-question" key={item.id}>
        <div className="analysis-question-heading"><span>{String(index+1).padStart(2,'0')}</span><strong>{item.status==='needs_followup'?'仍需补充':item.status==='draft'?'已保存 · 待更新分析':'待回答'}</strong></div>
        <p className="analysis-question-text">{item.question}</p>
        {item.explanation&&<p className="research-warning">{item.explanation}</p>}
        <label>你的回答 · 问题 {index+1}<textarea rows={3} maxLength={4000} value={answers[item.id]??item.answer} onChange={event=>setAnswers(previous=>({...previous,[item.id]:event.target.value}))} placeholder="例如：本轮使用灰色侧帘；只宣传遮阳，不宣传抗风雪。暂时无法确认也可以直接说明。"/></label>
      </article>)}
      {!!active.length&&<div className="guided-actions"><button type="button" className="button-secondary" disabled={!dirty} onClick={()=>void onSave(payload(),false)}>保存回答</button><button type="button" className="button-primary" disabled={!canApply||!pending.length} onClick={()=>void onSave(payload(),true)}>根据回答更新卖点{pending.length?` · ${pending.length} 项`:''}</button><small>仅使用当前分析和回答，不重新读取附件或抓取评论。更新结果需再次确认。</small></div>}
    </fieldset>
    {!!archived.length&&<details className="analysis-question-history"><summary>查看回答记录 · {archived.length} 项</summary>{archived.map(item=><article className="analysis-question" key={item.id}><strong>{item.status==='resolved'?'已解决':'历史回答'}</strong><p className="analysis-question-text">{item.question}</p><p className="analysis-question-answer">{item.answer}</p>{item.explanation&&<small>{item.explanation}</small>}</article>)}</details>}
    </div>
  </section>;
}
