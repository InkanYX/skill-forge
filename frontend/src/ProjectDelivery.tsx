import { createRequestId } from './requestId';
import { useEffect, useRef, useState } from 'react';
import { projectRequest, type Project } from './creationProjectApi';
import { formatTaskTime } from './imageTaskApi';
import {isEcomSingle} from './projectProgress.mjs';
import type { WorkflowCase } from './workflowCaseApi';
import './image-export.css';

export default function ProjectDelivery({project,model}:{project:Project;model:string}) {
  const [batch,setBatch]=useState(''); const [busy,setBusy]=useState('');
  const [error,setError]=useState(''); const [mobile,setMobile]=useState<Project>();
  const [archived,setArchived]=useState<WorkflowCase>();
  const [title,setTitle]=useState(project.title+' · 完整案例'); const [summary,setSummary]=useState('');
  const [saving,setSaving]=useState(false); const [confirmMobile,setConfirmMobile]=useState(false);
  const [selection,setSelection]=useState<{scope:string;excluded:string[]}>({scope:'',excluded:[]});
  const ids=useRef<Record<string,string>>({});
  const desktop=project.batches.filter(b=>b.job_ids.length&&b.job_ids.every(id=>{
    const job=project.images.find(i=>i.id===id);return job?.status==='succeeded'&&job.size==='1464x600';
  }));
  const phone=project.batches.filter(b=>b.job_ids.length&&b.job_ids.every(id=>{
    const job=project.images.find(i=>i.id===id);return job?.status==='succeeded'&&['600x450','900x675','1200x900'].includes(job.size);
  }));
  const mobileSizes=['600x450','900x675','1200x900'];
  const plannedShots=project.documents.brief?.content.shots||[];
  const toDesktop=!!project.mobile_source||project.settings.learning?.device==='mobile'||(!desktop.length&&(phone.length>0||plannedShots.length>0&&plannedShots.every(shot=>mobileSizes.includes(shot.size))));
  const target=toDesktop?'desktop':'mobile'; const targetLabel=toDesktop?'电脑版':'手机版';
  const sourceLabel=toDesktop?'手机':'桌面'; const versions=toDesktop?phone:desktop;
  const selected=versions.find(b=>b.execution_id===batch)||versions.at(-1);
  const scope=project.id+':'+target+':'+selected?.execution_id;
  const excluded=selection.scope===scope?selection.excluded:[];
  const pickedIds=selected?.job_ids.filter(id=>!excluded.includes(id))||[];
  const [sourcePreviews,setSourcePreviews]=useState<{scope:string;items:{original_id:string;preview_url:string}[]}>({scope:'',items:[]});
  useEffect(()=>{if(!selected)return;let active=true;projectRequest<{items:{original_id:string;preview_url:string}[]}>('/'+project.id+'/recolor-source?batch_id='+encodeURIComponent(selected.execution_id)).then(value=>{if(active)setSourcePreviews({scope,items:value.items});}).catch(()=>{/* Original previews remain available; conversion resolves final edits on the server. */});return()=>{active=false;};},[project.id,project.revision,selected?.execution_id,scope]);
  function chooseImage(id:string,checked:boolean){setConfirmMobile(false);setSelection({scope,excluded:checked?excluded.filter(value=>value!==id):[...new Set([...excluded,id])]});}
  const isAPlus=!isEcomSingle(project)&&(project.settings.learning?.image_type==='a_plus'||project.settings.learning?.image_type!=='listing'&&(desktop.length>0||/a\s*\+|premium\s*a|ebc/i.test(project.settings.goal||'')));
  const archiveReason=project.can_edit===false?'只有项目作者可以打包案例。':project.busy||project.images.some(i=>['queued','running'].includes(i.status))?'图片或流程仍在执行，完成后即可打包。':!project.images.some(i=>i.status==='succeeded')?'至少成功生成一张图片后可打包案例。':'';
  const canArchive=!archiveReason;
  const locked=!!busy||project.busy||project.can_edit===false;
  async function convert(){
    if(!selected||!pickedIds.length)return;
    const key=target+':'+selected.execution_id+':'+pickedIds.join(',');ids.current[key]??=createRequestId();
    setBusy('mobile');setError('');
    try {
      const mobileProject=await projectRequest<Project>('/'+project.id+'/'+target,'POST',{
        revision:project.revision,request_id:ids.current[key],batch_id:selected.execution_id,image_model:model,job_ids:pickedIds,
      },AbortSignal.timeout(120000));setMobile(mobileProject);setConfirmMobile(false);
      window.location.hash='#/studio?project='+mobileProject.id;
    }catch(err){setError(err instanceof Error?err.message:targetLabel+'提交失败。');}
    finally{setBusy('');}
  }
  async function archive(){
    ids.current.case??=createRequestId();setBusy('case');setError('');
    try {
      const saved=await projectRequest<WorkflowCase>('/'+project.id+'/cases','POST',{
        revision:project.revision,request_id:ids.current.case,title,summary,
      },AbortSignal.timeout(120000));setArchived(saved);setSaving(false);
      window.location.hash='#/showcases?case='+saved.id;
    }catch(err){setError(err instanceof Error?err.message:'案例归档失败。');}
    finally{setBusy('');}
  }
  return <section className="guided-card project-delivery" id="project-delivery" tabIndex={-1}><header><div><small>完成之后</small><h3>{isAPlus?'多端适配与案例交付':'案例交付'}</h3></div><a href="#/showcases">浏览完整案例</a></header>
    {error&&<p className="feedback feedback-error" role="alert">{error}</p>}
    {project.recolor_source&&<p>当前为独立换色套图 · {project.recolor_source.color_name}。{project.recolor_source.project_id?<a href={'#/studio?project='+project.recolor_source.project_id}>查看来源套图</a>:<span>底图来自自行上传，原件保存在本方案资料中。</span>}</p>}
    {project.mobile_source&&<p>当前为独立手机版方案。<a href={'#/studio?project='+project.mobile_source.project_id}>查看桌面原版</a></p>}
    {project.desktop_source&&<p>当前为独立电脑版方案。<a href={'#/studio?project='+project.desktop_source.project_id}>查看手机原版</a></p>}
    {isAPlus&&<div className="delivery-option"><div><h4>图片转为{targetLabel}</h4><p>选定一版已完成的{sourceLabel}端 A+，默认全选，也可只选择需要适配的图片。逐张以原图和产品资料为参考独立重排，目标{toDesktop?'1464×600（横版）':'1200×900（4:3）'}，保存为独立方案，保留原版。会产生新的图片调用费用。</p></div>
      <small>使用所选版本各图位最新成功且未删除的修改图；修改失败或仍在生成时保留上一张成功图。</small>
      {!!versions.length&&<label>{sourceLabel}来源版本<select value={selected?.execution_id||''} disabled={locked} onChange={e=>{setBatch(e.target.value);setConfirmMobile(false);setMobile(undefined);}}>{[...versions].reverse().map(b=><option key={b.execution_id} value={b.execution_id}>第 {b.version_number||project.batches.indexOf(b)+1} 版 · {b.job_ids.length} 张 · {formatTaskTime(b.created_at)}</option>)}</select></label>}
      {!versions.length&&<small>{sourceLabel}端 A+ 版本全部生成成功后可使用{toDesktop?'（支持600×450、900×675、1200×900）':''}。</small>}
      {selected&&<div className="delivery-image-picker"><div className="delivery-pick-heading"><strong>选择适配图片 <span className="image-export-count">已选 <b>{pickedIds.length}</b> / {selected.job_ids.length} 张</span></strong><div className="image-export-selection"><button type="button" disabled={locked} onClick={()=>{setSelection({scope,excluded:[]});setConfirmMobile(false);}}>全选图片</button><span aria-hidden="true"/><button type="button" disabled={locked} onClick={()=>{setSelection({scope,excluded:selected.job_ids});setConfirmMobile(false);}}>清空选择</button></div></div><div className="delivery-pick-grid">{selected.job_ids.map((id,index)=>{const image=project.images.find(item=>item.id===id);const preview=sourcePreviews.scope===scope?sourcePreviews.items.find(item=>item.original_id===id)?.preview_url:undefined;return <label key={id} className={'delivery-pick-card'+(!excluded.includes(id)?' is-picked':'')}><input type="checkbox" aria-label={`适配第 ${index+1} 张图片`} checked={!excluded.includes(id)} disabled={locked} onChange={event=>chooseImage(id,event.target.checked)}/><img src={preview||image?.preview_url||image?.image_url||'/api/image-jobs/'+id+'/image'} alt={image?.shot_name||`图片 ${index+1}`} loading="lazy"/><span><i aria-hidden="true">{!excluded.includes(id)?'✓':''}</i>{image?.shot_name||`图片 ${index+1}`}</span></label>;})}</div></div>}
      {mobile?<p className="feedback feedback-success">{targetLabel}任务已提交。<a href={'#/studio?project='+mobile.id}>查看{targetLabel}进度</a></p>:confirmMobile?<div className="guided-actions"><span>使用当前配置的服务商和模型，将所选 {pickedIds.length} 张参考图重排为{targetLabel}？</span><button type="button" className="button-primary" disabled={locked||!pickedIds.length||!model} onClick={()=>void convert()}>{busy==='mobile'?'正在提交…':'确认制作'+targetLabel}</button><button type="button" className="button-secondary" disabled={!!busy} onClick={()=>setConfirmMobile(false)}>取消</button></div>:<button type="button" className="button-primary" disabled={locked||!pickedIds.length||!model} onClick={()=>setConfirmMobile(true)}>一键制作{targetLabel}{selected?`（${pickedIds.length} 张）`:''}</button>}
    </div>}
    <div className="delivery-option"><div><h4>归档为完整案例</h4><p>保存原始PDF与图片资料、卖点分析、每版图需和提示词、生成结果、质检与反馈、技能版本和过程记录，包含已完成的关联桌面及手机版。后续选用案例方法，为新产品重新策划。</p></div>
      {archiveReason&&<p role="status">{archiveReason}</p>}
      {project.images.some(i=>i.status==='unknown')&&<p>历史记录中有结果待确认的调用，将按原状态归档；打包不会重试生图。</p>}
      {archived?<p className="feedback feedback-success">案例已保存。<a href={'#/showcases?case='+archived.id}>展示与复用</a> · <a href={'/api/workflow-cases/'+archived.id+'/download'}>下载完整案例ZIP</a></p>:saving?<div className="guided-form-grid"><label>案例名称<input value={title} maxLength={160} onChange={e=>setTitle(e.target.value)} disabled={!!busy}/></label><label>可复用经验与适用范围<textarea value={summary} maxLength={8000} rows={4} placeholder="哪些构图有效？哪些错误已纠正？适用于什么产品与场景？这些内容会作为后续选用案例的参考。" onChange={e=>setSummary(e.target.value)} disabled={!!busy}/></label><div className="guided-actions"><button type="button" className="button-primary" disabled={locked||!canArchive||!title.trim()} onClick={()=>void archive()}>{busy==='case'?'正在归档…':'保存完整案例'}</button><button type="button" className="button-secondary" disabled={!!busy} onClick={()=>setSaving(false)}>取消</button></div></div>:<button type="button" className="button-secondary" disabled={locked||!canArchive} onClick={()=>setSaving(true)}>将整个流程打包为案例</button>}
    </div>
  </section>;
}
