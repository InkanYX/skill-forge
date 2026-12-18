import { useEffect, useRef, useState, type FormEvent } from 'react';
import { projectRequest, type Project, type DocumentContent, type Shot } from './creationProjectApi';
import { imageConfigRequest, type ImageConfiguration } from './imageConfigApi';
import { useCreationProject, useUnsavedChanges, uploadProjectMaterials } from './useCreationProject';
import { ProjectFeedback, ProjectMaterials, ProjectLog, ProjectHistory } from './ProjectParts';
import { PlanContext } from './ProductPlans';
import { WorkflowSummary, type WorkflowSelection } from './ImageWorkflowPicker';
import { isEcomSingle, projectDestination, projectStatus } from './projectProgress.mjs';
import { formatTaskTime } from './imageTaskApi';
import BriefReader from './BriefReader';
import ShotDesignPanel from './ShotDesignPanel';
import ProductionCardPanel from './ProductionCardPanel';
import VisualConceptPanel from './VisualConceptPanel';
import EvidencePages from './EvidencePages';
import ImageProduction from './ImageProduction';
import './ecom-single.css';

const purposes = [
  {id:'feature',name:'功能卖点',description:'聚焦一个购买理由，用画面说明价值。',template:'11-infographic',symbol:'↗'},
  {id:'lifestyle',name:'场景展示',description:'让产品融入真实的使用环境与生活。',template:'02-lifestyle-scene',symbol:'◒'},
  {id:'structure',name:'结构细节',description:'展示连接、部件与关键结构的真实细节。',template:'04-detail-macro',symbol:'⊞'},
  {id:'dimensions',name:'尺寸规格',description:'清楚呈现有资料依据的尺寸和空间关系。',template:'13-size-spec',symbol:'↔'},
  {id:'comparison',name:'对比说明',description:'对照已确认的状态或属性，不编造差异。',template:'11-infographic',symbol:'⇄'},
  {id:'steps',name:'使用步骤',description:'把安装或使用过程组织成清楚的指引。',template:'11-infographic',symbol:'≡'},
  {id:'material',name:'材质工艺',description:'用近景和光线表达纹理、表面与工艺。',template:'04-detail-macro',symbol:'◈'},
  {id:'hero',name:'纯产品展示',description:'完整展示真实产品，不添加文字和标签。',template:'01-hero-image',symbol:'◇'},
  {id:'custom',name:'自定义',description:'自行描述这一张想讲什么、如何呈现。',template:'12-creative-concept',symbol:'✳'},
];
interface Template {id:string;name:string;variants:{id:string;description:string}[]}
interface Workflow {id:string;templates?:Template[]}
const message=(error:unknown)=>error instanceof Error?error.message:'请求失败，请重试。';
const href=(id:string,stage='brief')=>`#/ecom-single?project=${encodeURIComponent(id)}&stage=${stage}`;

export default function EcomSingle({route}:{route:string}) {
  const params=new URLSearchParams(route.split('?')[1]);const id=params.get('project');
  return <section className="ecom-single"><div className="section-heading"><div><p className="eyebrow">ECOM / SINGLE IMAGE STUDIO</p><h2>单张商品图设计</h2></div><a className="button-secondary" href={id||params.has('new')?'#/ecom-single':'#/ecom-single?new=1'}>{id||params.has('new')?'返回单图记录':'新建单张设计'}</a></div>
    {id?<SingleEditor key={id} id={id} route={route}/>:<SingleStart key={route} creating={params.has('new')||params.has('product')} product={params.get('product')||''}/>}
  </section>;
}

