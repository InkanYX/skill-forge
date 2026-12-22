"""Evidence-bound report compilation. Rendering never performs network requests."""
import hashlib
import html
import json
import math
import re
from datetime import date, datetime

from app.joint_report_validation import (ReportValidationError, normalize_report_shape,
                                        report_error, validate_percentage_scale)


def scalar_number(value):
    if isinstance(value, bool) or value in (None, ''): return None
    if isinstance(value, str):
        value = value.strip()
        if value.lower() in ('n/a', 'na', 'null', 'none', '--', '-', '暂无', '未提供'): return None
        if re.fullmatch(r'[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?', value): value = value.replace(',', '')
    try: value = float(value)
    except (ValueError, TypeError): return None
    return value if math.isfinite(value) else None


def date_label(value):
    """Normalize unambiguous year-first dates without changing the source period."""
    text = str(value).strip()
    year = month = day = None
    for pattern in (r'(\d{4})[-/年](\d{1,2})月?', r'(\d{4})(\d{2})'):
        match = re.fullmatch(pattern, text)
        if match: year, month = map(int, match.groups()); break
    if year is None:
        for pattern in (r'(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?', r'(\d{4})(\d{2})(\d{2})'):
            match = re.fullmatch(pattern, text)
            if match: year, month, day = map(int, match.groups()); break
    if year is None and re.match(r'^\d{4}-\d{2}-\d{2}[T ]', text):
        try:
            parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
            year, month, day = parsed.year, parsed.month, parsed.day
        except ValueError: return None
    if year is None or not 1900 <= year <= 2200: return None
    try: date(year, month, day or 1)
    except ValueError: return None
    period = f'{year:04d}-{month:02d}'
    return (period + f'-{day:02d}' if day is not None else period, period)


def chart_label(point, source, path):
    if not isinstance(source, (str, int, float)) or isinstance(source, bool) or source == '':
        report_error(path+'.label_ref', '图表标签引用必须指向真实日期或名称。', point.get('label_ref'))
    source_text = html.unescape(str(source)).strip()
    parsed = date_label(source_text)
    if not parsed and re.match(r'^\d{4}[-/年]\d{1,2}', source_text):
        report_error(path+'.label_ref', '来源日期不是有效的年月或日历日期。', point.get('label_ref'))
    canonical, month = parsed if parsed else (source_text, '')
    requested = point.get('label')
    if requested is None or isinstance(requested, str) and not requested.strip(): return canonical, month
    label = html.unescape(str(requested)).strip()
    requested_date = date_label(label)
    if label == source_text: return canonical, month
    if parsed and requested_date and (requested_date[0] == canonical or requested_date[0] == month):
        return requested_date[0], month
    report_error(path+'.label', f'显示标签 {label[:100]!r} 与来源 {source_text[:100]!r} 不一致；请使用来源日期或名称。', point.get('label_ref'))


def chart_number(raw, unit):
    if isinstance(raw, str):
        text = raw.strip()
        if unit == '%' and text.endswith('%'): text = text[:-1]
        if unit in ('美元', 'USD', '$', '美元/件') and text.startswith('$'): text = text[1:]
        return scalar_number(text)
    return scalar_number(raw)


def compile_chart_point(calls, config, chart, point, path, seen_labels):
    from app.joint_research import evidence_ref
    source_label = evidence_ref(calls, point.get('label_ref'))
    label, source_month = chart_label(point, source_label, path)
    if source_month and not config['start_month'] <= source_month <= config['end_month']: return None
    ref = point.get('ref')
    raw = evidence_ref(calls, ref)
    value = chart_number(raw, chart.get('unit'))
    missing = raw is None or isinstance(raw, str) and raw.strip().lower() in ('', 'n/a', 'na', 'null', 'none', '--', '-', '暂无', '未提供')
    if value is None and not missing:
        report_error(path+'.ref', '图表证据不是有效数值或明确的缺失值。', ref)
    scale = point.get('scale', 1)
    if type(scale) not in (int, float) or scale not in (1, 100):
        report_error(path+'.scale', '只允许1或100，不能填布尔值或其他比例。')
    if scale == 100:
        validate_percentage_scale(raw, value, chart.get('unit'), ref, path+'.scale')
    if label in seen_labels:
        if seen_labels[label] == ref: return None
        report_error(path+'.label', '同一序列有重复标签且来源不同，请保留实际日期或拆为不同序列。', point.get('label_ref'))
    seen_labels[label] = ref
    return {'label': label, 'value': None if value is None else value*scale, 'ref': ref}


