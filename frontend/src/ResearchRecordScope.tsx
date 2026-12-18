import { useEffect, useId, useRef, useState } from 'react';
import { apiFetch } from './apiFetch';
import './research-record-scope.css';

type Account = {id:string;username:string;name:string};
export type RecordScope = 'mine'|'team';
export default function ResearchRecordScope({endpoint,scope,ownerId,onChange,disabled=false}:{
  endpoint:string;scope:RecordScope;ownerId:string;onChange:(scope:RecordScope,ownerId:string)=>void;disabled?:boolean;
}){
  const [accounts,setAccounts]=useState<Account[]>([]),[error,setError]=useState(''),[search,setSearch]=useState('');
  const [open,setOpen]=useState(false),[loading,setLoading]=useState(false);
  const picker=useRef<HTMLDivElement>(null),trigger=useRef<HTMLButtonElement>(null),searchInput=useRef<HTMLInputElement>(null);
  const panelId=useId();
  useEffect(()=>{
    if(!open)return;
    let active=true;
    setError('');setLoading(true);
    apiFetch(endpoint+'/record-owners',{cache:'no-store',signal:AbortSignal.timeout(15000)})
      .then(async r=>{if(!r.ok)throw new Error('账号列表读取失败，请重新展开重试。');return r.json() as Promise<Account[]>;})
      .then(rows=>{if(active)setAccounts(rows);}).catch(e=>{if(active)setError(e.message);})
      .finally(()=>{if(active)setLoading(false);});
    return()=>{active=false;};
  },[endpoint,open]);
  useEffect(()=>{
    if(disabled||scope!=='team')setOpen(false);
  },[disabled,scope]);
  useEffect(()=>{
    if(!open)return;
    searchInput.current?.focus();
    const outside=(event:PointerEvent)=>{if(!picker.current?.contains(event.target as Node))setOpen(false);};
    const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'){setOpen(false);trigger.current?.focus();}};
    document.addEventListener('pointerdown',outside);
    document.addEventListener('keydown',escape);
    return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape);};
  },[open]);
  const visible=accounts.filter(a=>(a.name+' '+a.username).toLowerCase().includes(search.trim().toLowerCase()));
  const selected=accounts.find(a=>a.id===ownerId);
  const choose=(id:string)=>{
    if(scope!=='team'||ownerId!==id)onChange('team',id);
    setOpen(false);trigger.current?.focus();
  };
  return <section className="research-record-scope" aria-label="记录范围与账号筛选">
    <div className="research-scope-tabs" role="group" aria-label="记录范围">
      <button type="button" aria-pressed={scope==='mine'} disabled={disabled} onClick={()=>{setOpen(false);if(scope!=='mine')onChange('mine','');}}>我的记录</button>
      <div className="research-team-picker" ref={picker} onBlur={event=>{if(!event.currentTarget.contains(event.relatedTarget))setOpen(false);}}>
        <button type="button" ref={trigger} aria-label="团队记录" aria-pressed={scope==='team'} aria-expanded={open} aria-controls={panelId} disabled={disabled} onClick={()=>{
          if(scope!=='team')onChange('team','');
          setSearch('');setOpen(!open);
        }}>团队记录 <span className="research-scope-chevron" aria-hidden="true">⌄</span></button>
        {open&&<div className="research-account-panel" id={panelId} role="region" aria-label="选择记录所属账号">
          <div className="research-account-heading">查看团队记录<span>按账号筛选</span></div>
          <input ref={searchInput} type="search" aria-label="搜索账号" value={search} placeholder="搜索姓名或账号…" onChange={e=>setSearch(e.target.value)}/>
          <div className="research-account-options" aria-busy={loading}>
            <button type="button" className="research-account-option" aria-pressed={!ownerId} onClick={()=>choose('')}><span className="research-account-avatar" aria-hidden="true">全</span><span>全部账号<small>查看所有成员的记录</small></span><span className="research-account-check" aria-hidden="true">{!ownerId?'✓':''}</span></button>
            {loading?<p role="status">正在读取账号…</p>:error?<p role="alert">{error}</p>:visible.length===0?<p role="status">{search?'没有匹配的账号':'暂无成员记录'}</p>:visible.map(a=><button type="button" key={a.id} className="research-account-option" aria-label={a.name+(a.username&&a.username!==a.name?' · '+a.username:'')} aria-pressed={ownerId===a.id} onClick={()=>choose(a.id)}><span className="research-account-avatar" aria-hidden="true">{(a.name||a.username).slice(0,1).toUpperCase()}</span><span>{a.name||a.username}{a.username&&a.username!==a.name&&<small>{a.username}</small>}</span><span className="research-account-check" aria-hidden="true">{ownerId===a.id?'✓':''}</span></button>)}
          </div>
        </div>}
      </div>
    </div>
    <small>{scope==='mine'?'仅显示当前账号创建的记录。':<>当前：<strong>{ownerId?(selected?.name||selected?.username||'已选账号'):'全部账号'}</strong> · 历史和新记录自动共享，点击团队记录可切换账号。</>}</small>
  </section>;
}
