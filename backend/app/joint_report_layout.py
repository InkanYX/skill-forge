"""Long-form research report matching the user's reference, with bound data tables."""
import html
import re
from app.joint_report_validation import (ReportValidationError, has_observation_number,
                                        report_error, validate_percentage_scale)

CHAPTERS = (
    ('decision', '决策结论'), ('scope', '范围、样本与来源分工'),
    ('sales', '市场与代表家族销量及季节性'), ('demand', '搜索需求'),
    ('competitors', '竞品对照与新入场信号'), ('reviews', '产品配置与低星评论揭示的机会'),
    ('traffic', '当前关键词与流量：先拿精准需求'), ('strategy', '建议验证的产品方向与进入条件'),
    ('limitations', '数据限制与费用'), ('sources', '数据追溯'),
)
IDS = {key for key, _ in CHAPTERS}
VISIBLE_CHAPTERS = CHAPTERS[:8]
DIMENSIONS = ('市场规模', '增长性', '利润空间', '竞争强度', '新品友好度', '进入门槛')


def chapter(item):
    if item.get('chapter') in IDS:
        return item['chapter']
    title = str(item.get('title', ''))
    for key, pattern in (
        ('sales', '销量|销售|季节|月度'), ('reviews', '评论|痛点|配置|好评|差评'),
        ('traffic', '流量|广告|CPC|点击'), ('demand', '搜索|需求|品牌|集中度|竞争'),
        ('competitors', '竞品|新品|上架'), ('scope', '范围|口径|筛选|样本'),
        ('strategy', '机会|风险|进入|建议|策略|定价|价格|利润'),
        ('limitations', '限制|费用'), ('sources', '来源|追溯')):
        if re.search(pattern, title, re.I): return key
    return 'decision'


def evidence_cell(calls, cell, path='report.cell'):
    from app.joint_research import evidence_ref
    from app.joint_research_report import scalar_number
    if cell is None: return {'value': None, 'refs': [], 'unit': ''}
    if not isinstance(cell, dict): report_error(path, '报告表格单元格必须引用来源，不能直接填写数值。')
    if cell.get('ref'):
        ref = cell['ref']
        value = evidence_ref(calls, ref)
        if isinstance(value, (dict, list, bool)):
            report_error(path+'.ref', '报告表格与关键指标必须引用标量。', ref)
        scale = cell.get('scale', 1)
        unit = str(cell.get('unit', ''))[:30]
        if type(scale) not in (int, float) or scale not in (1, 100):
            report_error(path+'.scale', '报告表格比例换算无效。')
        if scale == 100:
            number = scalar_number(value)
            validate_percentage_scale(value, number, unit, ref, path+'.scale')
            value = None if number is None else number * 100
        if isinstance(value, str): value = html.unescape(value)
        return {'value': value, 'refs': [ref], 'unit': unit}
    refs = list(dict.fromkeys(cell.get('refs', [])))[:30]
    text = str(cell.get('text', ''))[:3000]
    number_text = text
    # ASINs, model names and other labels may contain digits. Exempt only
    # exact text from cited metadata fields, never an arbitrary record's numbers.
    for ref in refs:
        source = evidence_ref(calls, ref)
        field = str(ref).rsplit('/', 1)[-1]
        if isinstance(source, str) and source.strip() and re.fullmatch(
                r'(?:.*_)?(?:asin|parentAsin|brand|keyword|model|title|name|word)', field, re.I):
            number_text = number_text.replace(html.unescape(source), '')
    if not refs or has_observation_number(number_text):
        report_error(path, '报告表格分析文字需要证据引用，数值必须引用原始字段。')
    return {'value': text, 'refs': refs, 'unit': ''}


