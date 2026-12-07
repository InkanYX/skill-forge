import { useId, useState, type ReactNode } from 'react';

/** Keep children mounted so folding never clears selections, requests or chart state. */
export function SalesPanel({title,header,children,className='',defaultOpen=true}:{title:string;header:ReactNode;children:ReactNode;className?:string;defaultOpen?:boolean}){
  const [open,setOpen]=useState(defaultOpen),id=useId();
  return <section className={'sa-panel sa-fold-panel '+className} aria-label={title}>
    <header>{header}<button type="button" className="sa-fold-toggle" aria-label={(open?'折叠':'展开')+title} aria-expanded={open} aria-controls={id} onClick={()=>setOpen(v=>!v)}><span aria-hidden="true" className={open?'':'closed'}>⌃</span>{open?'折叠':'展开'}</button></header>
    <div id={id} className="sa-panel-body" hidden={!open}>{children}</div>
  </section>;
}
