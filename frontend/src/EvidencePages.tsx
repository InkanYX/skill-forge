import type {EvidencePage,Material} from './creationProjectApi';
import {materialUrl} from './creationProjectApi';

export default function EvidencePages({value=[],materials,projectId,onChange}:{value?:EvidencePage[];materials:Material[];projectId:string;onChange?:(value:EvidencePage[])=>void}){
  const pdfs=materials.filter(item=>item.media_type==='application/pdf');
  if(!pdfs.length&&!value.length)return null;
  function update(index:number,change:Partial<EvidencePage>){onChange?.(value.map((item,i)=>i===index?{...item,...change}:item));}
  return <section className="guided-reference-picks" aria-label="说明书结构证据页"><strong>说明书结构证据页</strong><p>所选页面会实际作为图片传入生图和质检。优先选择能证明本张连接、部件或安装关系的页面；与参考图合计最多 8 张。</p>
    {value.map((entry,index)=>{const material=pdfs.find(item=>item.id===entry.material_id);return <div className="connection-card" key={index}>
      {onChange?<><label>说明书<select value={entry.material_id} onChange={e=>update(index,{material_id:e.target.value,page:1})}>{pdfs.map(item=><option value={item.id} key={item.id}>{item.name}</option>)}</select></label><label>页码<input type="number" min={1} max={material?.pages||100} value={entry.page} onChange={e=>update(index,{page:Number(e.target.value)})}/></label><label>结构核对用途<input value={entry.usage} maxLength={500} placeholder="例如：核对顶部网片与屋架的连接位置" onChange={e=>update(index,{usage:e.target.value})}/></label><button type="button" className="button-secondary" onClick={()=>onChange(value.filter((_,i)=>i!==index))}>移除此页</button></>:<p>{material?.name||entry.material_id} · 第 {entry.page} 页 · {entry.usage}</p>}
      <a href={materialUrl(projectId,entry.material_id)+`?preview=true&page=${entry.page}`} target="_blank" rel="noreferrer">查看第 {entry.page} 页</a>
    </div>;})}
    {onChange&&!!pdfs.length&&<button type="button" className="button-secondary" disabled={value.length>=4} onClick={()=>onChange([...value,{material_id:pdfs[0].id,page:1,usage:''}])}>添加说明书证据页</button>}
  </section>;
}
