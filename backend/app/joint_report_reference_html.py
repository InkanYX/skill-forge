"""Offline reference report; the model supplies evidence, not page structure."""
import html
import json

from app.joint_report_template import PROFILE, svg_chart, family_caption

CSS = """
:root{color-scheme:dark}*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:#0a1220;color:#dae5f4;font:16px/1.85 'Microsoft YaHei',system-ui,sans-serif}main{max-width:1200px;margin:auto;padding:44px 28px 70px}a{color:#67e8d3;text-decoration:none}a:hover{text-decoration:underline}h1{font-size:34px;line-height:1.4;color:#f6f9ff;margin:20px 0}h2{font-size:24px;color:#f3f7ff;margin:0 0 22px}h3{font-size:19px;margin:26px 0 12px;color:#eff6ff}p{margin:12px 0 18px}.badge{display:inline-block;color:#67e8d3;border:1px solid #32504e;background:#102826;border-radius:30px;padding:4px 14px;font-size:13px}.meta,.note{font-size:14px;color:#9eb1c9}.intro{font-size:17px}.downloads{display:flex;gap:24px;margin:22px 0}.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin:26px 0}.kpi,.report-chart{background:#111f31;border:1px solid #26394f;border-radius:14px;padding:22px}.kpi b{display:block;color:#5eead4;font-size:28px;line-height:1.4;margin:8px 0}.kpi span{font-size:14px}.kpi small{display:block;color:#9eb1c9;font-size:12px;line-height:1.6}.report-chart{margin:22px 0}.report-chart h3{margin:0 0 14px}.trend-svg{display:block;width:100%;height:auto;min-height:230px}.trend-svg text{fill:#9eb1c9;font-size:12px;font-family:'Microsoft YaHei',system-ui,sans-serif}.trend-svg circle:hover,.trend-svg circle:focus{r:8;stroke:white;stroke-width:2}.legend{display:flex;gap:24px;flex-wrap:wrap;font-size:13px;margin-bottom:8px}.brand-row{display:grid;grid-template-columns:180px 1fr 70px;gap:18px;align-items:center;margin:14px 0;font-size:14px}.brand-track{height:14px;background:#1b2d43;border-radius:4px;overflow:hidden}.brand-track i{display:block;height:100%;background:#5eead4;border-radius:4px}.brand-row b{font-weight:500;color:#67e8d3;text-align:right}.report-chapter{border-top:1px solid #26394f;margin-top:42px;padding-top:28px;scroll-margin-top:24px}.report-section p{white-space:pre-wrap}.table-scroll{overflow:auto;margin:18px 0 12px;border:1px solid #26394f;border-radius:10px}table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:12px 14px;text-align:left;vertical-align:top;border-bottom:1px solid #26394f}th{background:#192a40;color:#eaf4ff;white-space:nowrap}tr:nth-child(even){background:#101e30}tbody tr:last-child td{border-bottom:0}.missing-cell{color:#9eb1c9;padding:24px}.chart-missing{min-height:190px;display:grid;place-items:center;color:#9eb1c9;border:1px dashed #33465f;border-radius:10px;text-align:center;padding:24px}details{margin:12px 0;color:#9eb1c9;font-size:13px}summary{cursor:pointer;color:#67e8d3}.evidence{overflow-wrap:anywhere}.report-nav{display:flex;flex-wrap:wrap;gap:6px 18px;padding:14px 0;border-block:1px solid #26394f;font-size:13px;margin:20px 0}.sample-search{width:100%;border:1px solid #33465f;border-radius:8px;background:#111f31;color:#dae5f4;padding:13px 16px;font:inherit}.support{font-size:13px;color:#9eb1c9}.support summary{padding:8px 0}.billing{border-top:1px solid #26394f;margin-top:36px;padding-top:24px;color:#9eb1c9;font-size:13px}.pill{color:#fbbf24}.source-table td{overflow-wrap:anywhere;max-width:380px}.verdict{color:#67e8d3}.note{white-space:pre-wrap}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)}@media print{body{background:white;color:#111}h1,h2,h3,th{color:#111}.report-chart,.kpi{background:#f4f8fb;break-inside:avoid}.report-nav,.sample-search{display:none}.note,.meta{color:#444}}
"""
CSS += """
.insight-section{padding:8px 0 22px}.insight-section h3{font-size:20px;line-height:1.55;max-width:950px}.insight-rows{margin:14px 0;border-left:3px solid #5eead4;padding-left:20px}.insight-rows>div{display:grid;grid-template-columns:88px minmax(0,1fr);gap:16px;padding:10px 0;border-bottom:1px solid #203146}.insight-rows>div:last-child{border-bottom:0}.insight-rows dt{color:#9eb1c9;font-size:13px;padding-top:3px}.insight-rows dd{margin:0;line-height:1.75;white-space:pre-wrap}.insight-rows [data-insight="conclusion"] dd{color:#f1faf9;font-weight:600}.insight-rows [data-insight="action"] dd{color:#8fdfd0}.insight-rows [data-insight="caveat"] dd{color:#dec591;font-size:14px}.analysis-detail{background:#0e1a2a}.analysis-detail p{font-size:14px}.insight-excerpt{color:#c6d5e7;max-width:980px}@media print{.insight-rows dd,.insight-rows [data-insight="conclusion"] dd{color:#111}}
.visual-grid[data-analysis-visuals="traffic"]{grid-template-columns:minmax(0,1fr)}
.horizontal-svg{display:block;width:100%;height:auto;margin:16px 0}.horizontal-svg text{fill:#b9cce1;font:15px 'Microsoft YaHei',sans-serif}.horizontal-svg rect:focus{stroke:#fff;stroke-width:2}
.visual-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.visual-grid .report-chart{margin:12px 0}.compact-details{border:1px solid #26394f;border-radius:10px;padding:10px 18px;margin:18px 0}.compact-details>summary{font-size:14px}.metric-scope{font-size:12px;color:#9eb1c9;line-height:1.6}.brand-row{grid-template-columns:minmax(100px,180px) 1fr 70px}.report-chart .note{margin-bottom:0}.report-chapter>h2{letter-spacing:.04em}.sample-table>summary{font-size:18px;padding:12px 0}.coverage-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.coverage-item{background:#111f31;border:1px solid #26394f;border-radius:10px;padding:14px}.coverage-item b{display:block;color:#eff6ff}.coverage-item p{font-size:12px;line-height:1.6;margin:8px 0 0}@media print{.compact-details{break-inside:avoid}}
"""


