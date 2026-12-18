import { createRequestId } from './requestId';
import { useEffect, useRef, useState } from 'react';
import { apiFetch } from './apiFetch';
import { formatTaskTime } from './imageTaskApi';
import { stageNames, type ProjectDocument, type Stage } from './creationProjectApi';
import './team-directory.css';

interface SharedImage {id:string;shot_name:string;status:string;size:string;model_name:string;prompt:string;parent_job_id:string|null;review:Record<string,unknown>;references:string[];reference_roles:unknown[]}
interface SharedProject {
  id:string;project_id:string;source_product_id?:string|null;title:string;kind:string;author:{id:string;name:string};can_manage:boolean;
  visibility:'team'|'private';version:number;source_revision:number;updated_at:string;image_count:number;material_count:number;
  snapshot?:{publish_error?:string;settings:Record<string,unknown>;history:(ProjectDocument&{stage:Stage})[];
    materials:{id:string;name:string;kind:string;pages:number}[];images:SharedImage[];final_job_ids?:string[];
    batches:{execution_id:string;job_ids:string[];created_at:string;version_number?:number}[];feedback:unknown[];experiences:{content:Record<string,unknown>;status:string}[]};
}
async function request<T>(path='',method='GET',body?:unknown):Promise<T>{
  const response=await apiFetch('/api/team-shares'+path,{method,cache:'no-store',headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
  const value=await response.json();if(!response.ok)throw new Error(typeof value.detail==='string'?value.detail:'操作未完成，请刷新后重试。');return value;
}
const label=(kind:string)=>kind==='product'?'产品分析':kind==='plan'?'图片策划':'完整创作';
const sourceLink=(item:SharedProject)=>`#/${item.kind==='product'?'products':item.kind==='plan'?'planning':'studio'}?project=${item.project_id}`;
const file=(id:string,key:string)=>'/api/team-shares/'+id+'/files/'+key;

export default function TeamSharing({route}:{route:string}){
  const params=new URLSearchParams(route.split('?')[1]);const id=params.get('share');const mine=params.get('mine')==='1';
  const account=params.get('account')||'';const product=params.get('product')||'';
  const [accounts,setAccounts]=useState<{id:string;name:string}[]>([]);
  const [items,setItems]=useState<SharedProject[]>([]);const [selected,setSelected]=useState<SharedProject>();
  const [query,setQuery]=useState('');
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [loading,setLoading]=useState(true);
  const [copyTitle,setCopyTitle]=useState('');const [copying,setCopying]=useState(false);const [preview,setPreview]=useState('');
  const [versionSelection,setVersionSelection]=useState<{share:string;keys:string[]}|null>(null);
  const requestId=useRef<string|undefined>(undefined);
  const [products,setProducts]=useState<{id:string;title:string}[]>([]);const [productId,setProductId]=useState('');
  const [adopted,setAdopted]=useState<number[]>([]);const [adopting,setAdopting]=useState<number|null>(null);
  const adoptionIds=useRef<Record<string,string>>({});
  useEffect(()=>{let alive=true;setAdopted([]);setProductId('');
    if(!id){setProducts([]);return;}
    apiFetch('/api/creation-projects?kind=product').then(async response=>{if(!response.ok)throw new Error('无法加载个人产品列表');return response.json();})
      .then(value=>{if(alive)setProducts(value);}).catch(err=>{if(alive)setError(err.message);});return()=>{alive=false;};
  },[id]);
  async function adopt(index:number){
    if(!selected||!productId||adopting!==null)return;setAdopting(index);setError('');
    const key=`${selected.id}:${selected.version}:${productId}:${index}`;adoptionIds.current[key]??=createRequestId();
    try{await request('/'+selected.id+'/experiences','POST',{request_id:adoptionIds.current[key],version:selected.version,product_id:productId,index});setAdopted(values=>[...values,index]);}
    catch(err){setError(err instanceof Error?err.message:'采用经验失败');}finally{setAdopting(null);}
  }
  useEffect(()=>{let alive=true;setLoading(true);setError('');setSelected(undefined);setCopying(false);requestId.current=undefined;
    setVersionSelection(null);setPreview('');
    Promise.all([request<{items:SharedProject[];accounts:{id:string;name:string}[]}>('/directory?mine='+mine),id?request<SharedProject>('/'+id):Promise.resolve(undefined)])
      .then(([list,detail])=>{if(alive){setItems(list.items);setAccounts(list.accounts);setSelected(detail);setCopyTitle(detail?(detail.title+' · 副本').slice(0,120):'');}})
      .catch(err=>{if(alive)setError(err.message);}).finally(()=>{if(alive)setLoading(false);});return()=>{alive=false;};
  },[id,mine]);
  useEffect(()=>{if(busy)return;let alive=true;let reading=false;
    const reload=async()=>{if(document.hidden||reading)return;reading=true;
      try{const [list,detail]=await Promise.all([request<{items:SharedProject[];accounts:{id:string;name:string}[]}>('/directory?mine='+mine),id?request<SharedProject>('/'+id):Promise.resolve(undefined)]);
        if(alive){setItems(list.items);setAccounts(list.accounts);setSelected(detail);}}
      catch(err){if(alive)setError(err instanceof Error?err.message:'共享进度更新失败，请刷新。');}
      finally{reading=false;}
    };const timer=window.setInterval(()=>void reload(),8000);return()=>{alive=false;clearInterval(timer);};
  },[id,mine,busy]);
  async function manage(action:'visibility'|'publish'){
    if(!selected||busy)return;setBusy(true);setError('');
    try{setSelected(await request<SharedProject>('/'+selected.id+(action==='publish'?'/publish':''),action==='publish'?'POST':'PUT',{
      version:selected.version,visibility:action==='publish'?selected.visibility:selected.visibility==='team'?'private':'team'}));}
    catch(err){setError(err instanceof Error?err.message:'共享更新失败');}finally{setBusy(false);}
  }
  async function copy(){
    if(!selected||!copyTitle.trim()||busy)return;setBusy(true);setError('');requestId.current??=createRequestId();
    try{const value=await request<{id:string;kind:string}>('/'+selected.id+'/copy','POST',{request_id:requestId.current,title:copyTitle.trim(),version:selected.version});
      window.location.hash=`#/${value.kind==='product'?'products':value.kind==='plan'?'planning':'studio'}?project=${value.id}`;}
    catch(err){setError(err instanceof Error?err.message:'复制失败');}finally{setBusy(false);}
  }
  useEffect(()=>{setQuery('');},[account,product,id,mine]);
  const link=(values:{account?:string;product?:string;share?:string}={})=>{
    const search=new URLSearchParams(mine?{mine:'1'}:{});Object.entries(values).forEach(([key,value])=>{if(value)search.set(key,value);});
    return '#/team'+(search.size?'?'+search.toString():'');
  };
  const currentAccount=accounts.find(a=>a.id===account);
  const owned=items.filter(item=>item.author.id===account);
  const productItems=items.filter(item=>item.kind==='product'&&(item.author.id===account||owned.some(plan=>plan.source_product_id===item.project_id)));
  const currentProduct=productItems.find(item=>item.project_id===product);
  const unassigned=owned.filter(item=>item.kind!=='product'&&!item.source_product_id);
  const matches=(text:string)=>text.toLowerCase().includes(query.trim().toLowerCase());
  const visible=product==='unassigned'?unassigned:owned.filter(item=>item.kind!=='product'&&item.source_product_id===product);
  const detailAccount=account||selected?.author.id||'';
  const detailProduct=items.find(item=>item.id===selected?.id)?.source_product_id||(selected?.kind==='product'?selected.project_id:product);
  const back=selected?link({account:detailAccount,product:selected.kind==='product'?undefined:detailProduct||'unassigned'}):product?link({account}):link();
  const snapshot=selected?.snapshot;const published=!!selected?.version;
  const versions=snapshot?.batches?.length?snapshot.batches.map((batch,index)=>({
    key:batch.execution_id||`batch-${index}`,name:`第 ${batch.version_number??index+1} 版`,
    ids:[...new Set(batch.job_ids)],createdAt:batch.created_at,
  })):(snapshot?.final_job_ids?.length||snapshot?.images?.length)?[{
    key:'legacy',name:'项目图片',ids:snapshot.final_job_ids??snapshot.images.map(image=>image.id),createdAt:'',
  }]:[];
  const chosenKeys=versionSelection?.share===selected?.id?versionSelection?.keys:undefined;
  const remainingKeys=chosenKeys?.filter(key=>versions.some(version=>version.key===key));
  const selectedVersionKeys=chosenKeys&&(!chosenKeys.length||remainingKeys?.length)?remainingKeys??[]:versions.slice(-1).map(version=>version.key);
  useEffect(()=>{if(preview&&snapshot&&!snapshot.images.some(image=>image.id===preview))setPreview('');},[snapshot,preview]);
  const groups=versions.filter(version=>selectedVersionKeys.includes(version.key)).reverse();
  function toggleVersion(key:string,checked:boolean){
    if(!selected)return;
    setVersionSelection({share:selected.id,keys:checked?[...new Set([...selectedVersionKeys,key])]:selectedVersionKeys.filter(value=>value!==key)});
    setPreview('');
  }
  return <section className="team-sharing">
    <div className="section-heading"><div><p className="eyebrow">TEAM WORKSPACE</p><h2>团队作品</h2></div><div className="guided-actions"><a className="button-secondary" href="#/showcases">团队完整案例</a><a className="button-secondary" href="#/learning">团队作图经验</a>{(selected||account)&&<a className="button-secondary" href={back}>返回上一级</a>}</div></div>
    <nav className="team-directory-path" aria-label="团队作品路径"><a href={link()}>全部账号</a>{(account||selected)&&<><span>/</span><a href={link({account:detailAccount})}>{selected?.author.name||currentAccount?.name||'账号'}</a></>}{(product||selected)&&<><span>/</span><a href={link({account:detailAccount,product:detailProduct||product})}>{currentProduct?.title||items.find(item=>item.project_id===detailProduct)?.title||(product==='unassigned'?'未关联产品的历史作品':'产品资料')}</a></>}{selected&&<><span>/</span><span aria-current="page">{selected.title}</span></>}</nav>
    {error&&<p role="alert" className="feedback feedback-error">{error}</p>}
    {loading?<p role="status">正在载入共享项目…</p>:selected?<>
      <section className="guided-card team-project-intro"><div><span className="team-kind">{label(selected.kind)}</span><h3>{selected.title}</h3><p>作者：{selected.author.name} · {published?'共享第 '+selected.version+' 版':'制作中，尚未发布首版'} · {formatTaskTime(selected.updated_at)}</p>
        <small>{selected.image_count} 张成果 · {selected.material_count} 份资料 · 来源项目第 {selected.source_revision} 次修订</small></div>
        <div className="guided-actions">{published&&<><button className="button-primary" disabled={busy} onClick={()=>setCopying(!copying)}>复制到我的工作区</button><a className="button-secondary" href={'/api/team-shares/'+selected.id+'/download'}>下载完整项目</a></>}
          {selected.can_manage&&<><a className="button-secondary" href={sourceLink(selected)}>打开我的原项目</a><button className="button-secondary" disabled={busy} onClick={()=>void manage('publish')}>更新共享版本</button><button className="button-secondary" disabled={busy} onClick={()=>void manage('visibility')}>{selected.visibility==='team'?'取消共享':'设为团队共享'}</button></>}
        </div>
        {selected.visibility==='private'&&<p>当前仅自己可见，其他成员无法查看、下载或复制。</p>}
        {snapshot?.publish_error&&<p role="alert" className="feedback feedback-error">{snapshot.publish_error}{published?' 当前仍展示上次成功发布的内容；已删除的图片版本会同步移除。':''}</p>}
        {!published&&!snapshot?.publish_error&&<p>项目默认共享。产品分析确认或完整一套图片全部成功后自动发布；后续套图完成后自动更新，本页每8秒刷新进度。</p>}
        {copying&&<div className="team-copy-form"><label>我的副本名称<input value={copyTitle} maxLength={120} onChange={event=>{setCopyTitle(event.target.value);requestId.current=undefined;}}/></label><p>复制资料、方案、已有图片及反馈，保留作者和共享版本来源。图需与提示词需要重新确认；后续创作使用你自己的模型配置。复制本身不会调用模型，也不会上传资料到服务商。</p><button className="button-primary" disabled={busy||!copyTitle.trim()} onClick={()=>void copy()}>{busy?'正在复制…':'创建我的副本'}</button></div>}
      </section>
      {published&&snapshot&&<>
        <section className="guided-card"><h3>产品资料与制作流程</h3><div className="team-material-list">{snapshot.materials.map(material=><a key={material.id} href={file(selected.id,'materials/'+material.id)} target="_blank" rel="noreferrer"><strong>{material.name}</strong><small>{material.kind} · {material.pages} 页</small></a>)}</div>
          <details><summary>目标与风格要求</summary><pre className="workflow-preserve-lines">{JSON.stringify(snapshot.settings,null,2)}</pre></details>
          {snapshot.history.map(document=><details key={document.id}><summary>{stageNames[document.stage]} · 第 {document.version} 版 · {document.confirmed_at?'已确认':'草稿'}</summary><pre className="workflow-preserve-lines">{JSON.stringify(document.content,null,2)}</pre></details>)}
        </section>
        {!!versions.length&&<section className="guided-card team-version-selector" aria-label="图片版本筛选"><div className="team-version-heading"><div><h3>选择查看的图片版本</h3><p>默认展示最新版本，可勾选多个版本对照查看。筛选仅影响当前展示，下载和复制仍包含完整项目。</p></div><div className="guided-actions"><button className="button-secondary" onClick={()=>{setVersionSelection({share:selected.id,keys:versions.slice(-1).map(version=>version.key)});setPreview('');}}>仅看最新</button><button className="button-secondary" onClick={()=>setVersionSelection({share:selected.id,keys:versions.map(version=>version.key)})}>查看全部版本</button></div></div><div className="team-version-options">{[...versions].reverse().map(version=><label className="team-version-option" key={version.key}><input type="checkbox" checked={selectedVersionKeys.includes(version.key)} onChange={event=>toggleVersion(version.key,event.target.checked)}/><span><strong>{version.name}{version.key===versions.at(-1)?.key?' · 最新':''}</strong><small>{version.ids.filter(imageId=>snapshot.images.some(image=>image.id===imageId)).length} 张图片{version.createdAt?' · '+formatTaskTime(version.createdAt):''}</small></span></label>)}</div><p role="status">已选择 {groups.length} / {versions.length} 个版本</p>{!groups.length&&<p>尚未选择版本，请勾选要查看的图片版本。</p>}</section>}
        {groups.map(group=><section className="guided-card team-version-gallery" key={group.key} aria-label={group.name+'图片'}><h3>{group.name}</h3>{group.createdAt&&<p>{formatTaskTime(group.createdAt)}</p>}<div className="task-image-grid">{group.ids.map(imageId=>snapshot.images.find(image=>image.id===imageId)).filter((image):image is SharedImage=>!!image).map(image=><article className="task-image-card" key={image.id}>
          {image.status==='succeeded'?<button className="task-image-preview" type="button" onClick={()=>setPreview(image.id)}><img loading="lazy" src={file(selected.id,'images/'+image.id+'/original.png')} alt={image.shot_name||'共享图片'}/></button>:<div className="team-image-status">{image.status==='failed'?'此图生成失败':image.status}</div>}
          <div className="task-image-caption"><strong>{image.shot_name||'项目图片'}</strong><small>{image.size} · {image.model_name}{image.parent_job_id?' · 修改版本':''}</small><details><summary>提示词与质检</summary><p className="workflow-preserve-lines">{image.prompt}</p><pre className="workflow-preserve-lines">{JSON.stringify(image.review,null,2)}</pre></details>
            {!!image.references.length&&<details><summary>参考输入与角色</summary><pre className="workflow-preserve-lines">{JSON.stringify(image.reference_roles,null,2)}</pre>{image.references.map((reference,index)=><a key={reference} href={file(selected.id,reference)} target="_blank" rel="noreferrer">参考输入 {index+1} </a>)}</details>}
          </div></article>)}</div></section>)}
        <section className="guided-card"><h3>反馈与作图经验</h3><details><summary>图片反馈</summary><pre className="workflow-preserve-lines">{JSON.stringify(snapshot.feedback,null,2)}</pre></details>
          {!!snapshot.experiences.length&&<><label>将经验用于我的产品<select value={productId} onChange={event=>{setProductId(event.target.value);setAdopted([]);}}><option value="">选择自己的产品</option>{products.map(product=><option key={product.id} value={product.id}>{product.title}</option>)}</select></label>
            {snapshot.experiences.map((experience,index)=><details key={index}><summary>参考经验 {index+1}</summary><pre className="workflow-preserve-lines">{JSON.stringify(experience.content,null,2)}</pre><button className="button-secondary" disabled={!productId||adopting!==null||adopted.includes(index)} onClick={()=>void adopt(index)}>{adopted.includes(index)?'已加入待确认经验':adopting===index?'正在采用…':'采用这条经验'}</button></details>)}
            {!products.length&&<p>先建立自己的产品分析，即可单独采用团队经验。</p>}</>}
          <p>采用或复制的经验先进入待确认列表，确认后才参与作图。<a href="#/learning">打开我的作图经验 →</a></p></section>
      </>}
      {preview&&<div className="case-preview-overlay" role="dialog" aria-modal="true" aria-label="共享图片预览"><button className="button-secondary" onClick={()=>setPreview('')}>关闭预览</button><img src={file(selected.id,'images/'+preview+'/original.png')+'?original=true'} alt="共享项目原图"/></div>}
    </>:<>
      <section className="team-sharing-banner"><span className="eyebrow">{!account?'TEAM / PEOPLE':!product?'PEOPLE / PRODUCTS':'PRODUCTS / PLANS'}</span><h3>{!account?'从一个创作者，找到一整套好作品。':!product?(currentAccount?.name||'账号')+'的产品资料':currentProduct?.title||'未关联产品的历史作品'}</h3><p>{!account?'先选择账号，再进入产品资料，查看该产品下的图片策划与创作成果。':!product?'每份产品资料集中收纳其下的图片策划，按真实产品归属浏览。':'查看该产品的不同策划方案，打开后可查看成品、下载或复制复用。'}</p>{currentProduct?<a href={link({account,product,share:currentProduct.id})}>查看产品资料与分析 →</a>:!account&&<a href="#/team?mine=1">管理我的共享 →</a>}</section>
      <nav className="workflow-subnav" aria-label="共享范围"><a href="#/team" aria-current={!mine?'page':undefined}>团队项目</a><a href="#/team?mine=1" aria-current={mine?'page':undefined}>我的共享</a></nav>
      <div className="team-directory-toolbar"><h3>{!account?'团队账号':!product?'产品资料':'图片策划'}</h3><label><span className="sr-only">搜索当前目录</span><input aria-label="搜索当前目录" value={query} onChange={event=>setQuery(event.target.value)} placeholder={!account?'搜索账号':!product?'搜索产品资料':'搜索图片策划'}/></label></div>
      {!account?<div className="team-directory-accounts">{accounts.filter(a=>matches(a.name)).map((a,index)=>{const work=items.filter(item=>item.author.id===a.id);return <a className="team-directory-person" href={link({account:a.id})} key={a.id}><span className="team-directory-avatar" aria-hidden="true">{a.name.slice(0,1)}</span><span className="team-directory-person-body"><small>CREATOR {String(index+1).padStart(2,'0')}</small><h3>{a.name}</h3><p>{work.filter(item=>item.kind==='product').length} 份产品资料 · {work.filter(item=>item.kind!=='product').length} 个图片策划</p></span><span aria-hidden="true">↗</span></a>;})}</div>:!product?<div className="team-project-grid">{productItems.filter(item=>matches(item.title)).map(item=><a className="team-project-card team-directory-product" href={link({account,product:item.project_id})} key={item.id}><div className="team-project-card-top"><span className="team-kind">产品资料</span><span>{item.author.id===account?'创建的产品':'关联的共享产品'}</span></div><h3>{item.title}</h3><p>{item.material_count} 份资料 · {owned.filter(plan=>plan.source_product_id===item.project_id).length} 个图片策划</p><footer><time>{formatTaskTime(item.updated_at)}</time><span>查看图片策划 ↗</span></footer></a>)}{!!unassigned.length&&matches('未关联产品的历史作品')&&<a className="team-project-card team-directory-orphans" href={link({account,product:'unassigned'})}><span className="team-kind">历史作品</span><h3>未关联产品的历史作品</h3><p>{unassigned.length} 个策划或完整创作，保留原有查看入口。</p><footer><span>查看历史作品 ↗</span></footer></a>}</div>:<div className="team-project-grid">{visible.filter(item=>matches(item.title)).map(item=><a className="team-project-card" key={item.id} href={link({account,product,share:item.id})}><div className="team-project-card-top"><span className="team-kind">{label(item.kind)}</span><span>{item.visibility==='private'?'仅自己':item.version?'共享 v'+item.version:'制作中'}</span></div><h3>{item.title}</h3><p>{item.image_count} 张图片 · {item.material_count} 份资料</p><footer><time>{formatTaskTime(item.updated_at)}</time><span>查看流程 ↗</span></footer></a>)}</div>}
      {(!account?!accounts.some(a=>matches(a.name)):!product?!productItems.some(item=>matches(item.title))&&!(unassigned.length&&matches('未关联产品的历史作品')):!visible.some(item=>matches(item.title)))&&<section className="guided-card team-directory-empty"><h3>{query?'没有匹配的内容':!account?'暂无团队账号':!product?'暂无共享产品资料':'暂无共享图片策划'}</h3><p>{query?'试试其他搜索词。':'仅展示已允许共享的内容；完成后发布的作品会出现在对应目录。'}</p>{account&&<a href={back}>返回上一级 →</a>}</section>}
    </>}
  </section>;
}
