import type { BriefPlanningMode, BriefPlanningReport } from './creationProjectApi';

export const briefModeLabels:Record<BriefPlanningMode,string>={optimize:'优化当前方案',replan:'重新策划一套',directed:'按指定方向策划'};
const descriptions:Record<BriefPlanningMode,string>={
  optimize:'保留逐图主题和顺序，优化表达、证据与画面。',
  replan:'保留产品事实，重新组织卖点组合、图序和展示方法。',
  directed:'围绕指定的内容重点，策划一条新的叙事主线。',
};
export function BriefPlanningControls({mode,onMode,direction,onDirection,hasDraft,disabled}:{
  mode:BriefPlanningMode;onMode:(mode:BriefPlanningMode)=>void;direction:string;onDirection:(value:string)=>void;hasDraft:boolean;disabled:boolean;
}){
  return <fieldset className="brief-planning-controls" disabled={disabled}><legend>本次策划方式</legend>
    <div className="brief-planning-options">{(['optimize','replan','directed'] as const).map(value=><label className={mode===value?'is-selected':''} key={value}>
      <input type="radio" name="brief-planning-mode" value={value} checked={mode===value} disabled={value==='optimize'&&!hasDraft} onChange={()=>onMode(value)}/>
      <span><strong>{briefModeLabels[value]}</strong><small>{descriptions[value]}{value==='optimize'&&!hasDraft?'（需先有当前图需）':''}</small></span>
    </label>)}</div>
    {mode==='directed'&&<div className="brief-planning-direction"><label>本次内容策划方向<textarea rows={3} maxLength={2000} value={direction} onChange={event=>onDirection(event.target.value)} placeholder="例如：面向家庭庭院生活，重点展示聚会、遮阳和使用便利。"/></label>
      <div className="brief-direction-presets">{['庭院生活','结构细节','使用便利'].map(value=><button key={value} type="button" onClick={()=>onDirection(value)}>{value}</button>)}</div></div>}
    <p>优先覆盖 P1，同级参考你确认的顺序；优先级不是固定图位。“重新策划”和“按指定方向策划”会对照本人同产品近期的主题摘要检查重复；“优化当前方案”保留原主题。结果另存为待确认版本。</p>
  </fieldset>;
}

export function BriefPlanningReview({report}:{report?:BriefPlanningReport|null}){
  if(!report)return null;
  if(report.isolated)return <section className="brief-planning-review" aria-label="本轮独立策划"><header><strong>{report.label}</strong><small>独立方案</small></header>{report.direction&&<p>本轮方向：{report.direction}</p>}<p>本轮未读取或对照其他图需。{report.mode==='optimize'?'仅继承当前方案草稿。':'依据产品资料与本轮要求独立规划。'}</p></section>;
  return <section className="brief-planning-review" aria-label="卖点覆盖与重复检查"><header><strong>{report.label}</strong><small>对照本人同产品 {report.history_count} 份近期图需</small></header>
    {report.direction&&<p>本轮方向：{report.direction}</p>}{report.summary&&<p className="workflow-preserve-lines">{report.summary}</p>}
    {!report.history_count&&<p>{report.mode==='optimize'?'当前模式保留原主题和图序，不要求重新分配卖点。':'没有可对照的历史图需，本轮按确认的卖点优先级策划。'}</p>}
    {!!report.priority_coverage?.length&&<div className="selling-point-coverage"><strong>卖点覆盖</strong>{report.priority_coverage.map(point=><p key={point.id}>{point.covered?'✓':'○'} {point.priority} · {point.title} · {point.covered?'已安排':'未安排'}</p>)}</div>}
    {report.warnings.length>0&&<div className="feedback feedback-warning" role="status"><strong>需要核对的策划项</strong>{report.warnings.slice(0,3).map((warning,index)=><p key={index}>{warning}</p>)}<p>可调整重点卖点、图片数量或策划方向，再重新策划。</p></div>}
    {!!report.protected_slots.length&&<small>第 {report.protected_slots.join('、')} 张为商品主图，保留其展示职责，不计入重复提醒。</small>}
    {!!report.comparisons.length&&<details><summary>查看内容与图位对照</summary>{report.comparisons.map(item=><p key={item.document_id}>「{item.project_title}」图需第 {item.version} 版：{item.compared_slots} 个可对照图位，{item.same_slots.length} 个主题与位置较相似，{item.reused_theme_count} 个主题与历史相似。</p>)}<small>{report.method}</small></details>}
    <p className="brief-planning-confirmation">新图需仍需确认，再编写提示词和生图；历史图片保留。</p>
  </section>;
}
