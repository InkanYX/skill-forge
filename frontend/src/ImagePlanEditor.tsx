import { createRequestId } from './requestId';
import {isEcomSingle, planningDestination} from './projectProgress.mjs';
import { useEffect, useRef, useState } from 'react';
import CreationFlow, { focusSection, WorkflowNext } from './CreationFlow';
import { materialUrl } from './creationProjectApi';
import { PlanContext } from './ProductPlans';
import BriefReader from './BriefReader';
import EcomSeriesTemplates from './EcomSeriesTemplates';
import EvidencePages from './EvidencePages';
import TeamSourceNotice from './TeamSourceNotice';
import { DrawingExperienceUsed } from './ProductExperience';
import { CreationSkillPicker, useCreationSkill } from './CreationSkillContext';
import { imageConfigRequest, type ImageConfiguration } from './imageConfigApi';
import { projectRequest, stageNames, type Project, type Stage, type DocumentContent, type Shot, type PlanTemplate } from './creationProjectApi';
import { useCreationProject, uploadProjectMaterials, useUnsavedChanges } from './useCreationProject';
import { ProjectFeedback, ProjectMaterials, ProjectLog, ProjectHistory } from './ProjectParts';
import VisualStylePicker, { defaultVisualStyle } from './VisualStylePicker';
import ShotDesignPanel from './ShotDesignPanel';
import VisualConceptPanel from './VisualConceptPanel';
import ProductionCardPanel from './ProductionCardPanel';
import type { VisualStyle } from './creationProjectApi';
import LearningControls, {defaultLearning} from './LearningControls';
import type { LearningSettings } from './creationProjectApi';
import { useAuth } from './AuthGate';
import { rememberCreation } from './resumeCreation';
import { BriefPlanningControls, BriefPlanningReview, briefModeLabels } from './BriefPlanning';
import type { BriefPlanningMode } from './creationProjectApi';
import {CreativePlanning,defaultCreative} from './CreativePlanning';
import type {CreativeOptions} from './creationProjectApi';
import ImageWorkflowPicker, { WorkflowSummary, workflowSelection, type WorkflowSelection } from './ImageWorkflowPicker';

