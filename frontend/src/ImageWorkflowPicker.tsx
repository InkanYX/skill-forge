import { useEffect, useState } from 'react';
import { projectRequest } from './creationProjectApi';
import './image-workflows.css';

export type WorkflowSelection = {mode:'isolated';workflow:string;options:Record<string,string>;allow_auto:false};
interface Choice {id:string;description:string}
interface Workflow {id:string;name:string;description:string;steps:string[];defaults:Record<string,string>;directions?:Choice[];layouts?:Choice[];styles?:Choice[];templates?:{id:string;name:string;variants:Choice[]}[]}
const names:Record<string,string>={
  'linear-progression':'线性流程','binary-comparison':'双向对比','comparison-matrix':'对比矩阵','hierarchical-layers':'分层结构','tree-branching':'树状分支','hub-spoke':'中心辐射','structural-breakdown':'结构拆解','bento-grid':'便当网格','iceberg':'冰山模型','bridge':'桥梁连接','funnel':'漏斗','isometric-map':'等距地图','dashboard':'数据仪表盘','periodic-table':'周期表','comic-strip':'漫画分镜','story-mountain':'故事山线','jigsaw':'拼图','venn-diagram':'韦恩图','winding-roadmap':'曲线路线图','circular-flow':'循环流程','dense-modules':'密集模块',
  'craft-handmade':'手绘纸艺','claymation':'黏土动画','kawaii':'可爱萌系','storybook-watercolor':'绘本水彩','chalkboard':'黑板粉笔','cyberpunk-neon':'赛博霓虹','bold-graphic':'大胆平面','aged-academia':'复古学术','corporate-memphis':'孟菲斯插画','technical-schematic':'技术示意','origami':'折纸','pixel-art':'像素艺术','ui-wireframe':'界面线框','subway-map':'地铁线路','ikea-manual':'说明书图解','knolling':'整齐平铺','lego-brick':'积木风','pop-laboratory':'波普实验室','morandi-journal':'莫兰迪手账','retro-pop-grid':'复古波普网格','hand-drawn-edu':'手绘教学','retro-popup-pop':'复古立体波普',
};
const label=(id:string)=>names[id]||id;
export function workflowSelection(value:Record<string,unknown>|undefined):WorkflowSelection|null{
  return value?.mode==='isolated'?value as unknown as WorkflowSelection:null;
}
export function WorkflowSummary({value}:{value:WorkflowSelection}){
  const baoyu=value.workflow==='baoyu-infographic';const o=value.options;
  if(value.workflow==='ecom-details-image'&&o.scope==='single')return <section className="image-workflow-summary" aria-label="单张设计配置"><span className="image-workflow-kicker">ECOM / SINGLE IMAGE</span><strong>ecom · 单张商品图</strong><p>{o.template==='auto'?'AI 根据本张目的、产品特性与要求推荐模板':o.template} · {o.template==='auto'?'设计方案中查看推荐理由':o.variant||'模板默认'} · {o.canvas}</p><small>确认本张设计 → 确认提示词 → 生成与修改。只加载 ecom 技能，每项固定一张。</small></section>;
  if(value.workflow==='premium-listing-experimental')return <section className="image-workflow-summary" aria-label="独立 Skill 制作配置"><span className="image-workflow-kicker">LISTING / EXPERIMENT</span><strong>商品套图 · 实验版</strong><p>1:1 商品套图 · {{auto:'按内容推荐',immersive:'沉浸场景',editorial:'品牌杂志',cinematic:'叙事摄影',technical:'结构证据',minimal:'克制精致',informative:'信息叙事'}[o.direction||'auto']} · 逐张独立设计</p><small>复用已确认卖点 → 确认逐张图需 → 确认完整提示词 → 生成比较。仅此方案使用实验版；如需回到原流程，请新建方案。</small></section>;
  return <section className="image-workflow-summary" aria-label="独立 Skill 制作配置"><span className="image-workflow-kicker">独立制作方式</span><strong>{baoyu?'宝玉 · 信息图':'ecom · 商品视觉'}</strong>
    <p>{baoyu?`${label(o.layout)} × ${label(o.style)} · ${o.canvas}`:`${o.template==='auto'?'AI 按每张职责选模板':o.template} · ${o.template==='auto'?'可逐张手动调整':o.variant||'模板默认'} · ${{visual:'视觉吸引',pain:'痛点解决',emotional:'情感体验'}[o.driver]} · ${{listing:'商品套图',detail:'详情图片',a_plus:'A+'}[o.output]}`}</p>
    <small>{baoyu?'整理内容 → 确认信息结构与标签 → 确认提示词 → 生成':'AI 逐张匹配模板 → 核对或修改设计 → 确认提示词 → 生成'}。仅加载此 Skill；如需换制作方式，请新建方案。</small>
  </section>;
}

