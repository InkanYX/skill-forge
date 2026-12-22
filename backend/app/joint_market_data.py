"""Category totals stay separate from selected family evidence. No external I/O."""
import re
from datetime import date


def successful(result, tool):
    calls = result.get('calls', [])
    latest = {c['key']: c['id'] for c in calls if c.get('key') and c.get('status') == 'succeeded'}
    return [c for c in calls if c.get('provider') == 'sellersprite' and c.get('tool') == tool
            and c.get('status') == 'succeeded' and isinstance(c.get('response'), dict)
            and not c['response'].get('_tool_error') and not c['response'].get('error') and c['response'].get('success') is not False
            and (not c.get('key') or latest[c['key']] == c['id'])]


def category_node(config, result):
    """Never choose the first broad search result, or silently join categories."""
    from app.joint_report_data import records, number
    def words(text):
        return tuple(w.rstrip('s') for w in re.findall(r'[a-z0-9]+', str(text).casefold()))
    scope_text = str(config.get('category') or config.get('topic') or '')
    wanted = words(scope_text)
    # The category's complete leaf total is independent of keyword/sample
    # filters (e.g. Carports, with metal-roof products selected for research).
    # Only explicitly mentioned positive leaf names qualify; no first-row guess.
    parts = re.split(r'排除|不含|不包括|不要|除外|(?:\b(?:exclude\w*|excluding|without|except|not)\b)', scope_text, maxsplit=1, flags=re.I)
    positive = parts[0]
    positive_words = words(positive)
    excluded_words = words(parts[1]) if len(parts) > 1 else ()
    candidates = {}
    for call in successful(result, 'category_search'):
        if call.get('arguments', {}).get('marketplace') != config['marketplace']: continue
        for row, path in records(call['response']):
            identifier = row.get('categoryId') or row.get('nodeIdPath')
            label = row.get('name') or row.get('nodeLabelPath')
            if not isinstance(identifier, str) or ':' not in identifier or not label:
                continue
            if number(row.get('productCount', row.get('products'))) in (None, 0):
                continue
            candidates[identifier] = {'id': identifier, 'name': str(label), 'ref': call['id']+'#'+path,
                'leaf': row.get('isLeaf') is True, 'excluded': row.get('isLeaf') is False}
    eligible = [r for r in candidates.values() if not r['excluded']
               and not any(other.startswith(r['id']+':') for other in candidates)]
    matches = [r for r in eligible
               if (r['id'] == config.get('category') or wanted and words(r['name'].split(':')[-1]) == wanted)
               ]
    if len(matches) == 1: return {**matches[0], 'match_mode': 'exact', 'scope_kind': 'category'}
    if matches: return None
    def mentioned(row):
        leaf = words(row['name'].split(':')[-1])
        return bool(leaf and any(positive_words[i:i+len(leaf)] == leaf for i in range(len(positive_words)))
                    and not any(excluded_words[i:i+len(leaf)] == leaf for i in range(len(excluded_words))))
    matches = [r for r in eligible if mentioned(r)]
    return {**matches[0], 'match_mode': 'explicit_scope', 'scope_kind': 'category'} if len(matches) == 1 else None


def proposals(config, result):
    node = category_node(config, result)
    if node is None:
        keyword = str(config.get('category') or config.get('topic') or '').strip()
        if not keyword: return []
        tried = any(c.get('provider') == 'sellersprite' and c.get('tool') == 'category_search'
            and c.get('collection_round', 0) == result.get('collection_round', 0)
            and str(c.get('arguments', {}).get('keyword', '')).strip().casefold() == keyword.casefold()
            and (c.get('arguments', {}).get('page') or {}).get('size', 100) >= 100
            for c in result.get('calls', []))
        if not tried:
            return [('sellersprite', 'category_search', {'marketplace': config['marketplace'],
                'keyword': keyword, 'page': {'cursor': 0, 'size': 100}})]
        return []
    actions = []
    for window in ('LAST_30_DAYS', 'LAST_24_MONTHS'):
        tried = any(c.get('provider') == 'sellersprite' and c.get('tool') == 'category_report_detail'
            and c.get('collection_round', 0) == result.get('collection_round', 0)
            and c.get('arguments', {}).get('categoryId') == node['id']
            and c.get('arguments', {}).get('dataRange', 'LAST_30_DAYS') == window
            and not c.get('arguments', {}).get('currentMonth') and not c.get('arguments', {}).get('asins')
            for c in result.get('calls', []))
        if not tried:
            actions.append(('sellersprite', 'category_report_detail',
                            {'marketplace': config['marketplace'], 'categoryId': node['id'], 'dataRange': window}))
    return actions


