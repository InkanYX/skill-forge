import { createRequestId } from './requestId';
import { useEffect, useRef, useState } from 'react';
import { imageConfigRequest, type ImageConfiguration } from './imageConfigApi';
import { materialUrl, projectRequest, type Project } from './creationProjectApi';
import { useCreationProject } from './useCreationProject';
import { ProjectFeedback, ProjectLog } from './ProjectParts';
import TaskResultsPanel from './TaskResultsPanel';
import EvidencePages from './EvidencePages';
import ProjectDelivery from './ProjectDelivery';
import CreationFlow, { focusSection, WorkflowNext } from './CreationFlow';
import { PlanContext } from './ProductPlans';
import { productionProgress, unsubmittedShotIds, planningDestination, isEcomSingle } from './projectProgress.mjs';
import { WorkflowSummary, workflowSelection } from './ImageWorkflowPicker';

export default function ImageProduction({id}:{id:string}){
  const state=useCreationProject(id);const {project}=state;
  const [config,setConfig]=useState<ImageConfiguration|null>(null);const [model,setModel]=useState('');const modelTouched=useRef(false);
  const [picked,setPicked]=useState<string[]>([]);const submission=useRef<string|undefined>(undefined);
  const [anchorCandidate,setAnchorCandidate]=useState('');
  useEffect(()=>{let active=true;imageConfigRequest<ImageConfiguration|null>().then(value=>{if(active)setConfig(value);}).catch(err=>{if(active)state.setError(err.message);});return()=>{active=false;};},[]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{if(!config)return;const names=config.model_names;const preferred=[project?.settings.image_model,config.image_model_name].find(name=>!!name&&names.includes(name))||'';setModel(previous=>modelTouched.current?(previous&&names.includes(previous)?previous:preferred):preferred);},[project?.id,project?.settings.image_model,config]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{const entries=project?.documents.prompts?.content.prompts||[];setPicked(project?.style_anchor?unsubmittedShotIds(project):entries.length?[entries[0].shot_id]:[]);},[project?.documents.prompts?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const progress=project?productionProgress(project):null;
  const hasOutput=!!project&&(!!project.images.length||!!project.batches.length);
  const shots=project?.documents.prompts?.content.prompts||[];
  const modelParameters=config?.model_settings?.[model]?.request_parameters||(model===config?.model_name?config.request_parameters:{});
  const quality=modelParameters.quality||(model==='gpt-image-2.5-sunburst'?'high':'服务商默认');
  const outputFormat=modelParameters.output_format||(model==='gpt-image-2.5-sunburst'?'png':'服务商默认');
  const workflow=project?workflowSelection(project.skill):null;
  const availableAnchors=workflow?[]:project?.images.filter(item=>item.status==='succeeded'&&item.image_url)||[];
  async function approveAnchor(){
    if(!project||!anchorCandidate)return;
    const saved=await state.mutate(()=>projectRequest<Project>(`/${id}/style-anchor/${anchorCandidate}`,'POST',{revision:project.revision}),
      '样图已认可，原图需已保留为待优化草稿。');
    if(saved)window.location.hash=planningDestination(saved);
  }
  async function generate(){
    if(!project)return;const requestId=submission.current||createRequestId();submission.current=requestId;
    const value=await state.mutate(()=>projectRequest<Project>(`/${id}/generate`,'POST',{
      revision:project.revision,request_id:requestId,shot_ids:picked,image_model:model,
    }),'所选图片已提交，执行结果会显示在下方。');
    if(value){submission.current=undefined;window.requestAnimationFrame(()=>focusSection('production-results'));}
  }
  return <div className="guided-studio"><ProjectFeedback error={state.error} notice={state.notice} loading={state.loading} busy={state.busy} working={!!project?.busy} updatedAt={project?.updated_at} onRefresh={()=>void state.refresh()}/>{project&&<>
    <PlanContext project={project} current="生图与交付"/>
    <div className="production-source"><div><small>已载入策划内容</small><strong>{project.title}</strong>{project.source&&<span>产品：{project.source.title}</span>}</div><div className="guided-actions"><a href={planningDestination(project)}>返回修改策划</a><a href="#/studio">切换为直接生图</a></div></div>
    <CreationFlow project={project} current="images" onStep={()=>focusSection('production-results')}/>
    {workflowSelection(project.skill)&&<WorkflowSummary value={workflowSelection(project.skill)!}/>}
    {!project.documents.prompts?.confirmed_at&&<WorkflowNext title="先完成当前策划，再继续生图" description="已有图片会保留；完善图需，确认并编写新提示词后再回来。" label="继续当前策划" href={planningDestination(project,project.documents.brief?.confirmed_at?'prompts':'brief')}/>}
    {project.style_anchor&&project.documents.prompts?.confirmed_at&&<WorkflowNext title="提示词已确认，继续制作其余图片" description={'已默认选择 '+unsubmittedShotIds(project).length+' 张从未提交的图片。已有成图保留，失败图片请在原版本使用重试入口。'} label="查看本轮选图" onClick={()=>{const el=document.querySelector<HTMLDetailsElement>('.production-settings');if(el)el.open=true;focusSection('production-selection');}}/>}
    {!project.documents.prompts?.confirmed_at&&<p className="feedback feedback-warning">提示词尚未确认，请先在<a href={planningDestination(project)}>图片策划</a>完成确认。</p>}
    <details className="guided-card production-settings" open={!hasOutput}><summary><span>{hasOutput?'继续生成 / 调整选图':'开始这一轮图片制作'}</span><small>{picked.length} / {shots.length} 张已选</small></summary><div className="guided-form-grid"><label>图片模型<select disabled={state.locked} value={model} onChange={e=>{modelTouched.current=true;setModel(e.target.value);}}><option value="">选择已配置的图片模型</option>{config?.model_names.map(name=><option key={name}>{name}</option>)}</select></label><div className="production-skill-note"><strong>技能规范随策划沿用</strong><p>使用策划阶段已确认的提示词和参考图，不重复选择技能或改写提示词。</p></div></div>
      <div className="visual-production-contract"><strong>{isEcomSingle(project)?'制作这一张商品图':workflow?'按已确认的独立 Skill 方案制作':project.style_anchor?'按认可样图继续整套制作':'先验证一张，再扩展整套'}</strong><p>{isEcomSingle(project)?'使用本张已确认的完整提示词和实际参考图生成。需要调整设计时，可返回本张设计修改；生成后可重试或在原图上继续修改。':workflow?'默认选中首张，可全选或逐张生成。构图、画风、文字和参考依据沿用已确认的图需与提示词；需要调整时返回当前策划修改。':project.style_anchor?'默认选择尚未提交的图片，已认可样图保留。核对本轮选图后开始制作，失败图片可在原版本重试。':'默认选中首张代表图。先核对场景、构图与材质，满意后认可为风格参考；也可按需要全选制作。'}</p><span>请求质量：{String(quality)} · 输出格式：{String(outputFormat).toUpperCase()}</span><small>以上是提交参数，实际原生尺寸与格式以每张图片执行记录为准；参数不受支持时显示错误，不静默降级。</small></div>
      <div className="production-selection" id="production-selection" tabIndex={-1}><strong>选择本轮要生成的图片</strong><div><button type="button" disabled={state.locked||!unsubmittedShotIds(project).length} onClick={()=>setPicked(unsubmittedShotIds(project))}>选择尚未生成的图片</button><button type="button" disabled={state.locked||picked.length===shots.length} onClick={()=>setPicked(shots.map(item=>item.shot_id))}>全选</button><button type="button" disabled={state.locked||!picked.length} onClick={()=>setPicked([])}>清空选择</button></div></div>
      {project.documents.prompts?.content.prompts?.map(item=>{const shot=project.documents.brief?.content.shots?.find(value=>value.id===item.shot_id);return <article className="production-shot" key={item.shot_id}><label className="guided-image-pick"><input type="checkbox" disabled={state.locked} checked={picked.includes(item.shot_id)} onChange={e=>setPicked(previous=>e.target.checked?[...previous,item.shot_id]:previous.filter(value=>value!==item.shot_id))}/><span><strong>{shot?.name||item.shot_id}</strong><small>{shot?.size==='default'?'采用模型默认尺寸':shot?.size} · {item.reference_ids.length} 张参考图{shot?.evidence_pages?.length?` + ${shot.evidence_pages.length} 页说明书`:''}</small></span></label><details><summary>提示词与实际参考图</summary><p className="workflow-preserve-lines">{item.prompt}</p><div className="production-reference-images">{item.reference_ids.map(ref=><a key={ref} href={materialUrl(id,ref)} target="_blank" rel="noreferrer"><img src={materialUrl(id,ref)+'?preview=true'} alt={project.materials.find(material=>material.id===ref)?.name||'参考图'}/><small>{project.materials.find(material=>material.id===ref)?.name}</small></a>)}</div>{!!shot?.evidence_pages?.length&&<EvidencePages value={shot.evidence_pages} materials={project.materials} projectId={id}/>}</details></article>;})}
      {!picked.length&&<p className="selection-hint" role="status">请至少选择一张图片后开始制作。</p>}
      {!model&&<p className="selection-hint" role="status">请先选择图片模型；还没有模型时，可前往个人模型配置添加。</p>}
      {config?.has_api_key===false&&<p className="feedback feedback-warning">当前账号尚未提供 API Key，请先到个人模型配置填写。</p>}
      <div className="stage-actions"><div><strong>本轮将生成 {picked.length} 张图片</strong><small>提交后可在下方跟踪进度；失败图片可在原位置重试。</small></div><div className="guided-actions"><button type="button" className="button-primary" disabled={state.locked||!project.documents.prompts?.confirmed_at||!model||!picked.length||config?.has_api_key===false} onClick={()=>void generate()}>{project.busy?'正在制作…':`生成所选 ${picked.length} 张图片`}</button><a href="#/settings">管理模型与参数</a></div></div>
    </details>
    {hasOutput&&<><div className={'production-progress'+(progress?.complete?' is-complete':'')}><div><strong>{project.busy||progress?.pending?'本轮正在制作':progress?.complete?'本轮图片已全部完成':'本轮还有图片需要处理'}</strong><p>成功 {progress?.succeeded} / {progress?.total} 张{progress?.pending?` · 制作中 ${progress.pending} 张`:''}{progress?.failed?` · 失败 ${progress.failed} 张`:''}{progress?.unknown?` · 待核对 ${progress.unknown} 张`:''}</p><small>{progress?.complete?'检查图片效果，保存满意的完整流程；可继续在原图上修改。':'在每张图片下方查看详情、重试或修改，一张失败不会阻断其他图片。'}</small></div><button className="button-secondary" type="button" onClick={()=>focusSection('project-delivery')}>查看案例交付 ↓</button></div><section id="production-results" tabIndex={-1} aria-label="本轮制作结果"><TaskResultsPanel taskId={id} batches={project.batches} onChanged={()=>void state.refresh()}/></section></>}
    {!!availableAnchors.length&&<section className="guided-card visual-anchor-card"><header><small>STYLE REFERENCE</small><h3>认可一张真实样图</h3><p>选择满意的成图，将其摄影、光线与排版作为本方案后续参考。产品结构继续以实拍和说明书为准。</p></header>
      {project.style_anchor&&<p className="feedback feedback-success">样图已认可，原有策划和成图保留。可继续完善其余图片。</p>}
      <label>选择要认可的样图<select disabled={state.locked} value={anchorCandidate} onChange={event=>setAnchorCandidate(event.target.value)}><option value="">请选择实际成图</option>{availableAnchors.map(item=><option key={item.id} value={item.id}>{item.shot_name||'未命名图片'} · {new Date(item.created_at).toLocaleString('zh-CN')}</option>)}</select></label>
      {anchorCandidate&&<img className="visual-anchor-preview" src={availableAnchors.find(item=>item.id===anchorCandidate)?.preview_url||undefined} alt="待认可的风格样图"/>}
      <p>认可后直接进入策划，保留原有逐张主题、顺序与文案。按样图完善其余图片，确认图需和提示词后，继续选择尚未生成的图片。</p>
      <button type="button" className="button-primary" disabled={state.locked||!anchorCandidate||project.style_anchor?.job_id===anchorCandidate&&!!project.documents.brief} onClick={()=>void approveAnchor()}>认可并用于后续策划</button>
      {project.style_anchor&&<a className="button-secondary" href={planningDestination(project)}>继续按样图完善策划 →</a>}</section>}
    <ProjectLog project={project} stages={['images']}/>
    <ProjectDelivery key={project.id} project={project} model={model}/>
  </>}</div>;
}