function SingleStart({creating,product}:{creating:boolean;product:string}) {
  const [products,setProducts]=useState<Project[]>([]);const [records,setRecords]=useState<Project[]>([]);const [templates,setTemplates]=useState<Template[]>([]);
  const [config,setConfig]=useState<ImageConfiguration|null>(null);const [source,setSource]=useState(product);const [title,setTitle]=useState('');
  const [purpose,setPurpose]=useState('feature');const [template,setTemplate]=useState('auto');const [variant,setVariant]=useState('');
  const [canvas,setCanvas]=useState('2000x2000');const [driver,setDriver]=useState('visual');const [goal,setGoal]=useState('');const [selling,setSelling]=useState('');
  const [style,setStyle]=useState('');const [language,setLanguage]=useState('英语');const [market,setMarket]=useState('');const [planner,setPlanner]=useState('');
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [loading,setLoading]=useState(true);const [attempt,setAttempt]=useState(0);
  const submitting=useRef(false);
  useUnsavedChanges(creating&&!!(title||goal||selling||style));
  useEffect(()=>{let alive=true;setLoading(true);setError('');
    Promise.all([projectRequest<Project[]>('?kind=product&ready=true'),projectRequest<Project[]>('?kind=plan'),projectRequest<Workflow[]>('/workflows'),imageConfigRequest<ImageConfiguration|null>()]).then(([p,r,w,c])=>{
      if(!alive)return;setProducts(p);setRecords(r.filter(isEcomSingle));setTemplates(w.find(item=>item.id==='ecom-details-image')?.templates||[]);setConfig(c);setPlanner(c?.planning_model_name||'');
    }).catch(err=>{if(alive)setError(message(err));}).finally(()=>{if(alive)setLoading(false);});return()=>{alive=false;};
  },[attempt]);
  const selected=templates.find(item=>item.id===template);
  async function create(event:FormEvent) {
    event.preventDefault();if(submitting.current)return;submitting.current=true;setBusy(true);setError('');
    const selectedPurpose=purposes.find(item=>item.id===purpose)!;
    const skill:WorkflowSelection={mode:'isolated',workflow:'ecom-details-image',allow_auto:false,
      options:{scope:'single',purpose,template,variant,driver,output:'detail',canvas,campaign:style}};
    try {const saved=await projectRequest<Project>('','POST',{title:title.trim(),kind:'plan',source_product_id:source,image_count:1,
      planning_model:planner,goal:`单张商品图 · ${selectedPurpose.name}\n${goal}`,style,selected_selling_points:selling,market,language,skill});
      window.location.hash=href(saved.id);
    } catch(err) {setError(message(err));} finally {submitting.current=false;setBusy(false);}
  }
  return <>
    <div className="ecom-intro"><div><span className="image-workflow-kicker">ONE IMAGE. ONE CLEAR IDEA.</span><h3>把一个购买理由，<br/>设计成一张好图。</h3><p>选择用途，关联产品资料，让 ecom 为这一张安排内容、镜头、光线与排版。每张独立保存，确认设计和提示词后再生成。</p></div><ol><li><b>01</b>选择用途与产品</li><li><b>02</b>确认单张设计</li><li><b>03</b>确认提示词并出图</li></ol></div>
    {error&&<p className="feedback feedback-error" role="alert">{error}<button type="button" disabled={busy||loading} onClick={()=>setAttempt(v=>v+1)}>重新读取</button></p>}
    {loading&&<p role="status">正在读取产品、模板与设计记录…</p>}
    {creating?<form onSubmit={event=>void create(event)}><fieldset disabled={busy||loading}>
      <section className="guided-card"><div className="ecom-card-heading"><span>01 / PURPOSE</span><h3>这一张，你想展示什么？</h3></div><div className="ecom-purpose-grid" role="radiogroup" aria-label="图片用途">{purposes.map(item=><button type="button" key={item.id} role="radio" aria-checked={purpose===item.id} className={purpose===item.id?'is-selected':''} onClick={()=>{setPurpose(item.id);setTemplate('auto');setVariant('');}}><i aria-hidden="true">{item.symbol}</i><strong>{item.name}</strong><span>{item.description}</span></button>)}</div></section>
      <section className="guided-card"><div className="ecom-card-heading"><span>02 / PRODUCT & BRIEF</span><h3>带上资料，明确这一张的重点</h3></div><div className="guided-form-grid"><label>设计名称<input required maxLength={120} value={title} onChange={e=>setTitle(e.target.value)} placeholder="例如：靠墙车棚 · 屋面材质细节"/></label><label>所属产品<select required value={source} onChange={e=>setSource(e.target.value)}><option value="">选择卖点已确认的产品</option>{products.map(item=><option key={item.id} value={item.id}>{item.title}</option>)}</select><small>复用该产品的说明书、图片和已确认卖点。</small></label></div>
        {!products.length&&!loading&&<p className="feedback feedback-warning">请先到<a href="#/products">产品资料</a>建立产品并确认卖点。</p>}
        <label>本张画面需求<textarea required rows={4} maxLength={10000} value={goal} onChange={e=>setGoal(e.target.value)} placeholder="例如：近距离展示金属屋面的板肋、接缝和表面反射；右侧留出简短文字的位置，不做整套介绍。"/></label><label>本张重点卖点<textarea rows={3} maxLength={8000} value={selling} onChange={e=>setSelling(e.target.value)} placeholder="填写要强调的已确认卖点或卖点编号；留空时围绕本张用途选择。"/></label>
      </section>
      <section className="guided-card"><div className="ecom-card-heading"><span>03 / ART DIRECTION</span><h3>选择表达方式</h3></div><div className="guided-form-grid">
        <label>ecom 设计模板<select value={template} onChange={e=>{setTemplate(e.target.value);setVariant('');}}><option value="auto">AI 根据本张目的、产品特性和要求推荐（默认）</option>{templates.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select><small>选择 AI 推荐后，编写设计时会结合已确认产品资料、本张需求与风格要求匹配实际模板，并在方案中说明理由；也可手动指定。</small></label>
        <label>模板专属变体<select disabled={template==='auto'} value={variant} onChange={e=>setVariant(e.target.value)}><option value="">{template==='auto'?'由 AI 根据本张需求推荐':'模板默认'}</option>{selected?.variants.map(item=><option key={item.id} value={item.id}>{item.description}</option>)}</select></label>
        <label>画布尺寸<select value={canvas} onChange={e=>setCanvas(e.target.value)}><option value="2000x2000">方形 · 2000×2000</option><option value="1600x2400">竖版 · 1600×2400</option><option value="2400x1350">横版 · 2400×1350</option><option value="1464x600">宽幅 · 1464×600</option></select></label>
        <label>表达重点<select value={driver} onChange={e=>setDriver(e.target.value)}><option value="visual">视觉吸引</option><option value="pain">痛点解决</option><option value="emotional">情感体验</option></select></label>
        <label>上图文案语言<input value={language} maxLength={80} onChange={e=>setLanguage(e.target.value)}/></label><label>站点 / 渠道<input value={market} maxLength={120} onChange={e=>setMarket(e.target.value)} placeholder="例如：Amazon 美国站"/></label>
      </div><label>本张风格与排版<textarea rows={4} maxLength={4000} value={style} onChange={e=>setStyle(e.target.value)} placeholder="描述构图、场景、光线、配色和文字风格；也可以留空，让 AI 提议。"/></label>
      <details><summary>策划模型</summary><label>使用的模型<select value={planner} onChange={e=>setPlanner(e.target.value)}><option value="">请选择</option>{config?.model_names.map(model=><option key={model}>{model}</option>)}</select></label><a href="#/settings">管理个人模型配置</a></details>
      <div className="stage-actions"><p>本次建立 1 张设计 · 仅加载 ecom 技能 · 创建时不调用生图接口</p><button className="button-primary" disabled={!source||!products.some(p=>p.id===source)||!title.trim()||!goal.trim()||!planner||(template!=='auto'&&!selected)}>{busy?'正在建立…':'建立单张设计 →'}</button></div></section>
    </fieldset></form>:<section className="guided-card"><header><div><h3>我的单张设计 <small>{records.length} 项</small></h3><p>每项独立保存设计、提示词与图片版本。</p></div><button type="button" disabled={loading} onClick={()=>setAttempt(v=>v+1)}>刷新记录</button></header><div className="workflow-record-table">{records.map(item=><a key={item.id} href={projectDestination(item)}><div><strong>{item.title}</strong><small>{item.source?.title} · {purposes.find(p=>p.id===(item.skill.options as Record<string,string>)?.purpose)?.name}</small></div><span>{item.busy?'执行中':({brief:'单张设计',prompts:'提示词',images:'生图与结果'} as Record<string,string>)[item.stage]||projectStatus(item).label}</span><time>{formatTaskTime(item.updated_at)}</time></a>)}</div>{!loading&&!records.length&&<div className="stage-empty"><strong>从一张有明确目的的商品图开始</strong><p>点击右上角“新建单张设计”，选择这一张要表达的内容。</p></div>}</section>}
  </>;
}

function SingleEditor({id,route}:{id:string;route:string}) {
  const state=useCreationProject(id);const {project}=state;const requested=new URLSearchParams(route.split('?')[1]).get('stage');
  const stage=requested==='images'&&project?.documents.prompts?.confirmed_at?'images':requested==='prompts'&&project?.documents.brief?.confirmed_at?'prompts':'brief';
  const doc=stage==='images'?null:project?.documents[stage];
  const [draft,setDraft]=useState<DocumentContent>({});const [dirty,setDirty]=useState(false);const [editing,setEditing]=useState(false);const [instruction,setInstruction]=useState('');
  useUnsavedChanges(dirty||!!instruction.trim());
  useEffect(()=>{setDraft(structuredClone(doc?.content||{}));setDirty(false);setEditing(false);setInstruction('');},[doc?.id,stage]);
  const locked=state.locked;const ready=stage==='brief'?!!project?.documents.analysis?.confirmed_at:!!project?.documents.brief?.confirmed_at;
  function change(value:DocumentContent){setDraft(value);setDirty(true);}
  function changeShot(patch:Partial<Shot>){change({...draft,shots:draft.shots?.map((shot,index)=>index===0?{...shot,...patch}:shot)});}
  async function save(confirm=false) {
    if(!project||stage==='images')return;let value=project;
    if(dirty){const saved=await state.mutate(()=>projectRequest<Project>(`/${value.id}/documents/${stage}`,'PUT',{revision:value.revision,content:draft}),'修改已保存。');if(!saved)return;value=saved;setDirty(false);}
    if(confirm){const saved=await state.mutate(()=>projectRequest<Project>(`/${value.id}/documents/${stage}/confirm`,'POST',{revision:value.revision}),'已确认，进入下一步。');if(saved)window.location.hash=href(id,stage==='brief'?'prompts':'images');}
  }
  async function run(){if(stage==='images')return;const saved=await state.run(stage,instruction,stage==='brief'?{brief_mode:doc?'optimize':'replan'}:{});if(saved)setInstruction('');}
  if(project&&!isEcomSingle(project))return <section className="guided-card"><p role="alert">该记录不是 ecom 单张设计，请从原入口继续。</p><a href={projectDestination(project)}>打开原策划 →</a></section>;
  if(stage==='images'&&project)return <ImageProduction key={id} id={id}/>;
  return <div className="guided-studio"><ProjectFeedback error={state.error} notice={state.notice} loading={state.loading} busy={state.busy} working={project?.busy} dirty={dirty} updatedAt={project?.updated_at} onRefresh={()=>void state.refresh()}/>{project&&<>
    <PlanContext project={project} current="ecom 单张设计"/><WorkflowSummary value={project.skill as unknown as WorkflowSelection}/>
    <nav className="workflow-subnav" aria-label="单张设计步骤">{(['brief','prompts','images'] as const).map((step,i)=><button type="button" key={step} aria-current={stage===step?'step':undefined} disabled={dirty||step==='prompts'&&!project.documents.brief?.confirmed_at||step==='images'&&!project.documents.prompts?.confirmed_at} onClick={()=>{window.location.hash=href(id,step);}}>{i+1}. {{brief:'单张设计',prompts:'图片提示词',images:'生成与结果'}[step]}</button>)}</nav>
    <section className="guided-card"><header><h3>{stage==='brief'?'本张设计方案':'本张完整提示词'}</h3>{doc&&<span>版本 {doc.version} · {doc.confirmed_at?'已确认':'待确认'}</span>}</header>
      {!ready&&<p className="feedback feedback-warning">请先确认产品卖点。</p>}
      {!doc&&<div className="stage-empty"><strong>{stage==='brief'?'围绕这一张，安排内容和视觉':'单张设计已确认，可以编写提示词'}</strong><p>可在下方补充要求，再点击编写。执行期间可离开，回到单图记录继续查看。</p></div>}
      {doc&&stage==='brief'&&!editing&&<BriefReader single content={draft} project={project}/>}
      <fieldset disabled={locked||!ready}>
        {doc&&stage==='brief'&&<button type="button" className="button-secondary" disabled={dirty} onClick={()=>setEditing(v=>!v)}>{editing?'返回阅读视图':'编辑本张设计'}</button>}
        {doc&&stage==='brief'&&editing&&<><label>设计思路<textarea rows={4} value={draft.planning_summary||''} onChange={e=>change({...draft,planning_summary:e.target.value})}/></label><label>视觉方向<textarea rows={4} value={draft.art_direction||''} onChange={e=>change({...draft,art_direction:e.target.value})}/></label>{draft.shots?.slice(0,1).map(shot=><div key={shot.id}>{(['name','objective','selling_point','content','layout','copy','notes'] as const).map((key,index)=><label key={key}>{['图片用途','展示目标','对应卖点','画面内容','构图排版','上图文案','注意事项'][index]}<textarea rows={3} value={shot[key]} onChange={e=>changeShot({[key]:e.target.value})}/></label>)}<label>输出尺寸<input value={shot.size} onChange={e=>changeShot({size:e.target.value})}/></label><ShotDesignPanel design={shot.design} onChange={design=>changeShot({design})}/><VisualConceptPanel value={shot.visual_concept} onChange={visual_concept=>changeShot({visual_concept})}/><ProductionCardPanel card={shot.production} materials={project.materials} onChange={production=>changeShot({production})}/><EvidencePages value={shot.evidence_pages} materials={project.materials} projectId={id} onChange={evidence_pages=>changeShot({evidence_pages})}/></div>)}</>}
        {doc&&stage==='prompts'&&draft.prompts?.map((item,index)=><label key={item.shot_id}>完整英文作图提示词<textarea rows={16} value={item.prompt} onChange={e=>change({...draft,prompts:draft.prompts?.map((p,i)=>i===index?{...p,prompt:e.target.value}:p)})}/><small>实际参考图沿用已确认的本张设计。</small></label>)}
        {doc&&<div className="stage-actions"><span>{dirty?'有未保存修改':doc.confirmed_at?'已确认':'核对后确认进入下一步'}</span><div className="guided-actions"><button type="button" disabled={!dirty} onClick={()=>void save()}>保存修改</button><button type="button" className="button-primary" disabled={!!doc.confirmed_at&&!dirty} onClick={()=>void save(true)}>{stage==='brief'?'确认设计 → 编写提示词':'确认提示词 → 进入生图'}</button>{doc.confirmed_at&&!dirty&&<a href={href(id,stage==='brief'?'prompts':'images')}>继续下一步 →</a>}</div></div>}
        <label>本轮补充或修改要求<textarea rows={4} maxLength={12000} value={instruction} onChange={e=>setInstruction(e.target.value)} placeholder="描述这一张要调整的内容、构图、光线或文字。"/></label><button type="button" className="button-primary" disabled={dirty||!ready} onClick={()=>void run()}>{project.busy?'正在编写…':stage==='brief'?doc?'按要求优化本张设计':'编写本张设计':doc?'按要求重写提示词':'编写本张提示词'}</button>
      </fieldset>
    </section>
    <details className="guided-card"><summary>本张需求与产品资料</summary><p className="workflow-preserve-lines">{project.settings.goal}</p><p className="workflow-preserve-lines">{project.settings.style}</p><p>重点卖点：{project.settings.selected_selling_points||'按本张用途选择'}</p><a href={'#/products?project='+project.source_product_id}>查看所属产品资料 →</a></details>
    <details><summary>补充风格参考</summary><ProjectMaterials styleOnly project={project} locked={locked||dirty} onUpload={(files,kind,progress)=>state.mutate(()=>uploadProjectMaterials(project,files,kind,progress),'参考图已保存。')} onRemove={materialId=>void state.mutate(()=>projectRequest<Project>(`/${id}/materials/${materialId}?revision=${project.revision}`,'DELETE'))}/></details>
    <ProjectLog project={project} stages={['brief','prompts']}/><ProjectHistory project={project} stages={['brief','prompts']}/>
  </>}</div>;
}
