import { useEffect, useRef, useState } from 'react';
import { marketRequest, type Data } from './marketInsightApi';
import { formatTaskTime } from './imageTaskApi';

interface Report {
  title: string; generated_at: string; scope: {marketplace:string;provider:string;category_id:string;month:string};
  sections: {id:string;title:string;available:boolean;observations:string[];source_ids:string[]}[];
  sources: {id:string;section:string;provider:string;tool:string;arguments:Data;captured_at:string;reused_from?:string;data_month?:string;period_start?:string;period_end?:string;window:string;sample_count?:number;currency?:string}[];
  missing: {section:string;title:string;reason:string}[]; warnings:string[]; questions:string[]; notes:string; limitations:string;
}

function markdown(report: Report): string {
  const scope = report.scope;
  return [`# ${report.title}`, `生成时间：${report.generated_at}`, `站点：${scope.marketplace} · 来源：${scope.provider} · 类目：${scope.category_id} · 请求月份：${scope.month || '最新可用'}`,
    report.limitations, ...report.sections.flatMap(s => [`## ${s.title}`, ...(s.available ? s.observations.map(t => '- ' + t) : ['资料不足，待补充。']), `来源：${s.source_ids.join('、') || '无'}`]),
    '## 待验证问题', ...report.questions.map(t => '- ' + t), '## 资料缺口', ...report.missing.map(s => '- ' + s.title + '：' + s.reason),
    ...report.warnings.map(w => '注意：' + w), '## 用户研究笔记（未验证）', report.notes || '暂无', '## 来源索引',
    ...report.sources.flatMap(s => [`### ${s.id}`, `工具：${s.tool} · 保存于：${s.captured_at} · 来源记录：${s.reused_from || s.id}`,
      `实际月份：${s.data_month || '未提供'} · 期间：${s.period_start || '未提供'} 至 ${s.period_end || '未提供'} · 窗口：${s.window} · 样本档位：${s.sample_count ?? '来源未提供'} · 币种：${s.currency || '来源未提供'}`,
      '```json', JSON.stringify(s.arguments, null, 2), '```'])].join('\n\n');
}

export default function MarketReport({studyId, provider, categoryId, month, onSection}: {
  studyId:string;provider:string;categoryId:string;month:string;onSection:(section:string)=>void;
}) {
  const [report, setReport] = useState<Report | null>(null), [busy,setBusy] = useState(false), [error,setError] = useState('');
  const live = useRef(true);
  useEffect(() => {live.current = true; return () => {live.current = false;};}, []);
  async function generate() {
    setBusy(true); setError('');
    try {
      const value = await marketRequest<Report>(`/studies/${studyId}/report?` + new URLSearchParams({provider, category_id:categoryId, month}));
      if (live.current) setReport(value);
    } catch(e) {if(live.current)setError(e instanceof Error ? e.message : '整理失败，请重试。');}
    finally {if(live.current)setBusy(false);}
  }
  function download() {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([markdown(report)], {type:'text/markdown;charset=utf-8'}));
    const a = document.createElement('a'); a.href = url; a.download = `市场调研报告-${categoryId.replace(/[^a-zA-Z0-9_-]/g,'_')}-${month || 'latest'}.md`; a.click(); URL.revokeObjectURL(url);
  }
  return <section className="mi-panel mi-report" aria-label="完整调研报告">
    <div className="mi-section-heading"><div><span className="mi-report-kicker">RESEARCH BRIEF</span><h3>03 / 整理调研报告</h3></div><button className="button-secondary" disabled={busy} onClick={()=>void generate()}>{busy?'正在整理…':report?'重新整理已保存数据':'整理调研报告'}</button></div>
    <p className="mi-muted">仅使用当前类目与统计范围内的已保存结果，不调用 MCP、不消耗查询额度。报告以规则整理数据，资料不足时明确标记，不编造结论。</p>
    {error&&<p role="alert" className="feedback feedback-warning">{error}</p>}
    {report&&<>
      <div className="mi-report-meta"><span>{report.scope.marketplace} · {provider==='xiyou'?'西柚洞察':'卖家精灵'} · {month||'最新可用窗口'}</span><span>已覆盖 {report.sections.filter(s=>s.available).length} / 5 项</span><button className="button-secondary" onClick={download}>导出报告 Markdown ↗</button></div>
      <p className="mi-muted">整理于 {formatTaskTime(report.generated_at)} · 完整原始快照可通过页面上方“导出调研记录”保存。</p>
      {report.warnings.map((w,i)=><p className="feedback feedback-warning" key={i}>{w}</p>)}
      <div className="mi-report-grid">{report.sections.map((section,i)=><article key={section.id} className={section.available?'':'is-missing'}><span className="mi-report-number">0{i+1}</span><h4>{section.title}</h4>{section.available?<>{section.observations.map((t,j)=><p key={j}>{t}</p>)}<small>来源记录：{section.source_ids.join('、')}</small></>:<><p>尚缺可分析的成功结果，暂不形成结论。</p>{provider==='sellersprite'&&<button className="button-secondary" onClick={()=>onSection(section.id)}>前往{section.title} →</button>}</>}</article>)}</div>
      <div className="mi-report-questions"><h4>待验证问题与下一步</h4><ol>{report.questions.map(q=><li key={q}>{q}</li>)}</ol><p className="mi-muted">以上为研究检查项，尚未得到事实验证。{report.missing.length?`仍有 ${report.missing.length} 个模块需要补充数据。`:'已覆盖各模块，仍需核实业务判断。'}</p></div>
      {report.notes&&<details className="mi-source"><summary>用户研究笔记（未验证）</summary><p>{report.notes}</p></details>}
      <details className="mi-source"><summary>报告口径与来源索引 · {report.sources.length} 条记录</summary><p>{report.limitations}</p>{report.sources.map(s=><div key={s.id}><strong>{s.id}</strong><p>{s.tool} · {s.window} · 实际月份 {s.data_month||'未提供'} · 实际期间 {s.period_start||'未提供'} 至 {s.period_end||'未提供'} · 样本档位 {s.sample_count??'未提供'} · 币种 {s.currency||'未提供'} · {formatTaskTime(s.captured_at)}</p><pre>{JSON.stringify(s.arguments,null,2)}</pre></div>)}</details>
    </>}
  </section>;
}
