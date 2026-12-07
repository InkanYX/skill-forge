import type { DocumentContent, Project } from './creationProjectApi';
import { materialUrl } from './creationProjectApi';
import ShotDesignPanel from './ShotDesignPanel';
import VisualConceptPanel from './VisualConceptPanel';
import ProductionCardPanel from './ProductionCardPanel';
import {CreativeContractSummary} from './CreativePlanning';

export default function BriefReader({content,project}:{content:DocumentContent;project:Project}){
  return <div className="brief-reader">
    <CreativeContractSummary value={content.creative_contract}/>
    {project.layout_warnings?.map(warning=><p className="feedback feedback-warning" key={warning}>{warning}（文字检查，仍需验图）</p>)}
    <section className="brief-direction"><small>整套策划主线与图序理由</small><p>{content.planning_summary||'此历史版本未单独保存策划说明。'}</p></section>
    <section className="brief-direction"><small>整套视觉方向</small><p>{content.art_direction||'尚未填写视觉方向'}</p></section>
    {content.shots?.map((shot,index)=><details key={shot.id} className="guided-shot review-shot" open={index===0}>
      <summary><span className="review-shot-index">{String(index+1).padStart(2,'0')}</span><span><strong>{shot.name||'未命名图片'}</strong><small>{shot.selling_point||shot.objective} · {shot.size} · {shot.reference_ids.length} 张参考图</small></span><span className="review-shot-toggle" aria-hidden="true"/></summary>
      <div className="review-shot-body"><dl className="brief-reading-grid">{[{name:'展示目标',value:shot.objective},{name:'核心卖点',value:shot.selling_point},{name:'画面内容',value:shot.content},{name:'构图与排版',value:shot.layout},{name:'上图文案',value:shot.copy},{name:'注意事项',value:shot.notes}].map(field=><div key={field.name}><dt>{field.name}</dt><dd>{field.value||'未填写'}</dd></div>)}</dl>
        <VisualConceptPanel value={shot.visual_concept}/><ShotDesignPanel design={shot.design}/><ProductionCardPanel card={shot.production} materials={project.materials}/>
        {!!shot.reference_ids.length&&<div className="brief-reading-references">{shot.reference_ids.map(id=>{const material=project.materials.find(item=>item.id===id);return <a key={id} href={materialUrl(project.id,id)} target="_blank" rel="noreferrer">{material?.media_type.startsWith('image/')&&<img src={materialUrl(project.id,id)+'?preview=true'} alt={material.name} loading="lazy"/>}<span>{material?.name||'参考资料'}</span></a>;})}</div>}
      </div>
    </details>)}
  </div>;
}