def evidence(config, result):
    from app.joint_report_data import number
    node = category_node(config, result)
    output = {'node': node, 'recent': None, 'monthly': {}, 'notice': '尚未核实唯一匹配的完整类目节点，不能以所选ASIN样本冒充市场总量。'}
    if not node:
        return output
    output['notice'] = '市场总量取小类：'+node['name']+'；统计完整小类，不按产品关键词、材质或已选ASIN缩减。所选家族合计单独展示；统计基础盘及抽样边界按来源披露。'
    for call in successful(result, 'category_report_detail'):
        args, raw = call.get('arguments', {}), call['response']
        if args.get('categoryId') != node['id'] or args.get('asins') or args.get('currentMonth'):
            continue
        if args.get('marketplace') != config['marketplace']: continue
        root = raw.get('data') if isinstance(raw.get('data'), dict) else raw
        path = '/data' if root is not raw else ''
        if root.get('categoryId') and str(root['categoryId']) not in (node['id'], node['id'].split(':')[-1]):
            continue
        ref = lambda key: call['id']+'#'+path+'/'+key
        # Some providers wrap a scalar in {value, ...}; point at the real value.
        def value(row, key, pointer):
            v = row.get(key)
            return {'value': number(v.get('value') if isinstance(v, dict) else v),
                    'refs': [pointer+('/value' if isinstance(v, dict) else '')], 'unit': ''}
        if args.get('dataRange', 'LAST_30_DAYS') == 'LAST_30_DAYS':
            actual = root.get('dataMode') or root.get('dataRange') or raw.get('dataMode') or raw.get('dataRange')
            archived = root.get('currentMonth') or root.get('dataMonth')
            # An archived natural month must never be labelled rolling 30 days.
            if archived and actual not in ('LAST_30_DAYS', 'NEAR_30_DAYS'):
                continue
            if actual and actual not in ('LAST_30_DAYS', 'NEAR_30_DAYS'):
                continue
            start, end = root.get('periodStart'), root.get('periodEnd')
            if start or end:
                try:
                    if (date.fromisoformat(str(end)[:10]) - date.fromisoformat(str(start)[:10])).days != 29:
                        continue
                except (ValueError, TypeError):
                    continue
            sampling = root.get('sampleProducts')
            count = number(sampling) if not isinstance(sampling, (dict, list)) else None
            sample_note = f'；来源样本商品数 {count:g}' if count is not None else '；来源未明确是否全量覆盖'
            scope = node['name']+'；来源类目基础盘'+sample_note+'；不等于本报告所选ASIN合计'
            output['recent'] = {'sales': value(root, 'totalSales', ref('totalSales')),
                'revenue': value(root, 'totalRevenue', ref('totalRevenue')), 'scope': scope,
                'currency': root.get('currency'), 'sampled': count is not None,
                'period': '近30天 · '+str(start)[:10]+'—'+str(end)[:10]
                          if start and end else '近30天（来源未返回起止日）',
                'ref': ref('categoryId') if 'categoryId' in root else node['ref']}
        elif args.get('dataRange') == 'LAST_24_MONTHS':
            points = root.get('monthlyList')
            if not isinstance(points, list):
                continue
            monthly = {}
            for i, point in enumerate(points):
                if not isinstance(point, dict): continue
                key = next((k for k in ('statMonth', 'month', 'dataMonth', 'yearMonth', 'localDate') if point.get(k)), None)
                if key is None: continue
                text = re.sub(r'[^0-9]', '', str(point[key]))
                if len(text) < 6 or not 1 <= int(text[4:6]) <= 12: continue
                month = text[:4]+'-'+text[4:6]
                if not config['start_month'] <= month <= config['end_month']: continue
                base = ref(f'monthlyList/{i}')
                monthly[month] = {'sales': value(point, 'totalSales', base+'/totalSales'),
                    'revenue': value(point, 'totalRevenue', base+'/totalRevenue'),
                    'date_ref': base+'/'+key, 'scope': node['name']+'；来源逐月类目统计基础盘'}
                if point.get('currency', root.get('currency')) != 'USD':
                    monthly[month]['revenue'] = {'value': None, 'refs': [], 'unit': ''}
            output['monthly'] = monthly
    if output['recent'] is None and not output['monthly']:
        queried = any(c.get('tool') == 'category_report_detail' and c.get('provider') == 'sellersprite'
            and c.get('arguments', {}).get('categoryId') == node['id']
            and c.get('arguments', {}).get('marketplace') == config['marketplace'] for c in result.get('calls', []))
        output['missing_reason'] = '类目报告已查询，但尚未取得有效销量数据' if queried else '已识别类目，但此前未执行类目销量查询；继续联合调研可补查'
        output['notice'] += ' '+output['missing_reason']+'。'
    return output