def make_report(config, result, draft):
    from app.joint_research import candidates_from, evidence_ref
    calls = result['calls']
    # Source inventory is entirely program-owned (including non-scalar raw
    # responses). Do not validate a redundant model-generated source table.
    if isinstance(draft, dict) and isinstance(draft.get('tables'), list):
        draft = {**draft, 'tables': [({'slot': 'sources', 'rows': [], 'columns': []}
                                    if isinstance(t, dict) and t.get('slot') == 'sources' else t)
                                   for t in draft['tables']]}
    draft = normalize_report_shape(draft)
    from app.joint_report_validation import validate_report_references
    validate_report_references(calls, draft)
    selected = result.get('selected_asins', [])
    products = candidates_from(calls, draft.get('products', []), config['sample_limit'])
    products = [p for p in products if p['asin'] in selected]
    if not products:
        products = [p for p in result.get('candidates', []) if p['asin'] in selected]
    charts, issues = [], []
    for ci, chart in enumerate(draft.get('charts', [])[:16]):
        series = []
        for si, item in enumerate(chart.get('series', [])[:4]):
            points = []
            seen_labels = {}
            for pi, point in enumerate(item.get('points', [])[:100]):
                path = f'report.charts[{ci}].series[{si}].points[{pi}]'
                try:
                    compiled = compile_chart_point(calls, config, chart, point, path, seen_labels)
                except ReportValidationError as exc:
                    issues.extend(exc.issues)
                    continue
                if compiled is not None: points.append(compiled)
            if points: series.append({'name': str(item.get('name', ''))[:160], 'points': points})
        if series: charts.append({'title': str(chart.get('title', ''))[:160], 'unit': str(chart.get('unit', ''))[:30],
                                  'chapter': chart.get('chapter'), 'slot': chart.get('slot'), 'note': str(chart.get('note', ''))[:4000],
                                  'kind': 'bar' if chart.get('kind') == 'bar' else 'line', 'series': series})
    sections = []
    for section in draft.get('sections', [])[:20]:
        refs = list(dict.fromkeys(section.get('refs', [])))[:30]
        if not refs: continue
        for ref in refs: evidence_ref(calls, ref)
        sections.append({'title': str(section.get('title', ''))[:160], 'chapter': section.get('chapter'), 'slot': section.get('slot'),
                         'body': str(section.get('body', ''))[:24000], 'refs': refs,
                         **({'brief': section['brief']} if section.get('brief') else {})})
    if not sections:
        issues.append({'path': 'report.sections', 'message': '分析结论缺少可核实的来源。', 'reference': None})
    voc, total_review_ids = [], set()
    for topic in draft.get('voc', [])[:20]:
        counts = {}
        refs = []
        for sentiment in ('positive', 'negative'):
            unique = set()
            for ref in topic.get(sentiment+'_refs', [])[:500]:
                review = evidence_ref(calls, ref)
                if not isinstance(review, dict): continue
                content = str(review.get('content') or review.get('body') or review.get('text') or '').strip()
                if not content: continue
                rating = scalar_number(review.get('rating') or review.get('star') or review.get('stars') or review.get('ratingValue'))
                if rating is None or (sentiment == 'positive' and rating < 4) or (sentiment == 'negative' and rating > 3): continue
                when = str(review.get('date') or review.get('reviewDate') or review.get('review_date') or '')[:7]
                if not re.fullmatch(r'\d{4}-\d{2}', when) or not config['start_month'] <= when <= config['end_month']: continue
                identifier = str(review.get('reviewId') or review.get('id') or hashlib.sha256(content.encode()).hexdigest())
                unique.add(identifier); total_review_ids.add(identifier); refs.append(ref)
            counts[sentiment] = len(unique)
        if counts['positive'] or counts['negative']: voc.append({'topic': str(topic.get('topic', ''))[:200], **counts, 'refs': list(dict.fromkeys(refs))})
    voc.sort(key=lambda item: item['positive']+item['negative'], reverse=True)
    review_coverage = []
    for call in calls:
        if call['status'] != 'succeeded' or call['tool'] != 'asin_review_list': continue
        data = call.get('response', {})
        for _ in range(4):
            if not isinstance(data, dict) or isinstance(data.get('reviews'), list): break
            if not isinstance(data.get('data'), dict): break
            data = data['data']
        if not isinstance(data, dict): data = {}
        reviews = data.get('reviews')
        review_coverage.append({'source': call['id'], 'asin': call.get('arguments', {}).get('asin', ''),
            'collection_status': '异步采集中（当前快照）' if data.get('allStarsDone') is False else data.get('collectionStatus', '来源采集完成' if data.get('allStarsDone') is True else '来源未提供'),
            'start': data.get('coverageStartDate', '来源未提供'), 'end': data.get('coverageEndDate', '来源未提供'),
            'returned': len(reviews) if isinstance(reviews, list) else None,
            'all_stars_done': data.get('allStarsDone'), 'stored_total': data.get('totalReviewCount'),
            'page': call.get('arguments', {}).get('page', 1),
            'scope': data.get('scope', '服务商父体采样，未核实子体独占性')})
    families = {p['parent_asin'] for p in products if p.get('parent_asin')}
    unresolved = sum(not p.get('parent_asin') for p in products)
    if voc:
        charts.append({'chapter': 'reviews', 'title': '研究期评论主题提及数（可多标签，非全市场比例）', 'unit': '条', 'kind': 'bar', 'series': [
            {'name': label, 'points': [{'label': v['topic'], 'value': v[key], 'ref': ', '.join(v['refs'][:2])} for v in voc]}
            for key, label in [('positive', '好评'), ('negative', '差评')]]})
    limitations = [str(x)[:2000] for x in draft.get('limitations', [])[:30]]
    coverage = result.get('report_analysis_coverage', {})
    if coverage.get('mode') == 'compiled':
        limitations.append('分析范围：数字表格由程序遍历已获取的有效数据生成；模型分析了'
            f"{coverage.get('reviews_sent', 0)}/{coverage.get('reviews_available', 0)}条去重研究期评论样本，"
            '长评论可能仅发送节选，未发送的原文完整保存在研究数据中；不代表全市场或全量评论。')
    limitations += ['样本研究，不代表整个类目市场总量；父体、子体销量与不同来源口径不直接相加。',
        '趋势空缺保留为 null。近期销量、价格及流量快照不代表研究期累计值。',
        '评论由来源按父体采样，仅统计有日期和星级依据的研究期评论主题；同条评论可涉及多个主题。']
    if unresolved: limitations.append(f'{unresolved} 个 ASIN 尚未核实父体关系，不能宣称全部样本均已按家族去重。')
    if not result.get('collection_complete'): limitations.append('使用阶段性已采集证据生成，部分研究维度尚未完成。')
    used_tools = {c['tool'] for c in calls if c['status'] == 'succeeded'}
    for dimension, tools in [('销量历史', {'asin_sales_trend', 'get_asin_order_trends'}),
            ('关键词搜索趋势', {'keyword_trend'}), ('买家评论', {'asin_review_list'}),
            ('流量广告', {'get_asin_traffic', 'get_asin_traffic_trends', 'get_asin_ad_change_trends', 'ads_insights_lookup'})]:
        if not used_tools & tools: limitations.append(dimension+'：本轮尚未取得对应来源证据。')
    verdict = draft.get('verdict')
    if verdict not in ('推荐', '谨慎', '不推荐', '证据不足'): verdict = '证据不足'
    providers = {c['provider'] for c in calls if c['status'] == 'succeeded'}
    if len(providers) < 2:
        limitations.append('仅一个来源返回有效数据，尚未完成双来源交叉验证。')
        if verdict == '推荐': verdict = '证据不足'
    report = {'title': config['title'], 'topic': config['topic'], 'marketplace': config['marketplace'], 'category': config.get('category', ''),
        'headline': str(draft.get('headline') or verdict)[:160],
        'start_month': config['start_month'], 'end_month': config['end_month'],
        'summary': str(draft.get('summary', ''))[:6000], 'verdict': verdict, 'sections': sections,
        'charts': charts, 'products': products, 'voc': voc, 'review_coverage': review_coverage,
        'collected_at': max((c['created_at'] for c in calls if c['status'] == 'succeeded'), default=''),
        'limitations': list(dict.fromkeys(limitations)),
        'kpis': [{'label': '纳入商品 ASIN', 'value': len(products)}, {'label': '已核实父体家族', 'value': len(families)},
                 {'label': '研究期主题评论样本', 'value': len(total_review_ids)},
                 {'label': '成功来源请求', 'value': sum(c['status'] == 'succeeded' for c in calls)}],
        'usage': dict(result['usage']), 'selected_asins': list(selected), 'evidence_count': len(calls),
        'analysis_coverage': result.get('report_analysis_coverage', {}),
        'sources': [{k: c.get(k) for k in ('id', 'provider', 'tool', 'status', 'created_at', 'billing', 'arguments')} for c in calls],
        'skill': result.get('skill')}
    from app.joint_report_layout import enrich_report
    enrich_report(report, config, result, draft, issues)
    if issues: raise ReportValidationError(issues)
    from app.joint_report_template import bind_template
    bind_template(report, config, result, draft)
    report['markdown'] = render_markdown(report)
    report['html'] = render_html(report)
    return report


def billing_text(report):
    text = f"卖家精灵已知扣费 {report['usage'].get('sellersprite', 0)} 次；西柚已知扣费 {report['usage'].get('xiyou', 0)} Credits。"
    remaining = next((s['billing'].get('remainingUnits') for s in reversed(report['sources']) if s.get('provider') == 'sellersprite' and isinstance(s.get('billing'), dict) and 'remainingUnits' in s['billing']), None)
    if remaining is not None: text += f' 卖家精灵该次返回剩余额度 {remaining} 次。'
    if any(s['status'] in ('pending', 'unknown') for s in report['sources']): text += ' 存在费用待确认请求，已知扣费不含未确认金额。'
    return text


def render_markdown(r):
    from app.joint_report_layout import render_markdown as render
    return render(r)



def render_html(r):
    from app.joint_report_layout import render_html as render
    return render(r)
