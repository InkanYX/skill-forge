import {useEffect,useState} from 'react';
import type {CreativeMode,CreativeOptions,CreativeContract,VisualDirection} from './creationProjectApi';

export const creativeLabels:Record<CreativeMode,string>={precise:'精确执行',balanced:'平衡创意',exploratory:'大胆探索'};
export const defaultCreative:CreativeOptions={creative_mode:'balanced',creative_locked:'',creative_flexible:'',creative_direction_id:''};
const descriptions:Record<CreativeMode,string>={precise:'落实你指定的场景、构图与排版，补全细节。',balanced:'保留产品事实与目标，让 AI 自主设计场景、机位和排版。',exploratory:'先比较三个视觉概念，选定一个后生成完整图需。'};

export function CreativePlanning({value,onChange,directions,disabled,canExplore,onExplore,exploring,confirmedId,contextChanged,canConfirm,onConfirm}:{
  value:CreativeOptions;onChange:(value:CreativeOptions)=>void;directions:VisualDirection[];disabled:boolean;canExplore:boolean;onExplore:()=>void;exploring:boolean;
  confirmedId:string;contextChanged:boolean;canConfirm:boolean;onConfirm:(reuseChangedContext:boolean)=>void;
}){
 const [reuse,setReuse]=useState(false);
 useEffect(()=>setReuse(false),[contextChanged,value.creative_direction_id]);
 const selected=directions.find(item=>item.id===value.creative_direction_id);
 const confirmed=!!selected&&selected.id===confirmedId&&!contextChanged;
 return <section className="guided-card creative-planning" aria-label="策划自由度测试版">
  <header><div><small className="creative-eyebrow">CREATIVE LAB · 测试版</small><h3>给设计留多少空间？</h3></div><span className="creative-fact-badge">产品事实始终锁定</span></header>
  <fieldset disabled={disabled}><legend>策划自由度</legend><div className="creative-mode-grid">{(['precise','balanced','exploratory'] as const).map((mode,i)=><label className={'creative-mode'+(value.creative_mode===mode?' is-selected':'')} key={mode}>
    <input type="radio" name="creative-mode" checked={value.creative_mode===mode} onChange={()=>onChange({...value,creative_mode:mode})}/>
    <span className="creative-mode-index">0{i+1}</span><strong>{creativeLabels[mode]}</strong><small>{descriptions[mode]}</small>
  </label>)}</div>
  <div className="guided-form-grid creative-boundaries"><label>必须保留的视觉要求<textarea rows={3} maxLength={4000} value={value.creative_locked} onChange={e=>onChange({...value,creative_locked:e.target.value})} placeholder="例如：保留品牌蓝；第二张用正面视角。产品真实结构无需重复填写。"/></label>
    <label>允许自由设计的范围<textarea rows={3} maxLength={4000} value={value.creative_flexible} onChange={e=>onChange({...value,creative_flexible:e.target.value})} placeholder="例如：场景时段、机位、文字分区和图形表达可自主设计。"/></label></div>
  <p className="creative-note">Skill 继续约束产品准确性；示例构图与装饰作为可选方法。图需确认后，提示词严格执行选定设计。</p>
  {value.creative_mode==='exploratory'&&<div className="creative-exploration">
    <div className="creative-explore-heading"><div><strong>先选方向，再细化图需</strong><p>一次文本策划，提出三个方向。这里是文字提案，不会自动生成预览图片。</p></div><button type="button" className="button-secondary" disabled={!canExplore} onClick={onExplore}>{exploring?'正在探索…':directions.length?'重新探索三个方向':'探索三个视觉方向'}</button></div>
    {!!directions.length&&<div className="creative-direction-grid">{directions.map((item,i)=><article className={'creative-direction'+(value.creative_direction_id===item.id?' is-selected':'')} key={item.id}>
      <label><input type="radio" name="creative-direction" checked={value.creative_direction_id===item.id} onChange={()=>onChange({...value,creative_direction_id:item.id})}/><small>方向 0{i+1}</small><strong>{item.name}</strong><p>{item.concept}</p></label>
      <dl><dt>构图</dt><dd>{item.composition}</dd><dt>文字系统</dt><dd>{item.typography}</dd></dl>
      <details><summary>查看场景、代表画面与取舍</summary><dl><dt>场景</dt><dd>{item.scene}</dd><dt>代表画面 · 文字提案</dt><dd>{item.representative}</dd><dt>整套节奏</dt><dd>{item.rhythm}</dd><dt>取舍</dt><dd>{item.tradeoff}</dd></dl></details>
    </article>)}</div>}
    {!!directions.length&&<div className="creative-direction-confirmation">
      {contextChanged&&<div className="feedback feedback-warning"><p>产品资料或风格已有变化，请复核方向。可以继续沿用，无需重新探索。</p><label><input type="checkbox" checked={reuse} onChange={event=>setReuse(event.target.checked)}/>我已核对，按最新资料沿用所选方向</label></div>}
      <p role="status">{confirmed?`已确认并保存：${selected.name}。刷新后仍会保留。`:selected?`已选择：${selected.name}，请确认保存。`:'请选择一个方向，然后点击“确认此方向”。'}</p>
      <button type="button" className="button-primary" disabled={!canConfirm||!selected||confirmed||contextChanged&&!reuse} onClick={()=>onConfirm(reuse)}>{confirmed?'方向已确认':'确认此方向'}</button>
      <p className="creative-note">确认后，在右侧“本轮策划要求”生成完整图需；可以补充要求或切换策划方式，已确认方向会保留。只有主动重新探索并成功生成新方向后，才需重新选择。</p>
    </div>}
  </div>}
  </fieldset>
 </section>;
}

export function CreativeContractSummary({value}:{value?:CreativeContract|null}){
 if(!value)return null;
 return <section className="creative-contract" aria-label="本版创意约定"><header><strong>本版创意约定</strong><span>{creativeLabels[value.mode]}</span></header>
  {value.selected_direction&&<p>选定方向：{value.selected_direction.name} · {value.selected_direction.concept}</p>}
  <div className="guided-form-grid"><div><h4>必须保留</h4><p>{value.hard_rules}</p>{value.locked&&<p className="workflow-preserve-lines">{value.locked}</p>}</div>
  <div><h4>策划时允许探索</h4><p className="workflow-preserve-lines">{value.flexible||'按所选创意程度设计未被用户明确锁定的场景、机位和信息组织。'}</p><small>本版具体设计以已确认逐张图需为准。</small></div></div>
 </section>;
}
