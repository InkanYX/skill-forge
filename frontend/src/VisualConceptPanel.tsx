import type { VisualConcept } from './creationProjectApi';

const fields:{key:keyof VisualConcept;label:string;hint:string}[]=[
  {key:'buyer_feeling',label:'希望买家感受到什么',hint:'具体体验和选择理由，而非“高级、丰富”'},
  {key:'focal_point',label:'第一眼看哪里',hint:'主体焦点、视线动线与产品可见区域'},
  {key:'environment',label:'场景如何布置',hint:'地点、地面、背景材质和有目的的陈设'},
  {key:'reference_policy',label:'参考图各自负责什么',hint:'产品身份、风格和允许变化的机位／背景'},
  {key:'avoid',label:'这张图要避免的问题',hint:'最可能出现的视觉问题及具体替代方案'},
];
export default function VisualConceptPanel({value,onChange}:{value?:VisualConcept;onChange?:(value:VisualConcept)=>void}){
  if(!value&&!onChange)return null;
  const concept=value||{buyer_feeling:'',focal_point:'',environment:'',reference_policy:'',avoid:''};
  return <section className="visual-concept-panel"><header><small>VISUAL CONCEPT</small><h4>这张图为什么会好看</h4><p>先确认画面创意，再将镜头、光线与排版转成实际提示词。</p></header>{onChange?<div className="guided-form-grid">{fields.map(field=><label key={field.key}>{field.label}<textarea rows={3} maxLength={field.key==='environment'||field.key==='reference_policy'?1000:700} placeholder={field.hint} value={concept[field.key]} onChange={event=>onChange({...concept,[field.key]:event.target.value})}/></label>)}</div>:<dl className="brief-reading-grid">{fields.map(field=><div key={field.key}><dt>{field.label}</dt><dd>{concept[field.key]}</dd></div>)}</dl>}</section>;
}
