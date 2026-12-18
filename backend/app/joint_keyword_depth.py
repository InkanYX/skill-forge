"""Keyword depth from existing evidence, plus at most three ABA requests."""
import re
from calendar import monthrange

from app.joint_keyword_data import trend_words, targets, normalized


def history_proposals(config, result, index):
    """Fill only never-requested historical intervals, not source nulls."""
    from app.joint_report_data import months, comparison_start
    expected = months(comparison_start(config), config['end_month'])
    actions = []
    round_ = result.get('collection_round', 0)
    for word in trend_words(config, result, index.get('keyword_evidence', [])):
        calls = [c for c in result.get('calls', []) if c.get('provider') == 'sellersprite'
                 and c.get('tool') == 'keyword_trend'
                 and c.get('arguments', {}).get('marketplace', config['marketplace']) == config['marketplace']
                 and normalized(c.get('arguments', {}).get('keyword')) == word
                 and c.get('collection_round', 0) == round_]
        if len(calls) >= 3:
            continue
        covered = set(index.get('keywords', {}).get(word, {})) if round_ == 0 else set()
        requested = set()
        for call in calls:
            window = call.get('arguments', {}).get('dateRange') or {}
            # Unbounded queries already ask for all available historical data.
            start = str(window.get('startDate') or expected[0])[:7]
            end = str(window.get('endDate') or expected[-1])[:7]
            requested.update(m for m in expected if start <= m <= end)
        missing = [m for m in expected if m not in requested and m not in covered]
        intervals = []
        for position, m in enumerate(expected):
            if m in missing:
                if not intervals or not position or intervals[-1][-1] != expected[position-1]:
                    intervals.append([])
                intervals[-1].append(m)
        for interval in intervals[:3-len(calls)]:
            end = interval[-1]
            year, month = map(int, end.split('-'))
            actions.append(('sellersprite', 'keyword_trend', {'marketplace': config['marketplace'], 'keyword': word,
                'metrics': ['searchVolume', 'purchaseVolume', 'purchaseRate'], 'granularity': 'MONTH',
                'dateRange': {'startDate': interval[0]+'-01', 'endDate': f'{end}-{monthrange(year, month)[1]:02}'}}))
    return actions


def proposals(config, result, index):
    end = config['end_month']
    year, month = map(int, end.split('-'))
    tried = {normalized(c.get('arguments', {}).get('keyword')) for c in result.get('calls', [])
             if c.get('provider') == 'sellersprite' and c.get('tool') == 'keyword_aba_trend'
             and c.get('collection_round', 0) == result.get('collection_round', 0)}
    return [('sellersprite', 'keyword_aba_trend', {'marketplace': config['marketplace'], 'keyword': word,
        'granularity': 'MONTH', 'metrics': ['abaRank', 'top3ClickShare', 'top3ConversionShare'],
        'dateRange': {'startDate': config['start_month']+'-01', 'endDate': f'{end}-{monthrange(year, month)[1]:02}'}})
        for word in trend_words(config, result, index.get('keyword_evidence', []))[:3] if word not in tried]


def series_data(config, result):
    """Period-qualified points; ABA search volume never replaces platform search volume."""
    from app.joint_report_data import number
    output = {}
    latest = {c['key']: c['id'] for c in result.get('calls', []) if c.get('key') and c.get('status') == 'succeeded'}
    for call in result.get('calls', []):
        raw, args = call.get('response'), call.get('arguments', {})
        if (call.get('provider') != 'sellersprite' or call.get('tool') not in ('keyword_trend', 'keyword_aba_trend')
                or call.get('status') != 'succeeded' or not isinstance(raw, dict) or raw.get('error')
                or raw.get('_tool_error') or raw.get('success') is False or args.get('marketplace') != config['marketplace']):
            continue
        if call.get('key') and latest[call['key']] != call['id']:
            continue
        if raw.get('marketplace') and raw['marketplace'] != config['marketplace']:
            continue
        if raw.get('granularity', args.get('granularity', 'MONTH')) != 'MONTH':
            continue
        word = normalized(args.get('keyword') or raw.get('keyword'))
        series = raw.get('series')
        if not isinstance(series, dict):
            continue
        for metric, points in series.items():
            if metric not in ('purchaseRate', 'purchaseVolume', 'abaRank', 'abaSearchVolume', 'top3ClickShare', 'top3ConversionShare') or not isinstance(points, list):
                continue
            for i, point in enumerate(points):
                if not isinstance(point, dict):
                    continue
                date = str(point.get('date', ''))
                value = number(point.get('value'))
                if (not re.fullmatch(r'\d{4}-\d{2}(?:-\d{2})?', date) or value is None
                        or not config['start_month'] <= date[:7] <= config['end_month']):
                    continue
                ratio = metric in ('purchaseRate', 'top3ClickShare', 'top3ConversionShare')
                if ratio and value > 1:
                    continue
                output.setdefault(word, {}).setdefault(metric, {})[date[:7]] = {
                    'value': value*100 if ratio else value, 'month': date[:7],
                    'refs': [call['id']+f'#/series/{metric}/{i}/value'], 'unit': '%' if ratio else ''}
    return output


