import { useEffect, useRef, useState } from 'react';
import TeamSourceNotice from './TeamSourceNotice';
import CreationFlow, {focusSection,WorkflowNext} from './CreationFlow';
import { CreationSkillPicker, useCreationSkill } from './CreationSkillContext';
import { imageConfigRequest, type ImageConfiguration } from './imageConfigApi';
import { projectRequest, type DocumentContent, type Project } from './creationProjectApi';
import { useCreationProject, uploadProjectMaterials, useUnsavedChanges } from './useCreationProject';
import { ProjectFeedback, ProjectMaterials, ProjectLog, ProjectHistory } from './ProjectParts';
import ProductExperience from './ProductExperience';
import FileDropZone from './FileDropZone';
import { ProductPlanList } from './ProductPlans';
import ProductIdentity from './ProductIdentity';
import { ProductResearch, ResearchEvidence, SellingPointRanking, rankedPointsText, AnalysisProgress } from './ProductResearch';
import AnalysisQuestions, {type AnswerInput} from './AnalysisQuestions';
import {createRequestId} from './requestId';

const sizeText = (bytes:number) => bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

export default function ProductAnalysisEditor({id,route=''}:{id?:string;route?:string}){
  const state=useCreationProject(id||'');const {project}=state;const skill=useCreationSkill();
  const [name,setName]=useState('');const [sku,setSku]=useState('');const [goal,setGoal]=useState('');
  const [planner,setPlanner]=useState('');const [config,setConfig]=useState<ImageConfiguration|null>(null);
  const [configLoading,setConfigLoading]=useState(true);
  const plannerTouched=useRef(false);
  const [instruction,setInstruction]=useState('');const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const creating=useRef(false);
  const [uploading,setUploading]=useState<{done:number;total:number}|null>(null);
  const [files,setFiles]=useState<{file:File;kind:string}[]>([]);const [pendingKind,setPendingKind]=useState('产品实拍');const [fileError,setFileError]=useState('');const created=useRef<Project|null>(null);
  const [analysis,setAnalysis]=useState<DocumentContent & {facts:string;selling_points:string;questions:string}>({facts:'',selling_points:'',questions:''});const [analysisDirty,setAnalysisDirty]=useState(false);
  const [researchDirty,setResearchDirty]=useState(false);const [refreshResearch,setRefreshResearch]=useState(false);
  const [answersDirty,setAnswersDirty]=useState(false);
  const doc=project?.documents.analysis;
  const params=new URLSearchParams(route.split('?')[1]);
  const tab=params.get('tab');
  const returnPlan=params.get('return_plan');
  const showingPlans=tab==='plans'||(!tab&&!!doc?.confirmed_at);
  useEffect(()=>{if(project&&tab==='analysis'){const frame=window.requestAnimationFrame(()=>focusSection('product-analysis'));return()=>window.cancelAnimationFrame(frame);}},[project?.id,tab]);
  useEffect(()=>{let active=true;imageConfigRequest<ImageConfiguration|null>().then(value=>{if(active)setConfig(value);}).catch(err=>{if(active)setError(err.message);}).finally(()=>{if(active)setConfigLoading(false);});return()=>{active=false;};},[]);
  useEffect(()=>{if(project){setName(project.title);setSku(project.settings.sku||'');setGoal(project.settings.goal);}},[project?.id,project?.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{
    if(!config)return;
    const names=config.model_names;
    const preferred=[project?.settings.planning_model,config.planning_model_name].find(name=>!!name&&names.includes(name))||'';
    setPlanner(previous=>plannerTouched.current?(previous&&names.includes(previous)?previous:preferred):preferred);
  },[config,project?.id,project?.settings.planning_model]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{setAnalysis({...doc?.content,facts:doc?.content.facts||'',selling_points:doc?.content.selling_points||'',questions:doc?.content.questions||''});setAnalysisDirty(false);},[doc?.id]);
  const infoDirty=!!project&&(name!==project.title||sku!==(project.settings.sku||'')||goal!==project.settings.goal);
  useUnsavedChanges(infoDirty||analysisDirty||researchDirty||answersDirty||(!id&&(!!name||!!goal||!!files.length)));
  const locked=busy||state.locked;
  const marketPending=!!project?.analysis_pipeline?.materials_saved&&project.analysis_pipeline.status!=='completed'&&project.analysis_pipeline.can_resume&&!analysisDirty;
  const hasRecords=!!project&&(project.executions.some(item=>item.stage==='analysis')||project.history.some(item=>item.stage==='analysis'));
  function addFiles(list:File[]){
    if(busy)return;
    const incoming=Array.from(list||[]);if(!incoming.length)return;
    const rejected:string[]=[];const accepted:{file:File;kind:string}[]=[];
    for(const file of incoming){
      if(!/\.(pdf|png|jpe?g|webp)$/i.test(file.name)){rejected.push(`${file.name}（格式不支持）`);continue;}
      if(file.size>200*1024*1024){rejected.push(`${file.name}（超过 200 MB）`);continue;}
      accepted.push({file,kind:pendingKind});
    }
    if(accepted.length)setFiles(previous=>[...previous,...accepted]);
    setFileError(rejected.length?`有 ${rejected.length} 个文件未加入：${rejected.slice(0,3).join('、')}${rejected.length>3?' 等':''}`:'');
  }
  async function create(){
    if(creating.current)return;creating.current=true;
    setBusy(true);setError('');let value=created.current;
    const total=files.length;let done=0;
    try{
      value=value?await projectRequest<Project>('/'+value.id):await projectRequest<Project>('','POST',{kind:'product',title:name,sku,goal});
      created.current=value;
      const remaining=[...files];
      while(remaining.length){const entry=remaining[0];setUploading({done,total});value=await uploadProjectMaterials(value,[entry.file],entry.kind);created.current=value;remaining.shift();done+=1;setUploading({done,total});setFiles([...remaining]);}
      window.location.hash='#/products?project='+value.id+'&tab=analysis';
    }catch(err){setError((err instanceof Error?err.message:'保存失败')+(value?' 产品已保存，可打开产品继续添加资料。':''));}
    finally{creating.current=false;setBusy(false);setUploading(null);}
  }
  async function saveInfo(){if(!project)return;await state.mutate(()=>projectRequest<Project>('/'+project.id,'PUT',{
    ...project.settings,kind:'product',title:name,sku,goal,skill:project.skill,revision:project.revision,
  }),'产品信息已保存。');}
  async function saveAnalysis(confirm:boolean){
    if(!project)return;let value=project;
    if(analysisDirty||!doc){const {research_snapshot:_serverSnapshot,...content}=analysis;const saved=await state.mutate(()=>projectRequest<Project>(`/${value.id}/documents/analysis`,'PUT',{revision:value.revision,content}),'分析结果已保存。');if(!saved)return;value=saved;setAnalysisDirty(false);}
    if(confirm){
      const confirmed=await state.mutate(()=>projectRequest<Project>(`/${value.id}/documents/analysis/confirm`,'POST',{revision:value.revision}),'产品卖点已确认，正在进入图需策划。');
      if(confirmed)window.location.hash=returnPlan?'#/planning?project='+encodeURIComponent(returnPlan)+'&stage=brief':'#/products?project='+confirmed.id+'&tab=plans&next=brief';
    }
  }
  async function saveAnswers(answers:AnswerInput[],apply:boolean){
    if(!project?.analysis_questions)return false;
    let current=project;
    if(answersDirty){
      const saved=await state.mutate(()=>projectRequest<Project>(`/${current.id}/analysis-answers`,'PUT',{
        revision:current.revision,document_id:current.analysis_questions!.document_id,answers}),'回答已保存。');
      if(!saved)return false;current=saved;setAnswersDirty(false);
    }
    if(apply){
      const submitted=await state.mutate(()=>projectRequest<Project>(`/${current.id}/stages/analysis`,'POST',{
        revision:current.revision,request_id:createRequestId(),apply_answers:true,planning_model:planner}),
        '已提交回答，正在更新产品分析；完成后请检查并确认。');
      return !!submitted;
    }
    return true;
  }
  async function analyze(resume=false,retryResearch=false){
    try{const body=new FormData();if(!resume&&!retryResearch)skill.append(body);const value=await state.run('analysis',instruction,{planning_model:planner,skill:resume||retryResearch?project?.skill:JSON.parse(String(body.get('skill'))),refresh_research:resume||retryResearch?false:refreshResearch,resume_analysis:resume,retry_research:retryResearch});if(value){setInstruction('');setRefreshResearch(false);}}
    catch(err){state.setError(err instanceof Error?err.message:'分析设置无效');}
  }
  return <div className="guided-studio"><ProjectFeedback error={error||state.error} notice={state.notice} loading={state.loading} busy={busy||state.busy} working={!!project?.busy} dirty={infoDirty||analysisDirty} updatedAt={project?.updated_at} onRefresh={()=>void state.refresh()}/>{project&&<TeamSourceNotice project={project}/>}
    {!id?<><div className="guided-toolbar guided-card-narrow"><div><h3>新建产品</h3><p>填写名称并上传现有资料。保存产品不调用模型，之后在同一详情页分析和确认卖点。</p></div><a className="button-secondary" href="#/products">返回产品列表</a></div><section className="guided-card guided-card-narrow"><fieldset disabled={busy}><div className="guided-form-grid"><label>产品名称<input required maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label><label>SKU（选填）<input maxLength={100} value={sku} onChange={e=>setSku(e.target.value)}/></label></div><label>产品说明<textarea rows={4} maxLength={12000} value={goal} onChange={e=>setGoal(e.target.value)} placeholder="补充产品事实、已知参数或需要注意的结构特点。"/></label><div className="material-upload-block"><span className="material-upload-title">产品参考资料</span><div className="material-uploader"><select aria-label="资料类型" title="资料类型" value={pendingKind} onChange={e=>setPendingKind(e.target.value)}>{['说明书','规格书','产品实拍','产品图','结构细节','其他'].map(kind=><option key={kind}>{kind}</option>)}</select></div><FileDropZone disabled={busy} accept=".pdf,.png,.jpg,.jpeg,.webp" hint="支持多个 PDF、PNG、JPG、WebP，每个不超过 200 MB；保存产品后上传。" onFiles={addFiles}/>{fileError&&<p className="feedback feedback-warning" role="alert">{fileError}</p>}</div>{files.map((entry,index)=>{const current=!!uploading&&index===0;return <div className={`pending-material${current?' pending-material-uploading':''}`} key={index} aria-busy={current}><span className="pending-name">{entry.file.name}{current?<small className="pending-badge pending-badge-busy"><span className="upload-spinner" aria-hidden="true"/>上传中…</small>:<small className="pending-badge">{uploading?'等待上传':'待上传'}</small>}</span><span className="pending-kind">{entry.kind}</span><button type="button" onClick={()=>setFiles(previous=>previous.filter((_,i)=>i!==index))}>移除</button></div>;})}{uploading&&<p className="upload-progress" role="status" aria-live="polite"><span className="upload-spinner" aria-hidden="true"/>正在上传资料 {Math.min(uploading.done+1,uploading.total)} / {uploading.total}，请保持页面打开…</p>}<div className="guided-actions form-actions-sticky">{files.length>0&&!uploading&&<small className="form-actions-note">已选 {files.length} 个文件 · {sizeText(files.reduce((sum,item)=>sum+item.file.size,0))}</small>}{!busy&&<a className="button-secondary" href="#/products">取消</a>}<button type="button" className="button-primary" disabled={!name.trim()} onClick={()=>void create()}>{busy?(uploading?`上传中 ${Math.min(uploading.done+1,uploading.total)}/${uploading.total}…`:'保存中…'):'保存产品'}</button>{created.current&&<a href={'#/products?project='+created.current.id}>打开已保存产品</a>}</div></fieldset></section></>:project&&<>
      <ProductIdentity key={project.id} project={project}/>
      <div className="guided-actions"><a className="button-secondary" href={'#/keywords?asin='+encodeURIComponent(project.research_settings?.own_asin||'')+'&marketplace='+encodeURIComponent(project.research_settings?.marketplace||'US')}>查询该产品的关键词排名 ↗</a></div>
      {project.can_edit===false&&<p className="feedback">团队共享产品，可查看资料并建立策划方案，修改请联系创建者。</p>}
      <nav className="workflow-subnav product-workspace-tabs" aria-label="产品资料导航"><div className="product-nav-owner"><a href="#/products">产品资料</a><span aria-hidden="true">/</span><strong>{project.title}</strong></div><a href={'#/products?project='+project.id+'&tab=materials'} aria-current={!showingPlans?'page':undefined}>产品资料与卖点</a><a href={'#/products?project='+project.id+'&tab=plans'} aria-current={showingPlans?'page':undefined}>该产品的图片策划</a></nav>
      {showingPlans&&<ProductPlanList project={project} blocked={infoDirty||analysisDirty||researchDirty||answersDirty} continueToBrief={params.get('next')==='brief'}/>}
      <div hidden={showingPlans}>
      <CreationFlow project={project} current={tab==='analysis'||doc?'analysis':'materials'} dirty={infoDirty||analysisDirty||researchDirty||answersDirty} onStep={step=>focusSection(step==='materials'?'product-materials':'product-analysis')}/>
      {!doc&&<WorkflowNext title="产品资料已保存，下一步提炼卖点" description="核对说明书、实拍及产品说明后，在分析区域选择模型并开始分析。" label="前往产品分析" onClick={()=>focusSection('product-analysis')} disabled={locked||infoDirty||analysisDirty||researchDirty}/>}
      {doc?.confirmed_at&&!analysisDirty&&!infoDirty&&<div className="workflow-next"><div><strong>产品卖点已确认</strong><p>进入该产品的图片策划，选择已有方案，或新建不同渠道、风格的方案。</p></div><a className="button-primary" href={'#/products?project='+project.id+'&tab=plans'}>选择或新建图片策划 →</a></div>}
      <div className="product-inputs">
      <section className="guided-card" id="product-info"><header><h3>产品信息</h3></header><fieldset disabled={locked}><div className="guided-form-grid"><label>产品名称<input maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label><label>SKU<input maxLength={100} value={sku} onChange={e=>setSku(e.target.value)}/></label></div><label>产品说明<textarea rows={4} maxLength={12000} value={goal} onChange={e=>setGoal(e.target.value)}/></label><button type="button" className="button-secondary" disabled={!infoDirty} onClick={()=>void saveInfo()}>保存产品信息</button></fieldset></section>
      <ProjectMaterials id="product-materials" project={project} locked={locked||infoDirty||analysisDirty} onUpload={(items,kind,onProgress)=>state.mutate(()=>uploadProjectMaterials(project,items,kind,onProgress),'资料已保存，需重新确认分析结果。')} onRemove={materialId=>void state.mutate(()=>projectRequest<Project>(`/${project.id}/materials/${materialId}?revision=${project.revision}`,'DELETE'),'资料已移除。')}/>
      </div>
      <ProductResearch project={project} locked={locked||infoDirty||analysisDirty||answersDirty} onDirty={setResearchDirty} refresh={refreshResearch} onRefresh={setRefreshResearch} onRetry={()=>void analyze(false,true)} retryDisabled={!planner||researchDirty} onSave={settings=>state.mutate(()=>projectRequest<Project>(`/${project.id}/research-settings`,'PUT',{revision:project.revision,settings}),'调研设置已保存，下次产品分析将按此范围执行。')}/>
      <section className="guided-card" id="product-analysis" tabIndex={-1}><header><h3>产品分析与卖点</h3>{doc&&<span>版本 {doc.version} · {doc.confirmed_at&&!analysisDirty?'已确认':'待确认'}</span>}</header>
        <AnalysisProgress project={project} disabled={locked||infoDirty||analysisDirty||researchDirty||answersDirty||!planner||!skill.ready} onResume={()=>void analyze(true)}/>
        <div className="analysis-model">
          <span>分析模型</span>
          {config&&config.model_names.length>0?<select value={planner} disabled={locked} aria-label="分析模型" onChange={e=>{plannerTouched.current=true;setPlanner(e.target.value);}}><option value="">请选择模型</option>{config.model_names.map(model=><option key={model}>{model}</option>)}</select>:configLoading?<strong>正在读取模型…</strong>:<a className="analysis-model-link is-empty" href="#/settings">未配置模型，去配置 →</a>}
          <small>用于读取全部资料并提炼事实与卖点，后续策划默认沿用。</small>
        </div>
        <details className="workflow-options"><summary>技能设置 · {skill.mode==='manual'?`已指定 ${skill.selectedIds.length} 个技能`:'自动匹配'}</summary><p>AI 按产品分析任务选择适用技能，不需要每次手动指定。</p><CreationSkillPicker/></details>
        <label>本轮分析要求<textarea rows={3} maxLength={12000} value={instruction} disabled={locked} onChange={e=>setInstruction(e.target.value)} placeholder="例如：核对说明书与实拍中的结构，区分已知事实、候选卖点和待确认参数。"/></label>
        {infoDirty&&<p className="feedback feedback-warning">产品信息尚未保存，先保存再分析。</p>}
        {!locked&&(!project.materials.length&&!goal.trim())&&<p className="action-prerequisite">先上传产品资料，或填写并保存产品说明，再开始分析。</p>}
        {!locked&&!configLoading&&!planner&&<p className="action-prerequisite">请选择分析模型；没有可选模型时，先到<a href="#/settings">个人模型配置</a>添加。</p>}
        {!locked&&!skill.ready&&<p className="action-prerequisite">制作技能尚未就绪，可展开上方“技能设置”检查，或到<a href="#/skills">技能库</a>添加并启用。</p>}
        {analysisDirty&&<p className="action-prerequisite">分析结果有未保存修改，先保存或确认结果，再重新分析。</p>}
        {researchDirty&&<p className="action-prerequisite">市场调研范围有未保存修改，请先保存调研设置。</p>}
        {answersDirty&&<p className="action-prerequisite">待确认问题有未保存回答，请先保存回答或根据回答更新卖点。</p>}
        <div className="guided-actions"><button type="button" className="button-primary" disabled={locked||infoDirty||analysisDirty||researchDirty||answersDirty||!planner||!skill.ready||(!project.materials.length&&!goal.trim())} onClick={()=>void analyze()}>{project.busy?'正在分析…':project.research_settings?.enabled?'调研并提炼产品卖点':doc?'按要求重新分析':'分析产品，提炼卖点'}</button></div>
        <AnalysisQuestions project={project} locked={locked||infoDirty||analysisDirty||researchDirty} canApply={!!planner} onDirty={setAnswersDirty} onSave={saveAnswers}/>
        {analysis.market_summary&&<div className="research-market-summary"><h4>市场与买家需求洞察</h4><p style={{whiteSpace:'pre-wrap'}}>{analysis.market_summary}</p></div>}
        {!!analysis.ranked_selling_points?.length&&<SellingPointRanking points={analysis.ranked_selling_points} report={analysis.research_snapshot} materials={project.materials} projectId={project.id} locked={locked||answersDirty} onChange={points=>{setAnalysis(previous=>({...previous,ranked_selling_points:points,selling_points:rankedPointsText(points)}));setAnalysisDirty(true);}}/>}
        {analysis.research_snapshot&&<ResearchEvidence report={analysis.research_snapshot}/>}
        {!analysis.research_snapshot&&project.market_research&&<><p className="feedback feedback-warning">调研资料已保留，尚未绑定到当前分析。完成本轮分析后，再确认卖点。</p><ResearchEvidence report={project.market_research}/></>}
        {marketPending&&<p className="action-prerequisite">以下资料卖点已保存，评论分析尚未完成，请点击“继续未完成分析”。如要采用人工结论，可编辑并保存新的卖点版本。</p>}
        {(doc||analysisDirty)&&<fieldset disabled={locked||answersDirty}>{([{key:'facts',label:'产品事实与来源'},{key:'selling_points',label:'候选卖点与依据'},{key:'questions',label:'待确认问题原文（手动编辑）'}] as const).map(field=><label key={field.key}>{field.label}<textarea rows={field.key==='questions'?3:7} value={analysis[field.key]} onChange={e=>{setAnalysis(previous=>({...previous,[field.key]:e.target.value}));setAnalysisDirty(true);}}/></label>)}<div className="guided-actions"><button type="button" className="button-secondary" disabled={!analysisDirty} onClick={()=>void saveAnalysis(false)}>保存修改</button><button type="button" className="button-primary" disabled={marketPending||infoDirty||researchDirty||!analysis.facts.trim()||!analysis.selling_points.trim()} onClick={()=>void saveAnalysis(true)}>确认卖点并进入图需策划</button></div></fieldset>}
        {!doc&&!analysisDirty&&<details><summary>手动录入已确认的产品事实和卖点</summary><button type="button" disabled={locked} onClick={()=>setAnalysisDirty(true)}>开始填写</button></details>}
      </section>
      {doc?.confirmed_at&&!analysisDirty&&!infoDirty&&!researchDirty&&<WorkflowNext title="卖点已确认，下一步建立图片策划" description="在当前产品下选择已有方案，或创建新的套图、A+方案。" label="选择或新建图片策划" href={'#/products?project='+project.id+'&tab=plans'}/>}
      <p className="section-divider">后续参考 · 用于之后的策划与直接创作</p>
      <ProductExperience productId={project.id} readOnly={project.can_edit===false}/>
      {hasRecords&&<p className="section-divider">记录 · 仅供追溯</p>}
      <ProjectLog project={project} stages={['analysis']}/><ProjectHistory project={project} stages={['analysis']}/>
      </div>
    </>}
  </div>;
}