def bind(report, config, result, tables, overview, metrics, data_index=None):
    """Own market columns so legacy sample highlights cannot be renamed totals."""
    from app.joint_report_data import months
    data = evidence(config, result)
    report['market_evidence'] = data
    report['representative_family_metrics'] = [{**m, 'label': '代表家族'+('近30天销量' if i == 0 else '近30天收入')}
                                               for i, m in enumerate(metrics[:2])]
    for metric in metrics[:2]:
        metric.update(value=None, refs=[], period='近30天', scope=data['notice'])
    recent = data['recent']
    if recent:
        for metric, field in zip(metrics[:2], ('sales', 'revenue')):
            value = recent[field]
            metric.update(**value, period=recent['period'], scope=recent['scope'])
            metric['unit'] = '件' if field == 'sales' else '美元'
            if recent['sampled']:
                metric['label'] = '近30天市场'+('总销量' if field == 'sales' else '总销售额')+'（来源样本）'
            if field == 'revenue' and recent['currency'] != 'USD':
                metric.update(value=None, refs=[], scope=recent['scope']+'；来源未确认美元币种')
    table = next(t for t in tables if t['slot'] == 'monthly_sales')
    old = {r['month']['value']: r for r in table['rows']}
    rows, market_points, family_points = [], [], []
    empty = lambda: {'value': None, 'refs': [], 'unit': ''}
    from app.joint_report_data import evidence_index
    index = data_index if data_index is not None else evidence_index(config, result)
    expected = len({v['parent'] for v in index['identities'].values()})
    unknown = len(set(result.get('selected_asins', [])) - index['identities'].keys())
    coverage = []
    for month in months(config['start_month'], config['end_month']):
        source = data['monthly'].get(month, {})
        row = old.get(month) or {'month': {'value': month, 'refs': [], 'unit': ''},
            **{key: empty() for key in ('sales', 'revenue', 'families', 'fixed_sales')}}
        row['market_sales'], row['market_revenue'] = source.get('sales', empty()), source.get('revenue', empty())
        covered = int(row['families']['value'] or 0)
        row['coverage'] = {'value': f'{covered}/{expected}' + (f'；另{unknown}个父体待核实' if unknown else ''),
                           'refs': list(row['families']['refs']), 'unit': ''}
        coverage.append({'month': month, 'covered': covered, 'expected': expected,
                         'unknown': unknown, 'complete': covered == expected and expected > 0 and not unknown})
        if source: row['month']['refs'] = list(dict.fromkeys(row['month']['refs']+[source['date_ref']]))
        rows.append(row)
        for collection, cell in ((market_points, row['market_sales']), (family_points, row['sales'])):
            collection.append({'label': month, 'value': cell['value'], 'ref': ', '.join(cell['refs'])})
        family_points[-1]['coverage'] = row['coverage']['value']
    table.update(rows=rows, missing=not any(r['market_sales']['value'] is not None or r['sales']['value'] is not None for r in rows),
        note=data['notice']+' 家族线汇总全部已选、当月有有效数据的去重父体；不同采集日不排除。未覆盖家族不补零，覆盖数量见明细；两线不相加。')
    report['family_monthly_coverage'] = coverage
    visual = next(v for v in overview if v['slot'] == 'sales_history')
    if not any(p['value'] is not None for p in market_points+family_points):
        visual['index'] = None
        return
    report['charts'].append({'slot': 'sales_history', 'chapter': 'sales', 'title': visual['title'],
        'unit': '件', 'kind': 'line', 'note': table['note'], 'series': [
            {'name': '小类总销量（'+(data['node']['name'].split(':')[-1] if data.get('node') else '类目待核实')+'）', 'points': market_points},
            {'name': '已选家族销量合计（按月有效覆盖）', 'points': family_points}]})
    visual['index'] = len(report['charts'])-1
