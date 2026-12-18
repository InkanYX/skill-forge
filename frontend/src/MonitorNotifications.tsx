import { useEffect, useState } from 'react';
import { apiFetch } from './apiFetch';

const endpoint='/api/competitor-monitor/notifications';
const kinds:Record<string,string>={price_change:'价格变化',price_deviation:'价格异常',price_deviation_unverified:'疑似价格异常',image_change:'图片变化',image_match:'原图匹配',rating_change:'评分变化',variation_split:'确认变体拆分',variation_suspected:'疑似变体拆分',parent_change:'父体变化',collection_issue:'检查未完成',recovery:'恢复正常'};
type SMTP={revision:number;enabled:boolean;host:string;port:number;security:string;username:string;sender:string;has_password:boolean};
type Preference={email:string;enabled:boolean;kinds:string[]};
type Delivery={id:string;recipient:string;subject:string;status:string;error:string;created_at:string};
type Data={is_admin:boolean;smtp_ready:boolean;smtp:SMTP|null;preference:Preference;deliveries:Delivery[]};
async function call<T>(suffix='',method='GET',body?:unknown):Promise<T>{
  const res=await apiFetch(endpoint+suffix,{method,cache:'no-store',...(body===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
  if(!res.ok){const data=await res.json().catch(()=>null);const detail=data?.detail;throw new Error(typeof detail==='string'?detail:Array.isArray(detail)?detail.map((item:{msg?:string})=>item.msg||'字段不正确').join('；'):'通知设置操作失败，请检查配置。');}
  return res.json();
}
export default function MonitorNotifications(){
  const [data,setData]=useState<Data|null>(null),[smtp,setSmtp]=useState<SMTP|null>(null),[preference,setPreference]=useState<Preference|null>(null);
  const [password,setPassword]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
  async function refresh(reset=true){const next=await call<Data>();setData(next);if(reset){setSmtp(next.smtp);setPreference(next.preference);}}
  useEffect(()=>{refresh().catch(e=>setError(e.message));const timer=setInterval(()=>{refresh(false).catch(()=>{});},5000);return()=>clearInterval(timer);},[]);
  async function act(work:()=>Promise<unknown>,success:string){setBusy(true);setError('');setMessage('');try{await work();await refresh();setPassword('');setMessage(success);}catch(e){setError(e instanceof Error?e.message:'操作失败');}finally{setBusy(false);}}
  return <section className="cm-notifications" aria-label="邮件通知设置"><header><div><span className="cm-eyebrow">ALERT DELIVERY</span><h2>让异常主动找到你</h2><p>统一发件邮箱，个人收件设置。关闭网页后，服务器仍可发送通知。</p></div><span className="cm-status">{data?.smtp_ready?'发件服务已启用':'等待配置 SMTP'}</span></header>
    {error&&<p className="cm-alert" role="alert">{error}</p>}{message&&<p className="cm-feedback" role="status">{message}</p>}
    {!data||!preference?<p>正在读取通知配置…</p>:<div className="cm-mail-layout">
      <form onSubmit={e=>{e.preventDefault();act(()=>call('/preference','PUT',preference),'个人收件设置已保存。');}}><h3>我的收件设置</h3><label>收件邮箱<input type="email" value={preference.email} onChange={e=>setPreference({...preference,email:e.target.value})} placeholder="name@company.com"/></label><label className="cm-check"><input type="checkbox" checked={preference.enabled} onChange={e=>setPreference({...preference,enabled:e.target.checked})}/>接收自己监控商品的邮件</label><div className="cm-mail-kinds">{Object.entries(kinds).map(([key,label])=><label className="cm-check" key={key}><input type="checkbox" checked={preference.kinds.includes(key)} onChange={e=>setPreference({...preference,kinds:e.target.checked?[...preference.kinds,key]:preference.kinds.filter(k=>k!==key)})}/>{label}</label>)}</div><div className="cm-actions"><button className="cm-primary" disabled={busy}>保存收件设置</button><button type="button" disabled={busy||!data.smtp_ready||!data.preference.enabled} onClick={()=>act(()=>call('/test','POST',{}),'测试邮件已排队，请查看下方发送记录及收件箱。')}>发送测试邮件</button></div><p className="cm-muted">测试使用已保存的配置。同一持续异常不会反复发送；恢复后再次异常会重新提醒。</p></form>
      {data.is_admin&&smtp?<form onSubmit={e=>{e.preventDefault();const {has_password,...values}=smtp;void has_password;act(()=>call('/smtp','PUT',{...values,...(password?{password}:{})}),'团队 SMTP 配置已保存。');}}><h3>团队发件邮箱 <small>仅管理员可配置</small></h3><div className="cm-form-grid">{(['host','port','username','sender'] as const).map(key=><label key={key}>{{host:'SMTP 服务器',port:'端口',username:'登录邮箱',sender:'发件邮箱'}[key]}<input type={key==='port'?'number':key==='host'?'text':'email'} min={1} max={65535} value={smtp[key]} onChange={e=>setSmtp({...smtp,[key]:key==='port'?Number(e.target.value):e.target.value})}/></label>)}<label>加密方式<select value={smtp.security} onChange={e=>setSmtp({...smtp,security:e.target.value})}><option value="ssl">SSL / TLS</option><option value="starttls">STARTTLS</option></select></label><label>客户端授权码<input type="password" autoComplete="new-password" value={password} placeholder={smtp.has_password?'已配置，留空保留':'填写邮箱客户端授权码'} onChange={e=>setPassword(e.target.value)}/></label></div><label className="cm-check"><input type="checkbox" checked={smtp.enabled} onChange={e=>setSmtp({...smtp,enabled:e.target.checked})}/>启用团队邮件服务</label><button className="cm-primary" disabled={busy}>保存发件配置</button><p className="cm-muted">授权码加密保存。参数以企业邮箱的 SMTP 设置为准。</p></form>:<aside><h3>你的告警，送到你的邮箱</h3><p>管理员配置团队发件服务后，在左侧保存个人邮箱和提醒类型即可。</p><p>手机需开启邮箱 App 通知。打开工作台详情仍需连接公司网络或 VPN。</p></aside>}
    </div>}
    {!!data?.deliveries.length&&<div className="cm-mail-log"><h3>我的最近发送记录</h3><table><thead><tr><th>时间</th><th>收件邮箱</th><th>主题</th><th>状态</th></tr></thead><tbody>{data.deliveries.map(row=><tr key={row.id}><td>{new Date(row.created_at).toLocaleString('zh-CN',{hour12:false})}</td><td>{row.recipient}</td><td>{row.subject}</td><td>{{queued:'待发送',sending:'发送中',sent:'已提交邮件服务器',failed:'发送失败',uncertain:'结果不明确，请核对邮箱',cancelled:'已取消'}[row.status]||row.status}{row.error&&<small>{row.error}</small>}</td></tr>)}</tbody></table></div>}
  </section>;
}