def classification(word, config, evidence):
    """Conservative lexical labels; no low relevance -> fabricated negative keyword."""
    anchors = {t.rstrip('s') for w in [config['topic'], *config.get('keywords', [])]
               for t in re.findall(r'[a-z0-9]+', w.casefold()) if t not in ('for', 'with', 'the', 'and')}
    terms = {t.rstrip('s') for t in re.findall(r'[a-z0-9]+', word)}
    rows = [r for r in evidence if r['keyword'] == word]
    if any(r.get('excluded_brand') for r in rows):
        return '品牌词，单独审核'
    if normalized(word) in {normalized(w) for w in [config['topic'], *config.get('keywords', [])]}:
        return '用户核心词'
    if anchors and anchors <= terms:
        return '核心相关／长尾' if len(terms) > len(anchors) else '核心相关'
    return '部分词项相关，待审核' if terms & anchors else '相关性待审核，不自动否定'


def coverage(config, result, index):
    from app.joint_report_data import months
    series = series_data(config, result)
    words = trend_words(config, result, index.get('keyword_evidence', []))[:3]
    expected = set(months(config['start_month'], config['end_month']))
    missing = []
    for word in words:
        for metric in ('purchaseRate', 'abaRank', 'top3ClickShare', 'top3ConversionShare'):
            absent = expected - series.get(word, {}).get(metric, {}).keys()
            if absent:
                missing.append(word+':'+metric+':缺'+str(len(absent))+'月')
    return {'slot': 'keyword_depth', 'title': '关键词购买率与ABA竞争趋势', 'missing': missing,
        'complete': not missing, 'tools': ['keyword_trend', 'keyword_aba_trend'],
        'notice': '最多3个优先词查询ABA；购买率是关键词整体购买率，并非广告转化率。长尾无收录不反复查询。'}


def bind(report, config, result, tables, index):
    from app.joint_report_data import months
    from app.joint_report_template import cell
    data = series_data(config, result)
    evidence = index.get('keyword_evidence', [])
    words = targets(config, evidence)
    periods = months(config['start_month'], config['end_month'])
    def last(word, metric):
        points = data.get(word, {}).get(metric, {})
        return cell(**{k:v for k,v in points[max(points)].items() if k != 'month'}) if points else cell(None)
    rows = []
    for word in words:
        candidates = [r for r in evidence if r['keyword'] == word]
        if not candidates and not data.get(word) and not index['keywords'].get(word):
            continue
        refs = [r['ref'] for r in candidates]
        # Keep a metric's provider/date explicit instead of mixing snapshots.
        snapshot = max(candidates, key=lambda r: len({'purchase_rate', 'title_density', 'spr'} & r['values'].keys()), default={})
        values = snapshot.get('values', {})
        history = index['keywords'].get(word, {})
        covered = sum(p in history for p in periods)
        rate = last(word, 'purchaseRate')
        if rate['value'] is None:
            rate = values.get('purchase_rate', cell(None))
        dates = [(title, max(data[word][metric])) for metric, title in (
            ('purchaseRate', '购买率'), ('abaRank', 'ABA排名'), ('top3ClickShare', '点击占比'),
            ('top3ConversionShare', '转化占比')) if data.get(word, {}).get(metric)]
        period_label = '；'.join(title+' '+month for title, month in dates)
        if values:
            period_label += ('；' if period_label else '')+'快照 '+str(snapshot.get('period') or '来源未提供统计日期')
        rows.append({'keyword': cell(word, refs), 'relevance': cell(classification(word, config, evidence), refs),
            'purchase_rate': rate, 'title_density': values.get('title_density', cell(None)),
            'spr': values.get('spr', cell(None)), 'aba_rank': last(word, 'abaRank'),
            'click_share': last(word, 'top3ClickShare'), 'conversion_share': last(word, 'top3ConversionShare'),
            'coverage': cell(f'{covered}/{len(periods)}个月', [p['ref'] for p in history.values()]),
            'period': cell(period_label or None,
                         [ref for p in data.get(word, {}).values() for point in p.values() for ref in point['refs']]+refs)})
    table = next(t for t in tables if t['slot'] == 'keyword_depth')
    table.update(rows=rows, missing=not rows,
        note='购买率≠PPC转化率；SPR与标题密度按来源值，不自行推算。相关性为保守词项分组，待审核词不自动用于投放或否定。趋势覆盖指平台搜索量有效月份，ABA与搜索量不混用；空值不补零。')
    for metric, title, unit in (('purchaseRate', '核心词购买率趋势', '%'), ('abaRank', '核心词ABA排名趋势', '名'),
                                ('top3ClickShare', '核心词Top3点击集中度趋势', '%')):
        series = []
        for word in words:
            points = data.get(word, {}).get(metric, {})
            if points:
                series.append({'name': word, 'points': [{'label': month, 'value': points.get(month, {}).get('value'),
                    'ref': ', '.join(points.get(month, {}).get('refs', []))} for month in periods]})
        if series:
            report['charts'].append({'slot': 'depth_'+metric, 'chapter': 'traffic', 'title': title, 'unit': unit,
                'kind': 'line', 'note': table['note']+(' ABA数值越小排名越高。' if metric == 'abaRank' else ''), 'series': series})