def enrich_report(report, config, result, draft, issues=None):
    from app.joint_research import evidence_ref
    calls = result['calls']
    own_issues = issues is None
    if issues is None: issues = []

    def cell_value(cell, path):
        try:
            return evidence_cell(calls, cell, path)
        except ReportValidationError as exc:
            issues.extend(exc.issues)
            return {'value': None, 'refs': [], 'unit': ''}

    for item in report['sections'] + report['charts']:
        item['chapter'] = chapter(item)
    tables = []
    for ti, table in enumerate(draft.get('tables', [])[:24]):
        path = f'report.tables[{ti}]'
        columns = [{'key': str(c['key'])[:60], 'label': str(c['label'])[:160]}
                   for c in table.get('columns', [])[:12]]
        if not columns and not table.get('rows'): continue
        if not columns or len({c['key'] for c in columns}) != len(columns):
            issues.append({'path': path+'.columns', 'message': '报告表格列定义为空或重复。', 'reference': None})
            continue
        rows = []
        for ri, row in enumerate(table.get('rows', [])[:100]):
            rows.append({c['key']: cell_value(row.get('cells', {}).get(c['key']), f"{path}.rows[{ri}].cells.{c['key']}") for c in columns})
        tables.append({'title': str(table.get('title', ''))[:160], 'chapter': chapter(table), 'slot': table.get('slot'),
                       'note': str(table.get('note', ''))[:4000], 'columns': columns, 'rows': rows})
    highlights = []
    for hi, item in enumerate(draft.get('highlights', [])[:4]):
        if not str(item.get('period', '')).strip() or not str(item.get('scope', '')).strip():
            issues.append({'path': f'report.highlights[{hi}]', 'message': '报告关键指标缺少实际期间或统计口径。', 'reference': None})
        cell = cell_value(item, f'report.highlights[{hi}]')
        highlights.append({**cell, 'label': str(item.get('label', ''))[:160], 'slot': item.get('slot'),
                           'period': str(item.get('period', ''))[:300], 'scope': str(item.get('scope', ''))[:500]})
    scores = {}
    for si, item in enumerate(draft.get('scorecard', [])[:6]):
        dimension = item.get('dimension')
        if dimension not in DIMENSIONS: continue
        refs = list(dict.fromkeys(item.get('refs', [])))[:30]
        for ref in refs: evidence_ref(calls, ref)
        score = item.get('score')
        if score is not None and (type(score) not in (int, float) or not 1 <= score <= 10):
            issues.append({'path': f'report.scorecard[{si}].score', 'message': '市场吸引力评分应为 1–10 或缺失。', 'reference': None})
        reason = str(item.get('reason', ''))[:3000]
        scores[dimension] = {'dimension': dimension, 'score': score if refs and reason else None,
                             'reason': reason or '尚无足够证据支持评分。', 'refs': refs}
    report['scorecard'] = [scores.get(d, {'dimension': d, 'score': None, 'reason': '尚无足够证据支持评分。', 'refs': []}) for d in DIMENSIONS]
    report['tables'], report['highlights'] = tables, highlights
    report['profile'] = 'reference-market-report-v2'
    report['chapters'] = [{'id': key, 'title': title,
        'sections': [s for s in report['sections'] if s['chapter'] == key],
        'charts': [i for i, c in enumerate(report['charts']) if c['chapter'] == key],
        'tables': [t for t in tables if t['chapter'] == key]} for key, title in CHAPTERS]
    if own_issues and issues: raise ReportValidationError(issues)


def display(value):
    if value is None or value == '': return '未取得'
    if isinstance(value, (float, int)):
        return f'{value:,.2f}'.rstrip('0').rstrip('.') if isinstance(value, float) else f'{value:,}'
    return str(value)


def cell_text(cell):
    value = display(cell['value'])
    return value + (cell.get('unit', '') if cell['value'] is not None else '')


def md_table(columns, rows):
    clean = lambda s: str(s).replace('|', '/').replace('\n', ' ')
    lines = ['| ' + ' | '.join(clean(c['label']) for c in columns) + ' |',
             '| ' + ' | '.join('---' for _ in columns) + ' |']
    lines += ['| ' + ' | '.join(clean(cell_text(row[c['key']])) for c in columns) + ' |' for row in rows]
    return '\n'.join(lines)