export default function ImageWorkflowPicker({value,onChange}:{value:WorkflowSelection|null;onChange:(value:WorkflowSelection|null)=>void}){
  const [catalog,setCatalog]=useState<Workflow[]>([]);const [error,setError]=useState('');
  const [saved,setSaved]=useState<Record<string,Record<string,string>>>({});
  useEffect(()=>{let alive=true;projectRequest<Workflow[]>('/workflows').then(items=>{if(alive){setCatalog(items);setError('');}}).catch(err=>{if(alive)setError(err.message);});return()=>{alive=false;};},[]);
  const selected=catalog.find(item=>item.id===value?.workflow);const options=value?.options||{};
  function choose(id:string){
    if(value)setSaved(previous=>({...previous,[value.workflow]:value.options}));
    const item=catalog.find(row=>row.id===id);
    onChange(item?{mode:'isolated',workflow:id,options:saved[id]||{...item.defaults},allow_auto:false}:null);
  }
  function update(patch:Record<string,string>){if(value)onChange({...value,options:{...value.options,...patch}});}
  const template=selected?.templates?.find(item=>item.id===options.template);
  return <section className="image-workflow-picker" aria-label="选择图片制作方式">
    <div className="image-workflow-heading"><div><span className="image-workflow-kicker">CREATIVE METHODS</span><h3>选择这次的制作方式</h3></div><p>每套方案独立保存自己的方法与选择。</p></div>
    <div className="image-workflow-methods" role="radiogroup" aria-label="制作方式">
      <button type="button" role="radio" aria-checked={!value} className={!value?'active':''} onClick={()=>choose('')}><span className="image-workflow-number">01 / ORIGINAL</span><strong>原有商品图流程</strong><span>沿用当前技能设置、A+ 和已有策划方式。</span></button>
      {catalog.map((item,index)=><button type="button" role="radio" aria-checked={value?.workflow===item.id} className={value?.workflow===item.id?'active':''} onClick={()=>choose(item.id)} key={item.id}><span className="image-workflow-number">0{index+2} / {item.id==='premium-listing-experimental'?'EXPERIMENT':index===0?'INFOGRAPHIC':'ECOMMERCE'}</span><strong>{item.name}</strong><span>{item.description}</span></button>)}
    </div>
    {error&&<p role="alert">新增制作方式暂时无法读取：{error}。原有流程仍可使用。</p>}
    {selected&&<div className="image-workflow-config" key={selected.id}>
      <ol className="image-workflow-steps">{selected.steps.map((step,i)=><li key={step}><span>{i+1}</span>{step}</li>)}</ol>
      {selected.id==='baoyu-infographic'?<>
        <div className="image-workflow-split"><div><span className="image-workflow-kicker">STRUCTURE × EXPRESSION</span><h4>先组织信息，再选择表达</h4><p>布局决定内容之间的关系，画风决定图形与文字语言。两者分别选择，共同写入图需和提示词。</p><div className="image-workflow-motif" aria-hidden="true"><i/><i/><i/><i/><i/></div></div>
          <div className="guided-form-grid"><label>信息布局<select value={options.layout} onChange={e=>update({layout:e.target.value})}>{selected.layouts?.map(item=><option value={item.id} key={item.id}>{label(item.id)}</option>)}</select><small>{selected.layouts?.find(x=>x.id===options.layout)?.description}</small></label>
          <label>视觉画风<select value={options.style} onChange={e=>update({style:e.target.value})}>{selected.styles?.map(item=><option value={item.id} key={item.id}>{label(item.id)}</option>)}</select><small>{selected.styles?.find(x=>x.id===options.style)?.description}</small></label>
          <label>画布<select value={options.canvas} onChange={e=>update({canvas:e.target.value})}><option value="2400x1350">横版 16:9 · 2400×1350</option><option value="1350x2400">竖版 9:16 · 1350×2400</option><option value="2000x2000">方形 1:1 · 2000×2000</option></select></label></div></div>
        <label>待整理的信息内容<textarea rows={5} maxLength={12000} value={options.content} onChange={e=>update({content:e.target.value})} placeholder="粘贴需要图解的内容、对比项或流程。也可留空，使用该产品已确认的资料与卖点。"/></label>
        <p className="image-workflow-note">先检查图需中的信息分组和准确标签，再确认提示词；首张信息图也可以有标题。</p>
      </>:selected.id==='premium-listing-experimental'?<>
        <div className="image-workflow-split"><div><span className="image-workflow-kicker">CONSISTENT QUALITY / DISTINCT COMPOSITIONS</span><h4>每张独立设计，整套保持质感</h4><p>统一字体、图形语言与修图质感。场景、镜头、主体位置和文字布局根据每张内容选择，不固定模板或图序。</p></div><div><h4>从现有产品开始试作</h4><p>沿用已确认的产品资料与卖点。默认 2000×2000，首图无字、无人，可搭配适用的无品牌用途道具。</p><p>A+ 请继续使用原有商品图流程；实验版不会改变已有方案。</p></div></div>
        <label>实验版视觉方向<select value={options.direction||'auto'} onChange={e=>update({direction:e.target.value})}>{selected.directions?.map(item=><option key={item.id} value={item.id}>{item.description}</option>)}</select><small>每个方向会加载对应的设计指引，展开为实际构图、光线和排版；不固定场景或全套版式。</small></label>
        <label>本轮视觉方向<textarea rows={4} maxLength={4000} value={options.campaign||''} onChange={e=>update({campaign:e.target.value})} placeholder="描述你希望的场景、摄影或排版方向，也可留空让 AI 提议。每张可以使用不同构图，不会固定左图右文或相同卡片。"/></label>
        <p className="image-workflow-note">先检查逐张图需，再确认完整提示词。建议先选一张代表图比较效果；不会自动付费生成。</p>
      </>:<>
        <div className="image-workflow-split"><div><span className="image-workflow-kicker">PURPOSE → TEMPLATE → DESIGN</span><h4>先明确每张目的，再选择表达</h4><p>默认由 AI 根据场景、材质、结构、尺寸等职责逐张选择模板与变体。生成图需后可查看理由，也可单独改选。字体与品牌质感协调，构图不必相同。</p><div className="image-workflow-motif ecom" aria-hidden="true"><i/><i/><i/></div></div>
          <div className="guided-form-grid"><label>模板选择方式<select value={options.template||'auto'} onChange={e=>update({template:e.target.value,variant:''})}><option value="auto">AI 按每张图的目的自动选择（推荐）</option>{selected.templates?.map(item=><option value={item.id} key={item.id}>{item.name}</option>)}</select></label>
          <label>默认模板变体<select disabled={options.template==='auto'} value={options.variant} onChange={e=>update({variant:e.target.value})}><option value="">{options.template==='auto'?'由 AI 逐张选择':'采用模板默认'}</option>{template?.variants.map(item=><option value={item.id} key={item.id}>{item.description} · {item.id}</option>)}</select></label>
          <label>转化目标<select value={options.driver} onChange={e=>update({driver:e.target.value})}><option value="visual">视觉吸引 · 先让人停下来</option><option value="pain">痛点解决 · 解释购买理由</option><option value="emotional">情感体验 · 呈现理想生活</option></select></label>
          <label>交付用途<select value={options.output} onChange={e=>update({output:e.target.value})}><option value="detail">详情图片 · 2:3</option><option value="listing">商品套图 · 1:1，首张无字</option><option value="a_plus">A+ 横版 · 1464×600</option></select></label></div></div>
        <label>品牌风格偏好（可选）<textarea rows={4} maxLength={4000} value={options.campaign} onChange={e=>update({campaign:e.target.value})} placeholder="例如：深绿色与暖白，克制的杂志字体，自然侧光；各图保持色调，使用不同景别。留空时 AI 先在图需中提出 Style Lock，供你确认。"/></label>
        <p className="image-workflow-note">无需预先决定风格。先让 AI 逐张设计，再检查或改选各图模板；手动选择后会重新完善对应设计，确认后才写提示词。</p>
      </>}
    </div>}
  </section>;
}
