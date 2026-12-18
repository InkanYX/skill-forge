export type BrowserSessionInfo={mode?:'incognito'|'persistent';storage_reused:boolean;last_human_verification_at?:string|null};

export default function MonitorBrowserSession({session,waiting=false}:{session?:BrowserSessionInfo;waiting?:boolean}){
  if(waiting)return <p className="cm-tip" role="status">正在等待同账号、同站点的浏览器会话；未消耗采集重试次数。</p>;
  if(!session)return null;
  if(session.mode==='incognito')return <p className="cm-tip" aria-label="浏览器会话状态">本次使用 Chrome 无痕会话，不复用历史 Cookie；任务结束后清除本次站点存储。{session.last_human_verification_at&&<> 本次人工验证完成：{new Date(session.last_human_verification_at).toLocaleString('zh-CN',{hour12:false})}。</>} 无痕模式仍可能需要人工验证。</p>;
  return <p className="cm-tip" aria-label="浏览器会话状态">{session.storage_reused?'已沿用此账号在该站点保存的浏览器会话。':'本次建立此账号的专用浏览器会话，后续任务可继续沿用。'}{session.last_human_verification_at&&<> 最近人工验证完成：{new Date(session.last_human_verification_at).toLocaleString('zh-CN',{hour12:false})}。</>} 品牌发现与商品监控共用，验证是否仍有效由网站决定。</p>;
}
