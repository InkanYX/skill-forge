import { useEffect, useId, useRef, useState } from 'react';

/** Search stays local to the options; it never changes the dashboard query. */
export function SalesSearchSelect({label,value,options,onChange,emptyLabel='全部',disabled=false}:{label:string;value:string;options:{value:string;label:string}[];onChange:(value:string)=>void;emptyLabel?:string;disabled?:boolean}){
  const [open,setOpen]=useState(false),[search,setSearch]=useState(''),[active,setActive]=useState(0);
  const root=useRef<HTMLDivElement>(null),input=useRef<HTMLInputElement>(null),trigger=useRef<HTMLButtonElement>(null),id=useId();
  const choices=[{value:'',label:emptyLabel},...options];
  if(value&&!options.some(o=>o.value===value))choices.push({value,label:value+'（当前范围无数据）'});
  const visible=choices.filter(o=>o.label.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  function close(){setOpen(false);trigger.current?.focus();}
  function choose(v:string){onChange(v);close();}
  useEffect(()=>{if(!open)return;input.current?.focus();const outside=(e:PointerEvent)=>{if(!root.current?.contains(e.target as Node))setOpen(false);};document.addEventListener('pointerdown',outside);return()=>document.removeEventListener('pointerdown',outside);},[open]);
  useEffect(()=>{if(disabled)setOpen(false);},[disabled]);
  useEffect(()=>{root.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({block:'nearest'});},[active,search]);
  return <div className="sa-search-select" ref={root} onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))setOpen(false);}}>
    <button type="button" ref={trigger} role="combobox" aria-label={label} aria-expanded={open} aria-controls={id} aria-haspopup="listbox" disabled={disabled} onClick={()=>{setOpen(v=>!v);setSearch('');setActive(0);}} onKeyDown={e=>{if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();setOpen(true);setSearch('');setActive(0);}}}><span>{choices.find(o=>o.value===value)?.label||emptyLabel}</span><span aria-hidden="true">⌄</span></button>
    {open&&<div className="sa-search-menu"><input ref={input} type="search" aria-label={'搜索'+label} placeholder={'搜索'+label+'…'} value={search} role="combobox" aria-expanded="true" aria-controls={id} aria-activedescendant={visible[active]?id+'-'+active:undefined} onChange={e=>{setSearch(e.target.value);setActive(0);}} onKeyDown={e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();}else if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();setActive(a=>Math.max(0,Math.min(visible.length-1,a+(e.key==='ArrowDown'?1:-1))));}else if(e.key==='Enter'){e.preventDefault();if(visible[active])choose(visible[active].value);}}}/><div role="listbox" id={id} aria-label={label}>{visible.map((o,i)=><div key={o.value} id={id+'-'+i} role="option" aria-selected={i===active} data-chosen={o.value===value} onPointerMove={()=>setActive(i)} onMouseDown={e=>e.preventDefault()} onClick={()=>choose(o.value)}><span>{o.label}</span>{o.value===value&&<span aria-hidden="true">✓</span>}</div>)}{!visible.length&&<p role="status">没有匹配选项</p>}</div><small>{visible.length} 个选项 · 支持方向键与回车</small></div>}
  </div>;
}
