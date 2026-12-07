import { useEffect, useId, useRef, useState } from 'react';

export function SalesMultiSelect({label,value,options,onChange,emptyLabel='全部（不限制）'}:{
  label:string;value:string[];options:{value:string;label:string}[];onChange:(value:string[])=>void;emptyLabel?:string;
}){
  const [open,setOpen]=useState(false),[search,setSearch]=useState(''),[active,setActive]=useState(0);
  const root=useRef<HTMLDivElement>(null),input=useRef<HTMLInputElement>(null),trigger=useRef<HTMLButtonElement>(null),id=useId();
  const knownLabels=useRef(new Map<string,string>());
  for(const option of options)knownLabels.current.set(option.value,option.label);
  const choices=[...options,...value.filter(v=>!options.some(o=>o.value===v)).map(v=>({value:v,label:(knownLabels.current.get(v)||'已选项')+'（当前范围无数据）'}))];
  const visible=choices.filter(o=>o.label.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  const summary=value.length?`${value.length} 项已选 · ${value.slice(0,2).map(v=>choices.find(o=>o.value===v)?.label||v).join('、')}`:emptyLabel;
  function close(){setOpen(false);trigger.current?.focus();}
  function toggle(v:string){onChange(value.includes(v)?value.filter(x=>x!==v):[...value,v]);}
  useEffect(()=>{
    if(!open)return;input.current?.focus();
    const outside=(e:PointerEvent)=>{if(!root.current?.contains(e.target as Node))setOpen(false);};
    document.addEventListener('pointerdown',outside);return()=>document.removeEventListener('pointerdown',outside);
  },[open]);
  useEffect(()=>{if(open)document.getElementById(id+'-'+active)?.scrollIntoView({block:'nearest'});},[active,open,id]);
  useEffect(()=>{if(open)document.getElementById(id)?.scrollTo({top:0});},[search,open,id]);
  return <div className="sa-search-select sa-multi-select" ref={root} onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))setOpen(false);}} onKeyDown={e=>{if(e.key==='Escape'&&open){e.preventDefault();e.stopPropagation();close();}}}>
    <button ref={trigger} type="button" role="combobox" aria-label={label} aria-expanded={open} aria-controls={id} aria-haspopup="listbox" title={summary} onClick={()=>{setOpen(v=>!v);setSearch('');setActive(0);}}><span>{summary}</span><span aria-hidden="true">⌄</span></button>
    {open&&<div className="sa-search-menu"><input ref={input} type="search" role="combobox" aria-expanded="true" aria-activedescendant={visible[active]?id+'-'+active:undefined} aria-label={'搜索'+label} placeholder={'搜索'+label+'…'} value={search} aria-controls={id} onChange={e=>{setSearch(e.target.value);setActive(0);}} onKeyDown={e=>{
      if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();}
      else if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();setActive(a=>Math.max(0,Math.min(visible.length-1,a+(e.key==='ArrowDown'?1:-1))));}
      else if(e.key==='Enter'){e.preventDefault();if(visible[active])toggle(visible[active].value);}
    }}/><div className="sa-multi-actions"><button type="button" onClick={()=>onChange([...new Set([...value,...visible.map(o=>o.value)])])}>全选搜索结果</button><button type="button" onClick={()=>onChange([])}>清空限制</button></div>
      <div role="listbox" id={id} aria-label={label} aria-multiselectable="true">{visible.map((o,i)=><button type="button" key={o.value} id={id+'-'+i} role="option" aria-selected={value.includes(o.value)} data-active={i===active} onPointerMove={()=>setActive(i)} onClick={()=>toggle(o.value)}><i aria-hidden="true">{value.includes(o.value)?'✓':''}</i><span>{o.label}</span></button>)}{!visible.length&&<p role="status">没有匹配选项</p>}</div>
      <footer><small>{value.length?`已选 ${value.length} 项`:'当前不限制此维度'}</small><button type="button" onClick={close}>完成</button></footer>
    </div>}
  </div>;
}
