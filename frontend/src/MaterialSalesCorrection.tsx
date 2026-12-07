import { useEffect, useRef, useState } from 'react';
import { registryRequest as request, type MaterialRow } from './materialRegistryApi';

type Owner = {id:string;data:Record<string,string>};
type Preview = {
  token:string; counts:Record<string,number>; ownership:Record<string,string>; empty_fields:string[];
  items:{id:string;status:string;message:string;before:Record<string,string>;changes:{field:string;label:string;before:string;after:string}[]}[];
};

export default function MaterialSalesCorrection({rows,onClose,onSaved,onEdit}:{rows:MaterialRow[];onClose:()=>void;onSaved:(message:string)=>void;onEdit?:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [owners,setOwners]=useState<Owner[]>([]),[ownerId,setOwnerId]=useState(''),[search,setSearch]=useState('');
  const [preview,setPreview]=useState<Preview|null>(null),[checking,setChecking]=useState(false),[saving,setSaving]=useState(false),[error,setError]=useState(''),[retry,setRetry]=useState(0),[loading,setLoading]=useState(true);
  useEffect(()=>{const el=dialog.current!;el.showModal();return()=>el.close();},[]);
  useEffect(()=>{let live=true;request<Owner[]>('/sales-corrections/options').then(v=>{if(live)setOwners(v);}).catch(e=>{if(live)setError(e.message);}).finally(()=>{if(live)setLoading(false);});return()=>{live=false;};},[]);
  useEffect(()=>{
    let live=true;setPreview(null);if(!ownerId)return;
    setChecking(true);setError('');
    request<Preview>('/sales-corrections/check','POST',{records:rows.map(({id,revision})=>({id,revision})),sales_record_id:ownerId}).then(v=>{if(live)setPreview(v);}).catch(e=>{if(live)setError(e.message);}).finally(()=>{if(live)setChecking(false);});
    return()=>{live=false;};
  },[ownerId,rows,retry]);
  const target=owners.find(o=>o.id===ownerId);
  const filtered=owners.filter(o=>Object.values(o.data).join(' ').toLowerCase().includes(search.trim().toLowerCase()));
  async function save(){
    if(!preview)return;setSaving(true);setError('');
    try{const report=await request<{updated:number;skipped:number}>('/sales-corrections/confirm','POST',{records:rows.map(({id,revision})=>({id,revision})),sales_record_id:ownerId,token:preview.token});onSaved(`已更正 ${report.updated} 条关系的销售归属，${report.skipped} 条无需变更；已导入报表的归属已同步更新。`);}
    catch(e){setError((e as Error).message);setPreview(null);}finally{setSaving(false);}
  }
  return <dialog ref={dialog} className="mr-dialog mr-dialog-wide mr-owner-dialog" aria-label="更正销售归属" onCancel={e=>{e.preventDefault();if(!saving)onClose();}}>
    <header><div><span className="mr-eyebrow">SALES OWNERSHIP</span><h2>更正销售归属 <small>已选 {rows.length} 条关系</small></h2></div><button className="mr-icon" aria-label="关闭" disabled={saving} onClick={onClose}>×</button></header>
    <p className="mr-muted">选择正确的销售，自动同步销售字段、部门、团队和小组，并更新已导入销售、广告报表的归属。原始金额不变。可跨页勾选关系，逐条核对本次变更。</p>
    <div className="mr-owner-layout"><section className="mr-owner-picker"><label>搜索销售<input aria-label="搜索目标销售" placeholder="姓名、拼音、部门或团队" value={search} disabled={saving} onChange={e=>setSearch(e.target.value)}/></label><div className="mr-owner-options" role="group" aria-label="目标销售">{filtered.map(o=><button type="button" key={o.id} disabled={saving} aria-pressed={ownerId===o.id} className={ownerId===o.id?'chosen':''} onClick={()=>setOwnerId(o.id)}><strong>{o.data.sales||o.data.sales_key}</strong><span>{o.data.department||'部门未填写'} · {o.data.team||'团队未填写'}</span><small>{o.data.group||'小组未填写'} · {o.data.sales_key}</small></button>)}{!filtered.length&&<p>{loading?'正在读取销售…':'没有匹配的销售，请先在销售归属中维护资料。'}</p>}</div></section>
    <section className="mr-owner-summary"><h3>自动同步的归属</h3>{target?<dl className="mr-details">{Object.entries({sales:'销售',sales_key:'销售字段',department:'部门',team:'团队',group:'小组'}).map(([k,v])=><div key={k}><dt>{v}</dt><dd>{target.data[k]||'清空原值（新归属未填写）'}</dd></div>)}</dl>:<p className="mr-muted">从左侧选择目标销售。</p>}<p className="mr-muted">产品、ASIN、SKU、店铺账号及业务链接名保持原有资料，历史来源和每次修改均可追溯。</p></section></div>
    {checking&&<p role="status">正在核对所选关系…</p>}
    {preview&&<section className="mr-manual-diff"><h3>变更预览 · {preview.counts.ready||0} 条待更正 · {preview.counts.unchanged||0} 条无需变更{preview.counts.invalid?` · ${preview.counts.invalid} 条冲突`:''}</h3>{preview.empty_fields.length>0&&<p className="mr-owner-warning">新销售的{preview.empty_fields.join('、')}未填写，对应旧值会清空，避免保留原销售的归属。</p>}<div className="mr-owner-diffs">{preview.items.map(item=><article className="mr-correction-row" key={item.id}><strong>{item.before.spu||'未填 SPU'} · {item.before.seller_sku} · {item.before.account} / {item.before.marketplace}</strong>{item.message?<p role="alert">{item.message}</p>:item.changes.length?item.changes.map(c=><p key={c.field}>{c.label}：<del>{c.before||'空'}</del> → <ins>{c.after||'清空'}</ins></p>):<p className="mr-muted">归属一致，无需变更</p>}</article>)}</div></section>}
    {error&&<p role="alert" className="feedback feedback-error">{error}{ownerId&&<button disabled={saving||checking} onClick={()=>setRetry(v=>v+1)}>重新核对</button>}</p>}
    <footer>{onEdit&&<button className="button-secondary" disabled={saving} onClick={onEdit}>更正其他字段</button>}<button className="button-secondary" disabled={saving} onClick={onClose}>取消</button><button className="button-primary" disabled={saving||checking||!preview||!preview.counts.ready||!!preview.counts.invalid} onClick={()=>void save()}>{saving?'正在保存…':`确认更正 ${preview?.counts.ready||0} 条关系`}</button></footer>
  </dialog>;
}
