import type {Material, ProductionCard, ReferenceRole} from './creationProjectApi';

const fields:{key:Exclude<keyof ProductionCard,'reference_roles'|'reference_coverage'>;label:string}[]=[
  {key:'product_identity',label:'产品身份与保护点'}, {key:'evidence',label:'事实、卖点与文案依据'},
  {key:'visual_proof',label:'视觉证明与辅助视图'}, {key:'scene_and_props',label:'场景、人物与道具边界'},
  {key:'layout_and_mobile',label:'排版规格与手机重排'}, {key:'acceptance',label:'逐张验收与返工方向'},
];
const roles:Record<ReferenceRole['role'],string>={product:'产品身份',structure:'结构依据',material:'材质与颜色',style:'视觉样式'};
export default function ProductionCardPanel({card,materials,onChange}:{card?:ProductionCard;materials:Material[];onChange?:(value:ProductionCard)=>void}){
  if(!card)return <div className="production-card-legacy"><p>此图片尚未包含完整制作卡。重新策划或优化时会按新规范补齐。</p>{onChange&&<button type="button" onClick={()=>onChange({product_identity:'',evidence:'',visual_proof:'',scene_and_props:'',layout_and_mobile:'',acceptance:'',reference_roles:[]})}>手动补充制作卡</button>}</div>;
  return <section className="production-card-panel" aria-label="完整逐张制作卡">
    <header><small>PRODUCTION BRIEF</small><h4>完整逐张制作卡</h4><p>将画面想法落实到产品、证据与验收；具体设计仍需结合成图检查。</p></header>
    {onChange?<div className="guided-form-grid">{fields.map(field=><label key={field.key}>{field.label}<textarea aria-label={field.label} rows={5} maxLength={1600} value={card[field.key]} onChange={event=>onChange({...card,[field.key]:event.target.value})}/></label>)}</div>:
      <dl className="brief-reading-grid">{fields.map(field=><div key={field.key}><dt>{field.label}</dt><dd>{card[field.key]}</dd></div>)}</dl>}
    {!!card.reference_coverage?.length&&<div className="production-reference-roles" aria-label="逐图结构参考覆盖"><h5>逐图结构参考覆盖</h5><p>以下是本张设计选用的依据，成图仍需逐项质检。调整参考后请一并检查覆盖清单。</p>{card.reference_coverage.map((entry,index)=><div key={index}><strong>{entry.feature}</strong><p>{entry.handling==='omit'?'不展示此局部':'已选依据'} · {entry.sources.map(source=>(materials.find(material=>material.id===source.material_id)?.name||source.material_id)+(source.page?` · 第 ${source.page} 页`:'')).join('、')||'无引用'}<br/>{entry.note}</p>{onChange&&<label>核对说明<textarea rows={2} maxLength={500} value={entry.note} onChange={event=>onChange({...card,reference_coverage:card.reference_coverage?.map((value,i)=>i===index?{...value,note:event.target.value}:value)})}/></label>}</div>)}</div>}
    <div className="production-reference-roles"><h5>实际参考图的职责</h5>{!card.reference_roles.length&&<p>本张未选择生图参考图。</p>}
      {card.reference_roles.map((item,index)=><div key={item.material_id}><strong>{materials.find(material=>material.id===item.material_id)?.name||item.material_id}</strong>
        {onChange?<><label>参考角色<select aria-label="参考角色" value={item.role} onChange={event=>onChange({...card,reference_roles:card.reference_roles.map((role,i)=>i===index?{...role,role:event.target.value as ReferenceRole['role']}:role)})}>{Object.entries(roles).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label><label>使用范围<textarea aria-label="使用范围" rows={2} maxLength={500} value={item.usage} onChange={event=>onChange({...card,reference_roles:card.reference_roles.map((role,i)=>i===index?{...role,usage:event.target.value}:role)})}/></label></>:
          <p><span>{roles[item.role]}</span> · {item.usage}</p>}
      </div>)}
    </div>
  </section>;
}
