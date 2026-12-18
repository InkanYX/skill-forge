import { useEffect, useRef, useState } from 'react';
import { projectRequest, type Project } from './creationProjectApi';
import { listModelOptions, type ModelOption } from './modelConfigApi';
import { createRequestId } from './requestId';
import './product-recolor.css';

interface Source {revision:number;batch_id:string;items:{id:string;original_id:string;name:string;size:string;preview_url:string}[]}
export default function ProductRecolor() {
  const [projects,setProjects]=useState<Project[]>([]),[models,setModels]=useState<ModelOption[]>([]);
  const [query,setQuery]=useState(''),[project,setProject]=useState<Project>(),[batch,setBatch]=useState(''),[source,setSource]=useState<Source>();
  const [file,setFile]=useState<File>(),[preview,setPreview]=useState(''),[color,setColor]=useState(''),[parts,setParts]=useState('');
  const [protectedParts,setProtectedParts]=useState('所有未指定部件、产品标识、文字、场景及道具'),[model,setModel]=useState('');
  const [error,setError]=useState(''),[loading,setLoading]=useState(false),[busy,setBusy]=useState(false),[confirm,setConfirm]=useState(false);
  const [mode,setMode]=useState<'set'|'upload'>('set'),[artworks,setArtworks]=useState<File[]>([]);
  const [artworkPreviews,setArtworkPreviews]=useState<string[]>([]),[title,setTitle]=useState('上传图片换色'),[dragging,setDragging]=useState(false);
  const pending=useRef<{body:FormData;path:string}|undefined>(undefined),selection=useRef(0);
  useEffect(()=>{let active=true;Promise.all([projectRequest<Project[]>(),listModelOptions()]).then(([items,options])=>{if(active){setProjects(items.filter(p=>p.kind!=='product'));setModels(options);setModel(options[0]?.model_name||'');}}).catch(e=>{if(active)setError(String(e.message));});return()=>{active=false;};},[]);
  useEffect(()=>{if(!file){setPreview('');return;}const url=URL.createObjectURL(file);setPreview(url);return()=>URL.revokeObjectURL(url);},[file]);
  useEffect(()=>{const urls=artworks.map(f=>URL.createObjectURL(f));setArtworkPreviews(urls);return()=>urls.forEach(url=>URL.revokeObjectURL(url));},[artworks]);
  useEffect(()=>{if(!project||!batch)return;let active=true;setSource(undefined);setError('');setLoading(true);projectRequest<Source>('/'+project.id+'/recolor-source?batch_id='+encodeURIComponent(batch)).then(value=>{if(active)setSource(value);}).catch(e=>{if(active)setError(e.message);}).finally(()=>{if(active)setLoading(false);});return()=>{active=false;};},[project,batch]);
  async function selectProject(id:string){const token=++selection.current;setSource(undefined);setProject(undefined);setBatch('');setError('');setLoading(true);setConfirm(false);try{const value=await projectRequest<Project>('/'+id);if(token!==selection.current)return;setProject(value);setBatch(value.batches.at(-1)?.execution_id||'');}catch(e){if(token===selection.current)setError((e as Error).message);}finally{if(token===selection.current)setLoading(false);}}
  function chooseFile(value?:File){setConfirm(false);if(!value)return;if(!validImage(value)){setError('请上传不超过20MB的 PNG、JPEG 或 WebP 产品颜色实拍图。');return;}if(mode==='upload'&&artworks.reduce((sum,f)=>sum+f.size,0)+value.size>300*1024*1024){setError('底图和颜色参考合计不能超过300MB。');return;}setError('');setFile(value);}
  function validImage(value:File){return ['image/png','image/jpeg','image/webp'].includes(value.type)&&value.size>0&&value.size<=20*1024*1024;}
  function addArtworks(values:FileList|null){if(!values?.length||locked)return;const next=[...artworks,...Array.from(values)];if(next.length>16){setError('一次最多上传16张待换色底图，请分批提交。');return;}if(next.some(f=>!validImage(f))){setError('待换色底图需为不超过20MB的 PNG、JPEG 或 WebP 图片。');return;}if(next.reduce((sum,f)=>sum+f.size,0)+(file?.size||0)>300*1024*1024){setError('底图和颜色参考合计不能超过300MB。');return;}setArtworks(next);setConfirm(false);setError('');}
  const locked=busy||!!pending.current;
  const imageCount=mode==='upload'?artworks.length:source?.items.length||0;
  const ready=(mode==='upload'?!!artworks.length&&!!title.trim():!!source?.items.length&&!project?.busy&&!loading)&&!!file&&!!parts.trim()&&!!color.trim()&&!!protectedParts.trim()&&!!models.find(m=>m.model_name===model)?.edit_verified;
  async function submit(){if(!pending.current&&!ready)return;setBusy(true);setError('');try{
    if(!pending.current){const body=new FormData();Object.entries({request_id:createRequestId(),title:(mode==='upload'?title.trim():project!.title+' · '+color.trim()+'换色').slice(0,120),color_name:color.trim(),change_parts:parts.trim(),preserve_parts:protectedParts.trim(),image_model:model}).forEach(([k,v])=>body.set(k,v));body.set('file',file!);if(mode==='upload'){artworks.forEach(f=>body.append('images',f));pending.current={body,path:'/recolor-upload'};}else{body.set('revision',String(source!.revision));body.set('batch_id',batch);pending.current={body,path:'/'+project!.id+'/recolor'};}}
    const result=await projectRequest<Project>(pending.current.path,'POST',pending.current.body,AbortSignal.timeout(120000));window.location.hash='#/studio?project='+result.id;
  }catch(e){const status=(e as Error&{status?:number}).status;if(status&&status>=400&&status<500&&status!==408){pending.current=undefined;setConfirm(false);setError((e as Error).message);if(status===409&&mode==='set'&&project){try{setProject(await projectRequest<Project>('/'+project.id));}catch{/* Keep the actionable submission error. */}}}else setError((e as Error).message+'；如请求结果不确定，请点击“查询并继续原提交”，系统使用相同提交标识避免重复下单。');}finally{setBusy(false);}}
  return <div className="recolor-page"><header className="recolor-heading"><div><span className="recolor-eyebrow">COLOR STUDIO / 颜色变体</span><h1>好设计，换一种颜色。</h1><p>选择已有套图或上传自己的图片，只调整产品指定部件的颜色。</p></div><span className="recolor-badge">保留原版 · 独立成套</span></header>
    {error&&<p role="alert" className="feedback feedback-error">{error}</p>}
    <div className="recolor-layout"><section className="guided-card recolor-source"><header><div><small>01 / 选择底图</small><h2>{mode==='upload'?'让自己的图片，也有新配色':'从满意的套图开始'}</h2></div></header>
      <div className="recolor-source-tabs" role="group" aria-label="底图来源">{(['set','upload'] as const).map(value=><button key={value} type="button" aria-pressed={mode===value} disabled={locked} onClick={()=>{setMode(value);setConfirm(false);setError('');setDragging(false);}}>{value==='set'?'已有套图':'自行上传图片'}</button>)}</div>
      {mode==='upload'?<div className="recolor-upload-panel">
        <label>换色方案名称<input value={title} maxLength={120} disabled={locked} placeholder="给这组换色图片起个名字" onChange={e=>{setTitle(e.target.value);setConfirm(false);}}/></label>
        <label className={'recolor-artwork-drop'+(dragging?' is-dragging':'')} onDragOver={e=>{e.preventDefault();if(!locked)setDragging(true);}} onDragLeave={()=>setDragging(false)} onDrop={e=>{e.preventDefault();setDragging(false);addArtworks(e.dataTransfer.files);}}>
          <span className="recolor-drop-mark" aria-hidden="true">＋</span><strong>上传待换色图片</strong><span>拖入图片，或点击选择文件</span><small>支持多选 · PNG / JPEG / WebP · 每张≤20MB</small><input type="file" multiple aria-label="上传待换色图片" accept="image/png,image/jpeg,image/webp" disabled={locked} onChange={e=>{addArtworks(e.target.files);e.target.value='';}}/>
        </label>
        <div className="recolor-upload-summary" aria-live="polite"><span>已选择 <strong>{artworks.length}</strong> / 16 张底图</span>{artworks.length>0&&<button type="button" disabled={locked} onClick={()=>{setArtworks([]);setConfirm(false);}}>清空底图</button>}</div>
        <p className="recolor-note">这里上传需要被修改的原图；右侧单独上传目标颜色的产品实拍。原图会完整保存，每张图保留各自尺寸，底图与颜色参考合计≤300MB。</p>
        <div className="recolor-grid">{artworks.map((artwork,i)=><figure key={i}><img src={artworkPreviews[i]} alt={'待换色底图 '+artwork.name}/><figcaption><span title={artwork.name}>{String(i+1).padStart(2,'0')} · {artwork.name}</span><div className="recolor-artwork-meta"><small>{(artwork.size/1024/1024).toFixed(1)} MB</small><button type="button" disabled={locked} aria-label={'移除底图 '+artwork.name} onClick={()=>{setArtworks(items=>items.filter((_,index)=>index!==i));setConfirm(false);}}>移除</button></div></figcaption></figure>)}</div>
      </div>:<>
      <label>搜索图片策划<input placeholder="输入策划名称" value={query} disabled={locked} onChange={e=>setQuery(e.target.value)}/></label>
      <label>来源套图<select value={project?.id||''} disabled={locked} onChange={e=>void selectProject(e.target.value)}><option value="" disabled>请选择已有图片策划</option>{projects.filter(p=>p.id===project?.id||p.title.toLowerCase().includes(query.toLowerCase())).map(p=><option key={p.id} value={p.id}>{p.title}</option>)}</select></label>
      {project&&<label>来源版本<select value={batch} disabled={locked} onChange={e=>{setBatch(e.target.value);setConfirm(false);}}>{[...project.batches].reverse().map(b=><option key={b.execution_id} value={b.execution_id}>第 {b.version_number||project.batches.indexOf(b)+1} 版及同方案图位</option>)}</select></label>}
      {loading&&<p role="status">正在读取最终修改版…</p>}{project&&!project.batches.length&&<p>此策划还没有成图，请先完成整套图片。</p>}
      <p className="recolor-note">每个图位使用最新成功且未删除的修改图；同一方案分批生成的图片会合并。下面就是实际换色底图。</p>
      <div className="recolor-grid">{source?.items.map((item,i)=><figure key={item.id}><img src={item.preview_url} loading="lazy" alt={item.name+'最终修改版'}/><figcaption><span>{String(i+1).padStart(2,'0')} · {item.name}</span><small>{item.size}</small></figcaption></figure>)}</div>
      </>}
    </section><section className="guided-card recolor-controls"><header><div><small>02 / 指定颜色</small><h2>以产品实拍为准</h2></div></header>
      <label className="recolor-upload" onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(!locked)chooseFile(e.dataTransfer.files[0]);}}>{preview?<img src={preview} alt="目标颜色产品参考"/>:<span className="recolor-upload-icon" aria-hidden="true">＋</span>}<strong>{file?.name||'上传目标颜色产品图'}</strong><span>拖拽图片或点击选择 · PNG / JPEG / WebP，≤20MB</span><input type="file" aria-label="上传目标颜色产品图" accept="image/png,image/jpeg,image/webp" disabled={locked} onChange={e=>chooseFile(e.target.files?.[0])}/></label>
      <label>颜色变体名称<input placeholder="例如：苔绿、炭灰" maxLength={120} value={color} disabled={locked} onChange={e=>{setColor(e.target.value);setConfirm(false);}}/></label>
      <label>只给哪些部件改色？<textarea placeholder="例如：顶篷布和侧围布，包含所有局部细节窗中的对应布料" rows={3} maxLength={2000} value={parts} disabled={locked} onChange={e=>{setParts(e.target.value);setConfirm(false);}}/></label>
      <label>必须保留的部件及内容<textarea rows={3} maxLength={2000} value={protectedParts} disabled={locked} onChange={e=>{setProtectedParts(e.target.value);setConfirm(false);}}/></label>
      <label>当前个人默认图片模型<input value={model||'尚未配置'} readOnly/></label>
      <small>沿用个人模型配置；如需更换，请先在<a href="#/settings">模型配置</a>中保存默认生图模型。</small>
      {!models.some(m=>m.edit_verified)&&<p><a href="#/settings">前往个人模型配置验证图片编辑能力</a></p>}
      <p className="recolor-note">保持构图、材质、结构、文案与原图尺寸。参考图仅用于指定部件的颜色，不复制其背景。上传的图片将交给当前配置的服务商处理。</p>
      {mode==='set'&&project?.busy&&<p role="status">来源策划仍在运行，请完成后再提交换色。</p>}
      {pending.current?<button className="button-primary" disabled={busy} onClick={()=>void submit()}>{busy?'正在查询并提交…':'查询并继续原提交'}</button>:confirm?<div className="recolor-confirm" role="group" aria-label="确认付费换色"><p>将使用 {model}，以以上 {imageCount} 张{mode==='upload'?'上传底图':'最终成图'}和颜色实拍为参考，提交独立换色套图。会产生图片调用费用。</p><button className="button-primary" disabled={!ready||busy} onClick={()=>void submit()}>确认生成 {imageCount} 张换色图</button><button className="button-secondary" onClick={()=>setConfirm(false)}>返回调整</button></div>:<button className="button-primary" disabled={!ready||busy} onClick={()=>setConfirm(true)}>一键换色 · {imageCount} 张</button>}
    </section></div></div>;
}