const shotFields:{key:keyof Pick<Shot,'name'|'objective'|'selling_point'|'content'|'layout'|'copy'|'notes'>;label:string}[]=[
  {key:'name',label:'图片用途'},{key:'objective',label:'展示目标'},{key:'selling_point',label:'对应卖点'},{key:'content',label:'画面内容'},
  {key:'layout',label:'构图与排版'},{key:'copy',label:'上图文案'},{key:'notes',label:'注意事项'},
];
export default function ImagePlanEditor({route,id}:{route:string;id?:string}){
  const {user}=useAuth();
  const state=useCreationProject(id||'');const {project}=state;const skill=useCreationSkill();const params=new URLSearchParams(route.split('?')[1]);
  useEffect(()=>{if(project&&isEcomSingle(project))window.location.hash=planningDestination(project,params.get('stage')||'brief');},[project?.id]);
  const fixedProduct=params.get('product')||'';
  const [products,setProducts]=useState<Project[]>([]);const [templates,setTemplates]=useState<PlanTemplate[]>([]);const [config,setConfig]=useState<ImageConfiguration|null>(null);
  const [name,setName]=useState('');const [source,setSource]=useState(params.get('product')||'');const [template,setTemplate]=useState(params.get('template')||'');
  const [goal,setGoal]=useState('');const [style,setStyle]=useState('');const [count,setCount]=useState(4);const [planner,setPlanner]=useState('');
  const [visualStyle,setVisualStyle]=useState<VisualStyle|null>(id?null:defaultVisualStyle);
  const [refreshVisualStyle,setRefreshVisualStyle]=useState(false);
  const [learning,setLearning]=useState<LearningSettings>(defaultLearning);
  const [market,setMarket]=useState('');const [language,setLanguage]=useState('');const [audience,setAudience]=useState('');const [selling,setSelling]=useState('');
  const [stage,setStage]=useState<'brief'|'prompts'>('brief');const [draft,setDraft]=useState<DocumentContent>({});const [dirty,setDirty]=useState(false);
  const [editingBrief,setEditingBrief]=useState(false);
  const [instructions,setInstructions]=useState({brief:'',prompts:''});const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const creating=useRef(false);
  const instruction=instructions[stage];
  const setInstruction=(value:string)=>setInstructions(previous=>({...previous,[stage]:value}));
  const reviewList=useRef<HTMLFieldSetElement>(null);
  function expandReviews(open:boolean){reviewList.current?.querySelectorAll<HTMLDetailsElement>('details.review-shot').forEach(item=>{item.open=open;});}
  const [briefMode,setBriefMode]=useState<BriefPlanningMode>('replan');const [planningDirection,setPlanningDirection]=useState('');
  const [creative,setCreative]=useState<CreativeOptions>(defaultCreative);
  const [newWorkflow,setNewWorkflow]=useState<WorkflowSelection|null>(null);
  const workflowStyles=useRef<Record<string,string>>({});
  const workflow=project?workflowSelection(project.skill):newWorkflow;
  function selectWorkflow(value:WorkflowSelection|null){
    if(value?.workflow!==newWorkflow?.workflow){
      workflowStyles.current[newWorkflow?.workflow||'original']=style;
      setStyle(workflowStyles.current[value?.workflow||'original']||'');
    }
    setNewWorkflow(value);if(value){setTemplate('');setCreative(defaultCreative);}
  }
  useEffect(()=>{
    const saved=project?.creative_preferences;
    setCreative(saved?{creative_mode:saved.creative_mode,creative_locked:saved.creative_locked,creative_flexible:saved.creative_flexible,creative_direction_id:saved.creative_direction_id}:defaultCreative);
    if(saved){setBriefMode(saved.brief_mode);setPlanningDirection(saved.planning_direction);}
  },[project?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{setCreative(previous=>({...previous,creative_direction_id:project?.creative_directions?.selected_direction_id||''}));},[project?.id,project?.creative_directions?.execution_id,project?.creative_directions?.selected_direction_id]);
  useEffect(()=>{if(project?.style_anchor&&project.style_anchor.needs_refinement!==false&&project.documents.brief){setBriefMode('optimize');setCreative(defaultCreative);}},[project?.style_anchor?.approved_at]); // eslint-disable-line react-hooks/exhaustive-deps
  const visualDirections=project?.creative_directions?.directions||[];
  const selectedDirection=visualDirections.some(item=>item.id===creative.creative_direction_id)?creative.creative_direction_id:'';
  const confirmedDirection=project?.creative_directions?.confirmed_at?project.creative_directions.selected_direction_id||'':'';
  const directionContextChanged=!!project?.creative_directions?.context_changed;
  const directionReady=!!selectedDirection&&selectedDirection===confirmedDirection&&!directionContextChanged;
  const doc=project?.documents[stage];
  const pendingTemplates=stage==='brief'&&draft.shots?.some(shot=>shot.ecom_template?.needs_design);
  const sourceProductId=project?.source?.product_id||project?.source_product_id;
  const anchorPending=!!project?.style_anchor&&project.style_anchor.needs_refinement!==false;
  const briefReport=project?.executions.slice().reverse().find(execution=>execution.stage==='brief'&&execution.output.trace?.document_id===project.documents.brief?.id)?.output.trace?.brief_planning;
  useEffect(()=>{let active=true;Promise.all([imageConfigRequest<ImageConfiguration|null>(),id?Promise.resolve([]):fixedProduct?projectRequest<Project>('/'+fixedProduct).then(item=>item.kind==='product'&&item.analysis_confirmed?[item]:[]):projectRequest<Project[]>('?kind=product&ready=true'),id?Promise.resolve([]):projectRequest<PlanTemplate[]>('/templates')]).then(([c,p,t])=>{if(active){setConfig(c);setProducts(p);setTemplates(t);if(!id)setPlanner(c?.planning_model_name||'');}}).catch(err=>{if(active)setError(err.message);});return()=>{active=false;};},[id,fixedProduct]);
  useEffect(()=>{if(project){const s=project.settings;setName(project.title);setGoal(s.goal);setStyle(s.style);setCount(s.image_count);setPlanner(s.planning_model);setMarket(s.market||'');setLanguage(s.language||'');setAudience(s.audience||'');setSelling(s.selected_selling_points||'');}},[project?.id,project?.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{if(project)setStage(params.get('stage')==='brief'?'brief':params.get('stage')==='prompts'&&project.documents.brief?.confirmed_at?'prompts':project.documents.brief?.confirmed_at?'prompts':'brief');},[project?.id,route]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{if(project)rememberCreation(user.id,`#/planning?project=${project.id}&stage=${stage}`,project.title);},[project?.id,project?.revision,stage,user.id]);
  useEffect(()=>{if(project){setVisualStyle(project.settings.visual_style||null);setRefreshVisualStyle(false);}},[project?.id,project?.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{if(project)setLearning(project.settings.learning||defaultLearning);},[project?.id,project?.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{setDraft(structuredClone(doc?.content||{}));setDirty(false);setEditingBrief(false);},[doc?.id,stage]);
  const settingsDirty=!!project&&(refreshVisualStyle||planner!==project.settings.planning_model||name!==project.title||goal!==project.settings.goal||style!==project.settings.style||JSON.stringify(learning)!==JSON.stringify(project.settings.learning||defaultLearning)||JSON.stringify(visualStyle)!==JSON.stringify(project.settings.visual_style||null)||count!==project.settings.image_count||market!==(project.settings.market||'')||language!==(project.settings.language||'')||audience!==(project.settings.audience||'')||selling!==(project.settings.selected_selling_points||''));
  useUnsavedChanges(dirty||settingsDirty||Object.values(instructions).some(value=>!!value.trim())||(!id&&!!name));const locked=busy||state.locked;
  const ready=stage==='brief'?!!project?.documents.analysis?.confirmed_at:!!project?.documents.brief?.confirmed_at;
  const visualFields=<>{!workflow&&<VisualStylePicker value={visualStyle} onChange={setVisualStyle} snapshot={project?.visual_style_snapshot} upgrading={refreshVisualStyle} onUpgrade={()=>setRefreshVisualStyle(true)}/>}<label>补充风格与排版要求<textarea rows={3} maxLength={8000} value={style} onChange={e=>setStyle(e.target.value)} placeholder={workflow?'补充本 Skill 的构图、颜色、字体或内容要求。':'可描述场景、排版和字体偏好，或在下方上传风格参考图。'}/></label>{!workflow&&<LearningControls isolated value={learning} onChange={setLearning} project={project}/>}</>;
  const targetFields=<><div className="guided-form-grid"><label>方案名称<input value={name} maxLength={120} onChange={e=>setName(e.target.value)}/></label><label>图片数量<select value={count} onChange={e=>setCount(Number(e.target.value))}>{Array.from({length:16},(_,i)=><option key={i+1}>{i+1}</option>)}</select></label><label>站点 / 渠道<input value={market} maxLength={120} onChange={e=>setMarket(e.target.value)} placeholder="例如：Amazon 美国站 Listing"/></label><label>文案语言<input value={language} maxLength={80} onChange={e=>setLanguage(e.target.value)}/></label><label>目标受众<input value={audience} maxLength={500} onChange={e=>setAudience(e.target.value)}/></label></div><label>本次制作目标<textarea rows={3} maxLength={12000} value={goal} onChange={e=>setGoal(e.target.value)}/></label><label>本次重点卖点<textarea rows={3} maxLength={8000} value={selling} onChange={e=>setSelling(e.target.value)} placeholder="从候选卖点中选择重点，也可让 AI 结合本次目标建议。"/></label>{!id&&visualFields}</>;
  function goToStage(next:'brief'|'prompts'){
    if(!project)return;
    setStage(next);
    window.location.hash='#/planning?project='+project.id+'&stage='+next;
  }
  async function create(){
    if(creating.current)return;creating.current=true;
    setBusy(true);setError('');try{const form=new FormData();if(!workflow)skill.append(form);const value=await projectRequest<Project>('','POST',{
      title:name,kind:'plan',source_product_id:source,template_id:workflow?null:template||null,goal,style,learning:workflow?{...defaultLearning,enabled:false}:learning,visual_style:workflow?null:visualStyle,image_count:count,planning_model:planner,
      skill:workflow||JSON.parse(String(form.get('skill'))),market,language,audience,selected_selling_points:selling,
    });window.location.hash='#/planning?project='+value.id+'&stage=brief';}catch(err){setError(err instanceof Error?err.message:'建立方案失败');}finally{creating.current=false;setBusy(false);}
  }
  async function saveSettings(){if(!project)return;const saved=await state.mutate(()=>projectRequest<Project>('/'+project.id,'PUT',{
    ...project.settings,planning_model:planner,title:name,goal,style,learning,visual_style:visualStyle,refresh_visual_style:refreshVisualStyle,image_count:count,market,language,audience,selected_selling_points:selling,skill:project.skill,revision:project.revision,
  }),'制作要求已保存；风格修改后请重新确认图需和提示词。');if(saved&&!saved.documents.brief)goToStage('brief');}
  async function syncAnalysis(){
    if(!project)return;
    const saved=await state.mutate(()=>projectRequest<Project>('/'+project.id+'/sync-analysis','POST',{revision:project.revision}));
    if(saved){
      const changed=saved.source?.document_id!==project.source?.document_id;
      state.setNotice(changed?'最新卖点及排序已同步，原图需保留为待确认草稿。请选择重新策划以重新分配卖点。':'已检查，当前方案使用的产品卖点已是最新版本。');
      if(changed){goToStage('brief');setBriefMode('replan');setCreative(defaultCreative);}
    }
  }
  function editDraft(value:DocumentContent){setDraft(value);setDirty(true);}
  function editShot(index:number,changes:Partial<Shot>){editDraft({...draft,shots:draft.shots?.map((shot,i)=>{
    if(i!==index)return shot;
    const updated={...shot,...changes};
    if(changes.reference_ids&&shot.production)updated.production={...shot.production,reference_roles:changes.reference_ids.map(id=>shot.production!.reference_roles.find(role=>role.material_id===id)||{material_id:id,role:'product',usage:'用于核对本张产品身份与实际外观。'})};
    return updated;
  })});}
  async function saveDocument(confirm:boolean){
    if(!project)return;let value=project;
    if(dirty){const saved=await state.mutate(()=>projectRequest<Project>(`/${value.id}/documents/${stage}`,'PUT',{revision:value.revision,content:draft}),'修改已保存。');if(!saved)return;value=saved;setDirty(false);}
    if(confirm){
      const confirmed=await state.mutate(()=>projectRequest<Project>(`/${value.id}/documents/${stage}/confirm`,'POST',{revision:value.revision}),stage==='brief'?'图需已确认。接下来编写图片提示词。':'提示词已确认，可以带入图片创作。');
      if(confirmed&&stage==='brief'){setInstructions(previous=>({...previous,brief:''}));goToStage('prompts');}
      if(confirmed&&stage==='prompts'){setInstructions(previous=>({...previous,prompts:''}));window.location.hash='#/studio?project='+confirmed.id;}
    }
  }
  async function applyEcomTemplates(){
    if(!project||stage!=='brief'||settingsDirty)return;
    let value=project;
    if(dirty){const saved=await state.mutate(()=>projectRequest<Project>(`/${project.id}/documents/brief`,'PUT',{revision:project.revision,content:draft}),'模板选择已保存。');if(!saved)return;value=saved;setDirty(false);}
    const saved=await state.mutate(()=>projectRequest<Project>(`/${value.id}/stages/brief`,'POST',{
      revision:value.revision,request_id:createRequestId(),brief_mode:'optimize',
      instruction:'应用图需中needs_design=true的逐张ecom模板与变体，实际完善对应图片的设计、构图与排版；保留其主题、卖点与真实产品事实。其他图片保持完整原文、顺序、文案和参考图不变。',
    }),'正在按所选模板更新对应图片设计，完成后请核对并重新确认图需。');
    if(saved)setBriefMode('optimize');
  }
  async function refineFromAnchor(){
    if(!project)return;
    const value=await state.run('brief',instruction,{brief_mode:'optimize',continue_from_anchor:true,creative_mode:'balanced',
      creative_locked:'保留逐张主题、顺序、文案、产品事实和认可样图；只完善其余图片的视觉设计。',
      creative_flexible:'依据认可样图迁移适用的摄影、光线与材质语言；各图构图按自身主题变化。'});
    if(value){setInstructions(previous=>({...previous,brief:''}));setBriefMode('optimize');}
  }
  async function run(explore=false){
    if(stage==='brief'&&creative.creative_mode==='exploratory'&&!explore&&!directionReady){setError(directionContextChanged?'资料或风格已变化，请复核并确认沿用该方向。':'请先选择并点击“确认此方向”，再生成完整图需。');return;}
    setError('');
    const value=await state.run(stage,instruction,stage==='brief'?{brief_mode:briefMode,planning_direction:briefMode==='directed'?planningDirection.trim():'',...creative,creative_direction_id:explore||creative.creative_mode!=='exploratory'?'':selectedDirection,explore_directions:explore}:{});
    if(value&&!explore)setInstruction('');
  }
  async function confirmDirection(reuseChangedContext:boolean){
    if(!project?.creative_directions||!selectedDirection)return;
    setError('');
    const saved=await state.mutate(()=>projectRequest<Project>(`/${project.id}/creative-directions/confirm`,'POST',{
      revision:project.revision,execution_id:project.creative_directions!.execution_id,direction_id:selectedDirection,reuse_changed_context:reuseChangedContext,
    }),'视觉方向已确认并保存。可在右侧继续补充要求，再生成完整图需。');
    if(saved)window.requestAnimationFrame(()=>focusSection('planning-request'));
  }
  return <div className="guided-studio"><ProjectFeedback error={error||state.error} notice={state.notice} loading={state.loading} busy={busy||state.busy} working={!!project?.busy} dirty={dirty||settingsDirty} updatedAt={project?.updated_at} onRefresh={()=>void state.refresh()}/>
    {!id&&<fieldset disabled={busy}><ImageWorkflowPicker value={newWorkflow} onChange={selectWorkflow}/></fieldset>}
    {id&&workflow&&<WorkflowSummary value={workflow}/>}
    {!id?<section className="guided-card"><div className="guided-toolbar"><div><small>{fixedProduct?'在当前产品下新增一套独立方案':'先选择产品，再创建它的图片策划'}</small><h3>新建图片策划方案</h3></div><a className="button-secondary" href={fixedProduct?'#/products?project='+fixedProduct+'&tab=plans':'#/products'}>{fixedProduct?'返回该产品的图片策划':'选择产品资料'}</a></div><fieldset disabled={busy}><div className="guided-form-grid"><label>所属产品<select value={source} disabled={!!fixedProduct} onChange={e=>setSource(e.target.value)}><option value="">选择已确认卖点的产品</option>{products.map(item=><option key={item.id} value={item.id}>{item.title}</option>)}</select>{fixedProduct&&<small>沿用当前产品的资料与卖点，新方案分别保存自己的风格、图需和图片。</small>}{!products.length&&<small>先到<a href={fixedProduct?'#/products?project='+fixedProduct+'&tab=materials':'#/products'}>产品资料与卖点</a>确认卖点。</small>}</label>{!workflow&&<label>方案模板<select value={template} onChange={e=>{const value=templates.find(item=>item.id===e.target.value);setTemplate(e.target.value);if(value){setCount(value.shots.length);setStyle(value.style);}}}><option value="">空白开始</option>{templates.map(item=><option key={item.id} value={item.id}>{item.name} · {item.shots.length} 张</option>)}</select></label>}</div>{targetFields}<details className="workflow-options"><summary>策划设置 · {workflow?'仅使用所选独立 Skill':'技能默认自动选择'}</summary><label>策划模型<select value={planner} onChange={e=>setPlanner(e.target.value)}><option value="">请选择</option>{config?.model_names.map(model=><option key={model}>{model}</option>)}</select></label>{!workflow&&<CreationSkillPicker/>}</details>{!planner&&<p>请在<a href="#/settings">模型配置</a>设置默认策划模型，或在策划设置中选择。</p>}<div className="guided-actions"><button type="button" className="button-primary" disabled={!name.trim()||!source||!products.some(item=>item.id===source)||!planner||(!workflow&&!skill.ready)} onClick={()=>void create()}>建立策划方案</button><a href={source?'#/products?project='+source+'&tab=plans':'#/products'}>取消</a></div></fieldset></section>:project&&<>
      <PlanContext project={project} current={stage==='brief'?'整套图需':'图片提示词'} dirty={dirty||settingsDirty||Object.values(instructions).some(value=>!!value.trim())}/>
      <div className="guided-toolbar"><h3>{project.title}</h3><a className="button-secondary" href={project.source?.product_id||project.source_product_id?'#/products?project='+(project.source?.product_id||project.source_product_id)+'&tab=plans':'#/planning'}>返回方案列表</a></div><TeamSourceNotice project={project}/>
      {project.team_source&&!project.settings.planning_model&&<section className="guided-card"><p>此副本尚未绑定个人策划模型。请先配置自己的 API，再选择模型继续。</p><label>副本策划模型<select value={planner} onChange={event=>setPlanner(event.target.value)}><option value="">请选择</option>{config?.model_names.map(model=><option key={model}>{model}</option>)}</select></label><button className="button-primary" disabled={locked||!planner} onClick={()=>void saveSettings()}>使用我的模型继续</button><a href="#/settings">个人模型配置</a></section>}
      {project.source&&<div className="workflow-source"><a href={'#/products?project='+project.source.product_id}>产品：{project.source.title}</a><span>分析版本 {project.source.version}</span></div>}
      <section className="workflow-next selling-point-sync" aria-label="产品卖点同步">
        <div><strong>{sourceProductId?(project.source_updated?'产品卖点或排序已有更新':'当前产品卖点已同步'):'此方案未关联源产品资料'}</strong>
          <p>{sourceProductId?(project.source_updated?'同步最新确认的卖点及排序后重新策划。旧图需保留为待确认草稿，提示词需重新编写，历史图片保留。':'同步入口始终保留。点击可再次检查产品卖点版本；已有卖点更新时，会带入本方案供重新策划。'):'此方案使用独立保存的卖点，无法自动同步。请从产品资料下新建策划，后续即可同步源产品卖点。'}</p>
          {(dirty||settingsDirty)&&<small>请先保存当前修改，再同步。</small>}
        </div>
        <div className="selling-point-sync-actions"><button type="button" className="button-primary" disabled={!sourceProductId||locked||dirty||settingsDirty} onClick={()=>void syncAnalysis()}>同步产品卖点</button>
          {sourceProductId?<a href={'#/products?project='+sourceProductId+'&tab=analysis&return_plan='+project.id}>查看或调整产品卖点 →</a>:<a href="#/products">前往产品资料 →</a>}
        </div>
      </section>
      {!project.documents.analysis?.confirmed_at&&<p className="feedback feedback-warning">来源产品分析尚未确认，请先完成<a href={'#/products?project='+(project.source?.product_id||project.source_product_id||project.id)}>产品分析</a>。</p>}
      <CreationFlow project={project} current={stage} dirty={dirty||settingsDirty||!!instruction.trim()} onStep={value=>{if((value==='brief'||value==='prompts')&&(!dirty||window.confirm('当前修改未保存，确定切换？')))goToStage(value);}}/>
      {stage==='brief'&&project.style_anchor&&<section className="guided-card anchor-continuation" aria-label="认可样图与后续制作"><img className="visual-anchor-preview" src={materialUrl(project.id,project.style_anchor.material_id)+'?preview=true'} alt="已认可的实际风格样图"/><div><h3>{anchorPending?'按认可样图完善其余图片':'样图风格已用于当前图需'}</h3><p>保留产品事实、逐张主题、顺序和文案；已认可图片保留原样，其余图片根据各自内容调整摄影、光线与构图。接下来检查图需、确认提示词，再继续生成未完成图片。</p>{anchorPending&&<button type="button" className="button-primary" disabled={locked||dirty||settingsDirty||!ready||!doc} onClick={()=>void refineFromAnchor()}>按此样图完善其余图片</button>}{!doc&&<p className="feedback feedback-warning">此样图来自旧流程，请返回生图页，再次认可同一张图片以恢复原图需。</p>}</div></section>}
      {doc&&!doc.confirmed_at&&<WorkflowNext title={stage==='brief'?'图需已编写，下一步核对并确认':'提示词已编写，下一步核对并进入生图'} description={stage==='brief'?'检查逐张设计、文案与实际参考图。确认后进入提示词阶段。':'检查完整提示词与参考图，确认后直接进入生图选图页面。'} label="前往检查与确认" onClick={()=>focusSection('planning-confirm-actions')} disabled={locked}/>}
      {stage==='prompts'&&doc?.confirmed_at&&!dirty&&!settingsDirty&&<div className="workflow-next"><div><strong>提示词已确认，准备开始制作</strong><p>整套提示词、产品素材和技能规范会一起带入，无需重新填写。</p></div><a className="button-primary" href={'#/studio?project='+project.id}>带入图片创作 →</a></div>}
      {stage==='prompts'&&!doc&&<WorkflowNext title="图需已确认，下一步编写提示词" description="沿用已确认的设计、文案和参考图；可在右侧补充本轮要求。" label="编写图片提示词" onClick={()=>void run()} disabled={locked||dirty||settingsDirty||!ready}/>}
      {stage==='brief'&&!doc&&!project.style_anchor&&<WorkflowNext title="方案已建立，下一步编写图需" description="先核对风格与制作目标，再选择本轮策划方式、补充要求并生成图需。" label="前往填写策划要求" onClick={()=>focusSection('planning-request')} disabled={locked||!ready}/>}
      <div className="planning-context-grid"><details className="guided-card"><summary>制作目标与重点卖点</summary><fieldset disabled={locked}>{targetFields}<button type="button" className="button-secondary" disabled={!settingsDirty} onClick={()=>void saveSettings()}>保存制作要求</button></fieldset></details>
      <details className="guided-card"><summary>本方案使用的产品事实与技能</summary><p className="workflow-preserve-lines">{project.documents.analysis?.content.facts}</p><p className="workflow-preserve-lines">{project.documents.analysis?.content.selling_points}</p><p>策划模型：{project.settings.planning_model}。{workflow?'仅加载所选独立 Skill 及对应布局、画风或模板资源。':<>技能{project.skill.mode==='manual'?'按建立方案时的指定范围加载':'按当前阶段自动选择'}，版本已随方案锁定。</>}</p></details></div>
      {stage==='brief'&&!dirty&&<BriefPlanningReview report={briefReport}/>}
      {stage==='brief'&&!workflow&&<CreativePlanning value={{...creative,creative_direction_id:selectedDirection}} onChange={setCreative} directions={visualDirections} disabled={locked} canExplore={!locked&&!dirty&&!settingsDirty&&ready&&!(briefMode==='directed'&&!planningDirection.trim()||briefMode==='optimize'&&!doc)} onExplore={()=>void run(true)} exploring={!!project.busy&&!!project.creative_preferences?.explore_directions} confirmedId={confirmedDirection} contextChanged={directionContextChanged} canConfirm={!locked&&!dirty&&!settingsDirty} onConfirm={reuse=>void confirmDirection(reuse)}/>}
      <details className="guided-card planning-style" open={!doc&&stage==='brief'}><summary>整套风格与排版</summary><fieldset disabled={locked||dirty}>{visualFields}<p className="visual-style-note">保存风格变更后将重新确认图需及提示词，已确认的产品分析和历史图片保留。</p><button type="button" className="button-secondary" disabled={!settingsDirty} onClick={()=>void saveSettings()}>保存风格要求</button></fieldset>{dirty&&<p>先保存当前图需或提示词修改，再调整风格。</p>}</details>
      <div className="guided-workspace" id="planning-work-area" tabIndex={-1}><section className="guided-card"><header><h3>{stageNames[stage]}</h3>{doc&&<span>版本 {doc.version} · {doc.confirmed_at&&!dirty?'已确认':'待确认'}</span>}</header>{!ready&&<p className="feedback feedback-warning">先确认上一阶段再编写本阶段。</p>}{!doc&&<div className="stage-empty"><strong>{stage==='brief'?'先规划这一套图要讲什么':'图需已确认，开始准备提示词'}</strong><p>{stage==='brief'?'在“本轮策划要求”中选择策划方式、补充要求，再点击生成。':'在“本轮策划要求”补充本轮要求，再点击“编写图片提示词”。生成后可逐张检查并确认。'}</p></div>}{doc&&<div className="review-list-toolbar"><p>{stage==='brief'?draft.shots?.length||0:draft.prompts?.length||0} 张图片 · 展开逐张检查，整套确认后进入下一步</p><div><button type="button" onClick={()=>expandReviews(true)}>展开全部图片</button><button type="button" onClick={()=>expandReviews(false)}>收起全部</button></div></div>}<fieldset ref={reviewList} disabled={locked||!ready}>
{stage==='brief'&&doc&&<><div className="brief-mode-toolbar"><span>{editingBrief?'编辑图需 · 保存后恢复阅读视图':'阅读视图 · 核对内容后可直接确认'}</span><button type="button" className="button-secondary" onClick={()=>{if(editingBrief&&dirty){if(!window.confirm('放弃本轮未保存的图需修改？'))return;setDraft(structuredClone(doc.content));setDirty(false);}setEditingBrief(value=>!value);}}>{editingBrief?'返回阅读视图':'编辑整套图需'}</button></div>{!editingBrief&&<BriefReader content={draft} project={project}/>}</>}
{stage==='brief'&&doc&&<EcomSeriesTemplates project={project} content={draft} disabled={locked||settingsDirty} onChange={editDraft} onApply={()=>void applyEcomTemplates()}/>}
{(stage!=='brief'||editingBrief)&&<div>
        {stage==='brief'&&doc&&<><label>整套策划主线与图序理由<textarea rows={5} value={draft.planning_summary||''} maxLength={4000} onChange={e=>editDraft({...draft,planning_summary:e.target.value})}/></label><label>整套视觉方向与推荐理由<textarea rows={7} value={draft.art_direction||''} maxLength={5000} onChange={e=>editDraft({...draft,art_direction:e.target.value})} placeholder="主风格、选择理由、配色、字体层级和整套不变项"/></label>{project.layout_warnings?.map(warning=><p className="feedback feedback-warning" key={warning}>{warning}（仅文字检查，非视觉验收）</p>)}</>}
        {stage==='brief'&&draft.shots?.map((shot,index)=><details className="guided-shot review-shot" key={(doc?.id||'draft')+':'+shot.id} open={index===0}><summary><span className="review-shot-index">{String(index+1).padStart(2,'0')}</span><span><strong>{shot.name||'未命名图片'}</strong><small>{shot.selling_point||shot.objective||'展开补充内容'} · {shot.size} · {shot.reference_ids.length} 张参考图{shot.evidence_pages?.length?` + ${shot.evidence_pages.length} 页说明书`:''}</small></span><span className="review-shot-toggle" aria-hidden="true"/></summary><div className="review-shot-body"><header><h4>{index+1}. {shot.name}</h4><div className="guided-actions"><button type="button" disabled={!index} aria-label={'上移'+shot.name} onClick={()=>{const values=[...draft.shots!];[values[index-1],values[index]]=[values[index],values[index-1]];editDraft({...draft,shots:values});}}>↑</button><button type="button" disabled={index===draft.shots!.length-1} aria-label={'下移'+shot.name} onClick={()=>{const values=[...draft.shots!];[values[index+1],values[index]]=[values[index],values[index+1]];editDraft({...draft,shots:values});}}>↓</button><button type="button" disabled={draft.shots!.length===1} onClick={()=>editDraft({...draft,shots:draft.shots?.filter((_,i)=>i!==index)})}>移除</button></div></header><div className="guided-form-grid">{shotFields.map(field=><label key={field.key}>{field.label}<textarea rows={5} value={shot[field.key]} onChange={e=>editShot(index,{[field.key]:e.target.value})}/></label>)}</div><VisualConceptPanel value={shot.visual_concept} onChange={visual_concept=>editShot(index,{visual_concept})}/>{(shot.design||project.visual_style_snapshot?.version.startsWith('2.'))&&<ShotDesignPanel design={shot.design} style={visualStyle?.preset} onChange={design=>editShot(index,{design})}/>}<ProductionCardPanel card={shot.production} materials={project.materials} onChange={production=>editShot(index,{production})}/><EvidencePages value={shot.evidence_pages} materials={project.materials} projectId={project.id} onChange={evidence_pages=>editShot(index,{evidence_pages})}/><label>输出尺寸<input value={shot.size} onChange={e=>editShot(index,{size:e.target.value})} placeholder="default 或 2000x2000"/></label><div className="guided-reference-picks"><strong>实际参考图</strong>{project.materials.filter(item=>item.media_type.startsWith('image/')).map(item=><label key={item.id}><input type="checkbox" checked={shot.reference_ids.includes(item.id)} onChange={e=>editShot(index,{reference_ids:e.target.checked?[...shot.reference_ids,item.id]:shot.reference_ids.filter(value=>value!==item.id)})}/>{item.name} · {item.kind}</label>)}</div></div></details>)}
        {stage==='brief'&&doc&&<button type="button" disabled={(draft.shots?.length||0)>=16} onClick={()=>editDraft({...draft,shots:[...(draft.shots||[]),{id:createRequestId(),name:'新增图片',objective:'',selling_point:'',content:'',layout:'',copy:'',notes:'',size:'default',reference_ids:[]}]})}>添加图片</button>}
        {stage==='prompts'&&draft.prompts?.map((item,index)=><details className="guided-shot review-shot" key={(doc?.id||'draft')+':'+item.shot_id} open={index===0}><summary><span className="review-shot-index">{String(index+1).padStart(2,'0')}</span><span><strong>{project.documents.brief?.content.shots?.find(shot=>shot.id===item.shot_id)?.name||item.shot_id}</strong><small>{item.prompt.length} 字符 · {item.reference_ids.length} 张参考图</small></span><span className="review-shot-toggle" aria-hidden="true"/></summary><div className="review-shot-body"><label>完整提示词<textarea rows={12} value={item.prompt} onChange={e=>editDraft({...draft,prompts:draft.prompts?.map((value,i)=>i===index?{...value,prompt:e.target.value}:value)})}/></label><p>实际参考图：{item.reference_ids.map(value=>project.materials.find(m=>m.id===value)?.name||value).join('、')||'无'}</p></div></details>)}
</div>}
        {doc&&<div className="stage-actions" id="planning-confirm-actions" tabIndex={-1}><div className={'save-state'+(dirty?' is-dirty':'')}>{settingsDirty?'制作要求有改动，请先保存':dirty?'修改尚未保存':doc.confirmed_at?'本阶段已确认':'草稿已保存，等待确认'}</div><div className="guided-actions"><button type="button" className="button-secondary" disabled={!dirty} onClick={()=>void saveDocument(false)}>保存修改</button><button type="button" className="button-primary" disabled={settingsDirty||!!pendingTemplates||!!doc.confirmed_at&&!dirty} onClick={()=>void saveDocument(true)}>{stage==='brief'?'确认图需并进入提示词':'确认提示词并进入生图'}</button>{stage==='brief'&&doc.confirmed_at&&!dirty&&!settingsDirty&&<button type="button" onClick={()=>goToStage('prompts')}>下一步：编写提示词 →</button>}{stage==='prompts'&&doc.confirmed_at&&!dirty&&!settingsDirty&&<a className="button-primary" href={'#/studio?project='+project.id}>下一步：选择图片并生图 →</a>}</div></div>}
      </fieldset></section><aside className="guided-card guided-conversation" id="planning-request" tabIndex={-1}><h3>本轮策划要求</h3>{stage==='brief'&&<BriefPlanningControls mode={briefMode} onMode={setBriefMode} direction={planningDirection} onDirection={setPlanningDirection} hasDraft={!!doc} disabled={locked}/>}
        <label>补充或修改要求<textarea rows={6} maxLength={12000} disabled={locked} value={instruction} onChange={e=>setInstruction(e.target.value)} placeholder={stage==='brief'?'补充受众、重点卖点、必须保留或想避免重复的内容，也可描述构图与风格。':'说明本轮要调整的提示词、构图、风格或排版。'}/></label>
        {settingsDirty&&<p className="feedback feedback-warning">先保存制作要求或风格修改。</p>}
        {stage==='brief'&&creative.creative_mode==='exploratory'&&!directionReady&&<p className="creative-note">{directionContextChanged?'资料或风格已变化，请复核并确认沿用所选方向。':'请先在“策划自由度”中选择并确认方向。'}</p>}
        <button type="button" className="button-primary" disabled={locked||dirty||settingsDirty||!ready||(stage==='brief'&&(briefMode==='directed'&&!planningDirection.trim()||briefMode==='optimize'&&!doc||creative.creative_mode==='exploratory'&&!directionReady))} onClick={()=>void run()}>{project.busy?'正在编写…':stage==='brief'?creative.creative_mode==='exploratory'?'按已确认方向生成完整图需':briefModeLabels[briefMode]:doc?'按要求重新编写':'编写'+stageNames[stage]}</button>
        <details><summary>沟通记录</summary>{project.messages.filter(item=>item.stage===stage).map((item,index)=><article className={'guided-message '+item.role} key={index}><strong>{item.role==='user'?'你':'制作助手'}</strong><p>{item.content}</p></article>)}</details></aside></div>
      <details><summary>素材与风格参考</summary><ProjectMaterials styleOnly project={project} locked={locked||dirty||settingsDirty} onUpload={(files,kind,onProgress)=>state.mutate(()=>uploadProjectMaterials(project,files,kind,onProgress),'参考图已保存，需重新确认图需。')} onRemove={materialId=>void state.mutate(()=>projectRequest<Project>(`/${project.id}/materials/${materialId}?revision=${project.revision}`,'DELETE'),'参考图已移除。')}/></details>
      {project.documents.brief?.confirmed_at&&<a href={'#/planning?view=templates&from='+project.id}>整理为方案模板</a>}
      {project.case_reference&&<section className="guided-card"><h3>参考案例：{project.case_reference.title}</h3><p>案例仅提供视觉和编排经验；当前产品事实与实拍优先。</p><p className="workflow-preserve-lines">{project.case_reference.guidance}</p><a href={'#/showcases?case='+project.case_reference.id}>查看完整来源案例</a></section>}
      <DrawingExperienceUsed value={project.drawing_experience}/><ProjectLog project={project} stages={['brief','prompts']}/><ProjectHistory project={project} stages={['brief','prompts']}/>
    </>}
  </div>;
}
