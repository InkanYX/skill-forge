import {useEffect, useState} from 'react';
import {projectRequest, type Project, type DocumentContent, type EcomShotTemplate} from './creationProjectApi';

interface Template {id:string;name:string;variants:{id:string;description:string}[]}

export default function EcomSeriesTemplates({project,content,disabled,onChange,onApply}:{project:Project;content:DocumentContent;disabled:boolean;onChange:(value:DocumentContent)=>void;onApply:()=>void}){
  const [templates,setTemplates]=useState<Template[]>([]);const [error,setError]=useState('');const [attempt,setAttempt]=useState(0);
  const enabled=project.skill.workflow==='ecom-details-image'&&(project.skill.options as Record<string,string>)?.scope!=='single';
  useEffect(()=>{if(!enabled)return;let alive=true;projectRequest<{id:string;templates?:Template[]}[]>('/workflows').then(values=>{if(alive){setTemplates(values.find(item=>item.id==='ecom-details-image')?.templates||[]);setError('');}}).catch(err=>{if(alive)setError(err.message);});return()=>{alive=false;};},[enabled,attempt]);
  if(!enabled)return null;
  const options=project.skill.options as Record<string,string>;
  const pending=content.shots?.filter(shot=>shot.ecom_template?.needs_design).length||0;
  function change(index:number,patch:Partial<EcomShotTemplate>){
    onChange({...content,shots:content.shots?.map((shot,i)=>i===index?{...shot,ecom_template:{template:options.template==='auto'?'02-lifestyle-scene':options.template,variant:options.variant||'',source:'manual',reason:'',...shot.ecom_template,...patch,needs_design:true}}:shot)});
  }
  return <section className="ecom-series-templates" aria-label="逐张模板与风格">
    <header><div><span className="image-workflow-kicker">EACH IMAGE HAS A PURPOSE</span><h4>逐张模板与风格</h4><p>AI 推荐会说明选择理由。改选后先应用模板，让文本模型更新相应的构图与排版；其他图片保留。</p></div><span>{content.shots?.length} 张 · {pending?`${pending} 张待应用`:'可逐张调整'}</span></header>
    {error&&<p role="alert">{error}<button type="button" onClick={()=>setAttempt(v=>v+1)}>重新读取模板</button></p>}
    {content.shots?.map((shot,index)=>{const value=shot.ecom_template;const template=templates.find(item=>item.id===(value?.template||options.template));return <details key={shot.id} open={value?.needs_design||undefined} className="ecom-template-choice"><summary><span>{String(index+1).padStart(2,'0')} / {shot.name}</span><small>{value?.needs_design?'待应用 · ':value?.source==='manual'?'手动指定 · ':'AI 推荐 · '}{template?.name||'待选择'}{value?.variant?' · '+value.variant:''}</small></summary>
      <div className="guided-form-grid"><label>本张模板<select aria-label={shot.name+'的模板'} disabled={disabled||!templates.length} value={value?.source==='auto'&&value.needs_design?'auto':value?.template||options.template} onChange={e=>e.target.value==='auto'?change(index,{source:'auto',reason:'按本张功能和目标重新推荐模板。'}):change(index,{template:e.target.value,variant:'',source:'manual',reason:'用户手动指定模板，等待按模板完善设计。'})}><option value="auto">让 AI 按本张目的重新选择</option>{templates.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label>本张变体<select aria-label={shot.name+'的变体'} disabled={disabled||!template||value?.source==='auto'&&value.needs_design} value={value?.variant??options.variant??''} onChange={e=>change(index,{variant:e.target.value,source:'manual',reason:'用户手动指定变体，等待按变体完善设计。'})}><option value="">模板默认</option>{template?.variants.map(item=><option key={item.id} value={item.id}>{item.description}</option>)}</select></label></div>
      <p className="ecom-template-reason">{value?.reason||'沿用创建方案时的默认模板，支持在此为本张单独选择。'}</p>
    </details>;})}
    {!!pending&&<div className="stage-actions"><span>{pending} 张已改选，应用并核对新设计后才能确认图需。</span><button type="button" className="button-primary" disabled={disabled} onClick={onApply}>应用模板并更新设计</button></div>}
  </section>;
}