def render_html(report):
    from app.joint_report_layout import VISIBLE_CHAPTERS as CHAPTERS, display, cell_text
    from app.joint_research_report import billing_text
    from app.joint_report_insights import summary_parts
    visible_summary, original_summary = summary_parts(report)
    r = {**report, 'summary': visible_summary}
    esc = lambda x: html.escape(str(x), quote=True)
    def evidence(refs):
        return '<details class="evidence"><summary>查看证据</summary>'+esc(', '.join(dict.fromkeys(refs)))+'</details>' if refs else ''
    from app.joint_report_insights import section_html
    def note_details(note):
        return '<details class="support"><summary>数据说明</summary><p class="note">'+esc(note)+'</p></details>' if note else ''
    def table_html(table):
        columns = table['columns']
        head = ''.join('<th scope="col">'+esc(c['label'])+'</th>' for c in columns)
        rows = ''.join('<tr>'+''.join('<td title="'+esc(', '.join(row[c['key']].get('refs', [])))+'">'+esc(cell_text(row[c['key']]))+'</td>' for c in columns)+'</tr>' for row in table['rows'])
        if not rows: rows = f'<tr><td class="missing-cell" colspan="{len(columns)}">未取得对应证据。保留本板块，待更新数据后补齐。</td></tr>'
        return '<section data-table-slot="'+esc(table.get('slot') or '')+'"><h3>'+esc(table['title'])+'</h3>'+note_details(table.get('note', ''))+'<div class="table-scroll"><table><thead><tr>'+head+'</tr></thead><tbody>'+rows+'</tbody></table></div></section>'
    def table_visual(table):
        specs = {
            'competitor_compare': ('brand_asin', [('seller_sales', '代表商品近期销量 · 卖家精灵', '件'), ('price', '代表商品报价对照', '来源币种')]),
            'traffic': ('asin', [('organic', '自然与广告流量结构 · 近7日', '%')]),
            'keywords': ('keyword', [('cpc', '关键词广告点击成本', '美元')])}
        spec = specs.get(table.get('slot'))
        if not spec: return ''
        label, fields = spec
        visuals = []
        for key, title, unit in fields:
            valid = [row for row in table['rows'] if type(row[key]['value']) in (int, float)]
            valid = sorted(valid, key=lambda row: row[key]['value'], reverse=True)[:10]
            if not valid: continue
            series = []
            for field, name in ([(key, '自然流量'), ('paid', '广告流量')] if table['slot'] == 'traffic' else [(key, title)]):
                series.append({'name': name, 'points': [{'label': str(row[label]['value']), 'value': row[field]['value'],
                    'ref': ', '.join(row[field]['refs'])} for row in valid]})
            chart = {'title': title, 'unit': unit, 'kind': 'horizontal_bar', 'series': series}
            legend = '<div class="legend">'+''.join('<span style="color:'+['#5eead4','#a5b4fc'][i%2]+'">● '+esc(s['name'])+'</span>' for i,s in enumerate(series))+'</div>' if len(series) > 1 else ''
            visuals.append('<section class="report-chart" data-derived-chart="'+esc(table['slot']+'-'+key)+'"><h3>'+esc(title)+'</h3>'+legend+svg_chart(chart)+note_details('展示前10项有效样本；完整数据见明细。'+table.get('note', ''))+'</section>')
        return '<div class="visual-grid">'+''.join(visuals)+'</div>' if visuals else ''
    def chart_html(slot, index, title, unit):
        chart = r['charts'][index] if index is not None else None
        legend = '' if chart is None else ''.join('<span style="color:'+['#5eead4','#a5b4fc','#fbbf24','#f472b6'][i%4]+'">● '+esc(s['name'])+'</span>' for i,s in enumerate(chart['series']))
        content = svg_chart({**chart, 'slot': slot}) if chart else '<div class="chart-missing">未取得可绘制的'+esc(title)+'证据；不以其他指标替代。</div>'
        note = chart.get('note', '') if chart else '更新对应研究数据后，可根据已保存证据另存报告。'
        coverage = r.get('family_monthly_coverage', []) if slot == 'sales_history' else []
        caption = ''
        if coverage:
            last = coverage[-1]
            caption = '<p class="note" data-family-coverage>'+esc(f"{last['month']} 家族覆盖 {last['covered']}/{last['expected']}"+(' · 数据未齐' if not last['complete'] else ' · 已覆盖全部所选家族'))+'</p>'
            caption += '<p class="note" data-family-history-notice>'+esc(r.get('family_history_notice', ''))+'</p>'
            gaps = r.get('family_history_gaps', [])
            if gaps:
                caption += '<details class="compact-details"><summary>查看家族历史缺口</summary>'+''.join(
                    '<p>'+esc(g['parent']+'：缺少 '+', '.join(g['missing_months'])+'。'+g['reason'])+'</p>' for g in gaps)+'</details>'
        return f'<section class="report-chart" data-visual-slot="{esc(slot)}" data-chart-index="{index if index is not None else -1}"><h3>{esc(title)}</h3><div class="legend">{legend}</div>'+content+caption+note_details(note+' 单位：'+unit)+'</section>'
    parts = []
    used = {v['index'] for v in r['template_overview'] if v['index'] is not None}
    for i, (key, title) in enumerate(CHAPTERS, 1):
        part = next(p for p in r['chapters'] if p['id'] == key)
        body = []
        if key == 'decision': body += ['<p class="intro"><strong class="verdict">'+esc(r['verdict'])+'</strong></p>']
        if key == 'scope':
            body += ['<p>研究主题：'+esc(r['topic'])+'；站点：'+esc(r['marketplace'])+'；研究期间：'+esc(r['start_month'])+'—'+esc(r['end_month'])+'。</p><p class="note">样本不等于类目全市场。卖家精灵与西柚分别保留统计口径，父体、子体与不同期间的销量不直接相加。</p>']
        for section in part['sections']:
            if section.get('slot') == 'new_entries': continue
            body += [section_html(section, evidence(section['refs']))]
        compiled_charts = [ci for ci,c in enumerate(r['charts']) if c.get('chapter') == key
                           and (c.get('slot') or '').startswith(('structure_', 'concentration_', 'entry_', 'depth_'))]
        if compiled_charts:
            body += ['<div class="visual-grid" data-analysis-visuals="'+esc(key)+'">']
            body += [chart_html(r['charts'][ci]['slot'], ci, r['charts'][ci]['title'], r['charts'][ci]['unit']) for ci in compiled_charts]
            body += ['</div>']
            used.update(compiled_charts)
        for table in r['template_tables']:
            if table['chapter'] != key: continue
            visual = table_visual(table)
            body += [visual]
            if table['slot'] in ('parent_history', 'sources', 'market_structure', 'market_concentration', 'entry_profiles', 'keyword_depth') or visual or len(table['rows']) > 12:
                body += ['<details class="compact-details" data-detail-slot="'+esc(table['slot'])+'"><summary>'+esc(table['title'])+' · '+str(len(table['rows']))+'条明细</summary>'+table_html(table)+'</details>']
            else:
                body += [table_html(table)]
        if key == 'competitors':
            body += ['<h3 data-subsection="new_entries">新入场信号：可跟踪，暂不视为成功案例</h3>']
            entries = [s for s in part['sections'] if s.get('slot') == 'new_entries']
            body += [section_html(s, evidence(s['refs'])) for s in entries] or ['<p class="note">尚未取得可核验的新品上架与表现证据。</p>']
        if key == 'reviews':
            body += ['<p class="note">评论为研究期采样，主题提及数不代表故障率或全市场占比；同条评论可能涉及多个主题。产品配置主张仍需 Listing 或测试依据。</p>']
            if r['review_coverage']:
                body += ['<details class="support"><summary>评论采集覆盖窗口</summary><div class="table-scroll"><table><thead><tr><th>来源</th><th>ASIN</th><th>状态</th><th>开始</th><th>结束</th><th>返回条数</th></tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(display(c.get(k)))+'</td>' for k in ('source','asin','collection_status','start','end','returned'))+'</tr>' for c in r['review_coverage'])+'</tbody></table></div></details>']
        if key == 'strategy' and not part['sections']:
            body += ['<p class="note">尚无足够证据给出产品定位和进入条件；不自动推断建议价位或利润。</p>']
        if key == 'limitations': body += ['<ul>'+''.join('<li>'+esc(x)+'</li>' for x in r['limitations'])+'</ul><p>'+esc(billing_text(r))+'</p>']
        if key == 'sources': body += ['<p class="note">每个表格数值和图表点均保留引用路径；原始响应与本报告一同保存，可离线复核。</p><a href="research_data.json" download>研究数据与审计 JSON ↓</a>']
        # Legacy/custom evidence remains readable, without changing the fixed template.
        extras = [t for t in part['tables'] if not t.get('slot') and not any({c['key'] for c in fixed['columns']} <= {c['key'] for c in t['columns']} for fixed in r['template_tables'] if fixed['chapter'] == key)]
        chart_indices = [ci for ci,c in enumerate(r['charts']) if c.get('chapter') == key and ci not in used]
        if key == 'reviews':
            body += [chart_html('review_evidence', ci, r['charts'][ci]['title'], r['charts'][ci]['unit']) for ci in chart_indices]
            chart_indices = []
        if extras or chart_indices:
            body += ['<details class="support"><summary>补充来源表格与图表</summary>']
            body += [table_html(t) for t in extras]
            body += [chart_html('supplementary', ci, r['charts'][ci]['title'], r['charts'][ci]['unit']) for ci in chart_indices]
            body += ['</details>']
        parts.append(f'<article class="report-chapter" id="chapter-{key}"><h2>{i}. {esc(title)}</h2>'+''.join(body)+'</article>')
    family_rows = [[row[k]['value'] for k in ('brand','asin','parent','price','sales','months')] for row in r['template_families']]
    caption = family_caption(r['template_families'])
    sample = '<details class="report-chapter sample-table"><summary>'+esc(caption)+'</summary><label class="sr-only" for="product-search">搜索商品样本</label><input class="sample-search" id="product-search" placeholder="输入品牌 / ASIN / 父体筛选"><p class="note" id="product-count">'+str(len(family_rows))+' 组样本</p><p class="note">仅在父体关系已核实后合并家族。未取得同口径西柚近30天销量时保留缺失，不使用另一来源填充。</p><div class="table-scroll"><table id="product-table"><thead><tr>'+''.join('<th>'+c+'</th>' for c in ('品牌','代表ASIN','父体','代表报价','西柚近30天','有数据月数'))+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(display(v))+'</td>' for v in row)+'</tr>' for row in family_rows)+'</tbody></table></div></details>'
    metric_parts = []
    display_metrics = [next((v for v in r.get('observed_variant_metrics', []) if v['slot'] == m['slot']), m)
                       if m['value'] is None and m['slot'] == 'cr5' else m for m in r['template_metrics']]
    for m in display_metrics:
        value = display(m['value'])
        if m['value'] is not None:
            if m['slot'] == 'recent_revenue': value = '$'+value
            elif m['unit'] == '%': value += '%'
        label = m['label']+(' / '+m['unit'] if m['unit'] != '%' else '')
        metric_parts.append('<div class="kpi" data-metric-slot="'+m['slot']+'" title="'+esc(m['period']+' · '+m['scope']+' · '+', '.join(m['refs']))+'"><b>'+esc(value)+'</b><span>'+esc(label)+'</span><small data-metric-period>'+esc(m['period'])+'</small>'+('<small>'+esc(m['scope'])+'</small>' if m.get('coverage') else '')+'</div>')
    metrics = ''.join(metric_parts)
    overview = ''.join(chart_html(v['slot'], v['index'], v['title'], v['unit']) for v in r['template_overview'])
    nav = ''.join(f'<a href="#chapter-{key}">{i}. {esc(title)}</a>' for i,(key,title) in enumerate(CHAPTERS,1))
    js = """document.getElementById('product-search').addEventListener('input',e=>{const term=e.target.value.toLowerCase();let count=0;document.querySelectorAll('#product-table tbody tr').forEach(row=>{row.hidden=!row.textContent.toLowerCase().includes(term);if(!row.hidden)count++});document.getElementById('product-count').textContent=count+' 组样本'});const version=new URLSearchParams(location.search).get('version');if(version&&/^\\d+$/.test(version)){document.querySelectorAll('a[download]').forEach(a=>{if(['market_report.md','research_data.json'].includes(a.getAttribute('href')))a.setAttribute('href',a.getAttribute('href')+'?version='+version+'&download=true')})}"""
    data = json.dumps(r['charts'], ensure_ascii=False, allow_nan=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    metric_notes = ''.join('<p>'+esc(m['label']+'：'+m['period']+' · '+m['scope'])+'</p>'+evidence(m['refs']) for m in display_metrics)
    if original_summary:
        metric_notes += '<details class="analysis-detail"><summary>查看原有完整总评</summary><p>'+esc(original_summary)+'</p></details>'
    if r.get('data_status_label'):
        metric_notes += '<h3>数据覆盖</h3><p role="status">'+esc(r['data_status_label'])+'</p>'+''.join('<p>'+esc(c['title'])+'：'+('已覆盖' if c['complete'] else '尚缺 '+str(c['missing_count'])+' 项；'+c.get('reason',''))+'</p>' for c in r.get('coverage_summary', []))
    metric_notes = '<details class="compact-details" data-report-audit><summary>统计口径与数据覆盖'+(' · 部分数据待补齐' if r.get('data_status') == 'partial' else '')+'</summary>'+metric_notes+'<h3>来源限制</h3><ul>'+''.join('<li>'+esc(note)+'</li>' for note in r['limitations'])+'</ul><p>完整来源和原始响应见数据与审计下载。</p></details>'
    return '<!DOCTYPE html><html lang="zh-CN" data-report-template="'+PROFILE+'"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+esc(r['title'])+'</title><style>'+CSS+'</style></head><body><main><header><span class="badge">卖家精灵 × 西柚洞察</span><h1>'+esc(r['title'])+'<br>'+esc(r.get('headline') or r['verdict'])+'</h1><p class="meta">'+esc(r['start_month'])+'—'+esc(r['end_month'])+' · 采集于'+esc(r['collected_at'][:10])+' · '+esc(r['marketplace'])+' Amazon '+esc(r.get('category',''))+'</p><p class="intro">'+esc(r['summary'])+'</p><nav class="downloads"><a href="#chapter-decision">完整分析</a><a href="market_report.md" download>Markdown报告</a><a href="research_data.json" download>数据与审计</a></nav><div class="kpis">'+metrics+'</div><p class="note">代表样本：'+str(len(r['products']))+'个ASIN。顶部总销量与总销售额按所选家族去重，累计研究期内已取得的月度数据，覆盖不足会标明。类目市场曲线另作对照，不与家族合计相加。</p>'+metric_notes+'</header><section id="report-overview" aria-label="关键趋势概览">'+overview+'</section><nav class="report-nav" aria-label="报告目录">'+nav+'</nav>'+''.join(parts)+sample+'<footer class="billing">'+esc(billing_text(r))+'<br>固定模板 '+PROFILE+'</footer></main><script type="application/json" id="chart-data">'+data+'</script><script>'+js+'</script></body></html>'