def render_markdown(r):
    from app.joint_research_report import billing_text
    lines = [f"# {r['title']}", f"站点：{r['marketplace']} · 研究期间：{r['start_month']}—{r['end_month']}",
             '模板：'+r['profile'], r.get('data_status_label', ''), '## 核心指标']
    for h in r['template_metrics']:
        lines.append(f"- {h['label']}：{cell_text(h)}；{h['period']}；{h['scope']}；来源：{', '.join(h['refs'])}")
    if r.get('family_history_notice'): lines.append(r['family_history_notice'])
    for h in r.get('observed_variant_metrics', []):
        lines.append(f"- {h['label']}：{cell_text(h)}；{h['period']}；{h['scope']}；来源：{', '.join(h['refs'])}")
    for i, part in enumerate((p for p in r['chapters'] if p['id'] in dict(VISIBLE_CHAPTERS)), 1):
        key = part['id']
        lines.append(f"## {i}. {part['title']}")
        if key == 'decision':
            from app.joint_report_insights import summary_parts
            summary, original = summary_parts(r)
            lines += ['### 判断：'+r['verdict'], summary]
            if original: lines += ['<details><summary>查看原有完整总评</summary>\n\n'+original+'\n\n</details>']
        if key == 'scope':
            lines += [f"产品关键词：{r['topic']}；研究月份：{r['start_month']}—{r['end_month']}。", '样本分析不能直接视为整个类目；价格、销量和流量须分别查看来源期间。']
        for s in part['sections']:
            from app.joint_report_insights import section_markdown
            lines += section_markdown(s)
        for ci in part['charts']:
            chart = r['charts'][ci]
            lines += ['### '+chart['title']+'（'+chart['unit']+'）', chart.get('note', '')]
            for series in chart['series']:
                lines += ['#### '+series['name'], '| 项目 | 数值 | 证据 |', '|---|---:|---|']
                lines += [f"| {p['label'].replace('|', '/')} | {display(p['value'])} | {p['ref']} |" for p in series['points']]
        for table in [t for t in r['template_tables'] if t['chapter'] == key]:
            lines += ['### '+table['title'], table['note'], md_table(table['columns'], table['rows'])]
            if not table['rows']: lines.append('未取得对应证据，保留固定表格；缺失不视为零。')
            refs = list(dict.fromkeys(ref for row in table['rows'] for cell in row.values() for ref in cell['refs']))
            lines += ['表格来源：'+', '.join(refs)]
        if key == 'reviews':
            lines += [f"- {v['topic']}：好评 {v['positive']}，差评 {v['negative']}；来源：{', '.join(v['refs'])}" for v in r['voc']]
            lines += [f"- {c['source']} · {c['asin']} · {c['collection_status']} · {c['start']}—{c['end']} · 返回 {display(c['returned'])} 条 · {c['scope']}" for c in r['review_coverage']]
        if key == 'limitations': lines += [*('- '+x for x in r['limitations']), billing_text(r)]
        if key == 'sources': lines += [f"- {s['id']} · {s['provider']} · {s['tool']} · {s['status']} · {s['created_at']}" for s in r['sources']]
        if not part['sections'] and not part['charts'] and not part['tables'] and key not in ('decision','scope','limitations','sources'):
            lines.append('本章尚未取得足以展开分析的证据；未以推测补全。')
    from app.joint_report_template import family_caption
    columns = [{'key':key,'label':label} for key,label in (('brand','品牌'),('asin','代表ASIN'),('parent','父体'),('price','代表报价'),('sales','西柚近30天'),('months','有数据月数'))]
    lines += ['## '+family_caption(r['template_families']), md_table(columns, r['template_families']), billing_text(r)]
    return '\n\n'.join(lines)



def render_html(r):
    from app.joint_report_reference_html import render_html as render
    return render(r)

