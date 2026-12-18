"""Bounded structural collection and evidence-only report compilation. No I/O."""
from calendar import monthrange
from datetime import date
from statistics import median

from app.joint_market_data import category_node, successful

DISTRIBUTIONS = {
    'price': '价格带', 'ratingValue': '评分', 'ratingsCount': '评分人数',
    'shelfTime': '上架时长', 'shelfTrend': '上架趋势', 'sellerType': '履约方式',
    'sellerNation': '卖家国别', 'apVideo': 'A+与视频',
}
CONCENTRATIONS = {'product': '商品', 'brand': '品牌', 'seller': '卖家'}


def source_rows(config, result):
    """Only the verified category/site; keep each response period separate."""
    node = category_node(config, result)
    if not node:
        return {}, {}
    distributions, leaders = {}, {}
    for tool in ('category_trend', 'category_top_list'):
        for call in successful(result, tool):
            args, raw = call.get('arguments', {}), call['response']
            if args.get('categoryId') != node['id'] or args.get('marketplace') != config['marketplace']:
                continue
            root = raw.get('data') if isinstance(raw.get('data'), dict) else raw
            base = call['id']+'#'+('/data' if root is not raw else '')
            if root.get('categoryId') and str(root['categoryId']) not in (node['id'], node['id'].split(':')[-1]):
                continue
            period = str(root.get('dataMonth') or '未提供月份')
            if root.get('periodStart') and root.get('periodEnd'):
                period += ' · '+str(root['periodStart'])+'—'+str(root['periodEnd'])
            scope = node['name']+'；来源类目样本；'+period
            if tool == 'category_trend':
                for i, metric in enumerate(root.get('metrics') or []):
                    if not isinstance(metric, dict) or metric.get('metric') not in DISTRIBUTIONS:
                        continue
                    rows = [dict(row, _ref=f'{base}/metrics/{i}/buckets/{j}', _scope=scope)
                            for j, row in enumerate(metric.get('buckets') or []) if isinstance(row, dict)]
                    # A newer empty response must not silently resurrect stale data.
                    distributions[metric['metric']] = rows
            else:
                dimension = root.get('dimension') or args.get('dimension')
                if dimension in CONCENTRATIONS:
                    leaders[dimension] = [dict(row, _ref=f'{base}/items/{i}', _scope=scope)
                                          for i, row in enumerate(root.get('items') or []) if isinstance(row, dict)]
    return distributions, leaders


def proposals(config, result):
    node = category_node(config, result)
    if not node:
        return []
    distributions, leaders = source_rows(config, result)
    calls = [c for c in result.get('calls', []) if c.get('collection_round', 0) == result.get('collection_round', 0)
             and c.get('provider') == 'sellersprite' and c.get('arguments', {}).get('categoryId') == node['id']
             and c.get('arguments', {}).get('marketplace') == config['marketplace']]
    # Refresh reuses successful discovery rows but updates dimensional data once.
    actions = []
    tried = {m for c in calls if c.get('tool') == 'category_trend' for m in c.get('arguments', {}).get('metrics', [])}
    needed = [m for m in DISTRIBUTIONS if m not in ('price', 'ratingValue') and m not in tried and not distributions.get(m)]
    if needed:
        actions.append(('sellersprite', 'category_trend', {'marketplace': config['marketplace'],
            'categoryId': node['id'], 'metrics': needed, 'topN': 100}))
    for dimension in CONCENTRATIONS:
        if dimension == 'brand': continue  # selected sample, compiled locally
        if not leaders.get(dimension) and not any(c.get('tool') == 'category_top_list'
                                                 and c['arguments'].get('dimension') == dimension for c in calls):
            actions.append(('sellersprite', 'category_top_list', {'marketplace': config['marketplace'],
                'categoryId': node['id'], 'dimension': dimension, 'topN': 10, 'newProductMonths': 6}))
    return actions


def listing_profiles(config, result):
    from app.joint_report_data import records, number
    selected = set(result.get('selected_asins', []))
    profiles = {}
    latest = {c['key']: c['id'] for c in result.get('calls', []) if c.get('key') and c.get('status') == 'succeeded'}
    for tool in ('asin_list', 'get_asin_info', 'asin_detail'):
        provider = 'xiyou' if tool.startswith('get_') else 'sellersprite'
        for call in result.get('calls', []):
            raw, args = call.get('response'), call.get('arguments', {})
            if (call.get('tool') != tool or call.get('provider') != provider or call.get('status') != 'succeeded'
                    or not isinstance(raw, dict) or raw.get('_tool_error') or raw.get('error') or raw.get('success') is False):
                continue
            if call.get('key') and latest[call['key']] != call['id']:
                continue
            if (args.get('marketplace') or args.get('country')) != config['marketplace']:
                continue
            for row, path in records(raw):
                if row.get('asin') not in selected:
                    continue
                profile = profiles.setdefault(row['asin'], {})
                for key, fields in {'asin': ('asin',), 'launch': ('availableDate', 'listingDate', 'firstAvailableDate'),
                        'reviews': ('ratings', 'reviews', 'reviewCount', 'ratingsCount'), 'rating': ('rating',),
                        'price': ('price',), 'brand': ('brand',), 'currency': ('currency',)}.items():
                    source = next((f for f in fields if row.get(f) is not None), None)
                    if source:
                        value = row[source] if key in ('asin', 'launch', 'brand', 'currency') else number(row[source])
                        if key == 'launch':
                            try:
                                date.fromisoformat(str(value)[:10])
                            except (ValueError, TypeError):
                                continue
                        if value is not None:
                            profile[key] = {'value': value, 'refs': [call['id']+'#'+path+'/'+source], 'unit': ''}
    return profiles


def coverage(config, result):
    distributions, leaders = source_rows(config, result)
    from app.joint_sample_structure import coverage as sample_coverage
    structure = [DISTRIBUTIONS[k] for k in DISTRIBUTIONS if k not in ('price', 'ratingValue') and not distributions.get(k)]
    structure += [CONCENTRATIONS[k]+'集中度' for k in CONCENTRATIONS if k != 'brand' and not leaders.get(k)]
    structure += sample_coverage(config, result)
    profiles = listing_profiles(config, result)
    entry = [a+':'+field for a in result.get('selected_asins', []) for field in ('launch', 'reviews')
             if field not in profiles.get(a, {})]
    if not profiles and not entry:
        entry = ['尚无已选ASIN上架与评分样本']
    return [
        {'slot': 'market_structure', 'title': '所选样本价格、评分、品牌与其他类目结构', 'missing': structure,
         'complete': not structure, 'tools': ['category_trend', 'category_top_list']},
        {'slot': 'entry_barriers', 'title': '新品进入与评分积累门槛', 'missing': entry,
         'complete': bool(profiles) and not entry, 'tools': ['asin_detail', 'category_trend'],
         'notice': '类目上架分布与所选ASIN上架/评分样本分别展示，不把样本中位数当最低进入门槛。'},
    ]


def bind(report, config, result, tables):
    from app.joint_report_data import number
    from app.joint_report_template import cell
    distributions, leaders = source_rows(config, result)
    def table(slot): return next(t for t in tables if t['slot'] == slot)
    def scalar(row, key, ratio=False):
        value = number(row.get(key))
        if ratio:
            value = value * 100 if value is not None and value <= 1 else None
        return cell(value, [row['_ref']+'/'+key] if value is not None else [], '%' if ratio else '')
    def chart(slot, title, chapter, rows, key, label, ratio=False):
        points = []
        for row in rows:
            metric = scalar(row, key, ratio)
            text = next((row[k] for k in label if row.get(k) is not None), None)
            if metric['value'] is not None and text is not None:
                points.append({'label': str(text), 'value': metric['value'], 'ref': ', '.join(metric['refs'])})
        if points:
            report['charts'].append({'slot': slot, 'chapter': chapter, 'title': title,
                'kind': 'horizontal_bar', 'unit': '%' if ratio else '商品数' if key == 'products' else '件',
                'note': rows[0]['_scope']+'；不与所选ASIN样本或其他月份相加。',
                'series': [{'name': '来源样本', 'points': points}]})
    rows = []
    for metric, buckets in distributions.items():
        if metric in ('price', 'ratingValue'): continue
        for bucket in buckets:
            label_key = 'label' if bucket.get('label') is not None else 'key'
            rows.append({'dimension': cell(DISTRIBUTIONS[metric], [bucket['_ref']]),
                'bucket': cell(bucket.get(label_key), [bucket['_ref']+'/'+label_key]),
                **{k: scalar(bucket, k, k.endswith('Share')) for k in ('products', 'sales', 'productShare', 'salesShare')},
                'period': cell(bucket['_scope'], [bucket['_ref']])})
        chart('structure_'+metric, DISTRIBUTIONS[metric]+'分布', 'competitors', buckets, 'products', ('label', 'key'))
    table('market_structure').update(rows=rows, missing=not rows,
        note='各维度保留来源统计期间和样本范围；没有商品数时不以销量替代，分桶占比按来源分母，不推算全市场。')
    rows = []
    for dimension, items in leaders.items():
        if dimension == 'brand': continue
        for row in items:
            name_key = next((k for k in ('brand', 'sellerName', 'asin') if row.get(k)), None)
            if name_key is None:
                continue
            rows.append({'dimension': cell(CONCENTRATIONS[dimension], [row['_ref']]),
                'name': cell(row[name_key], [row['_ref']+'/'+name_key]),
                **{k: scalar(row, k, k == 'salesShare') for k in ('sales', 'salesShare', 'newProducts', 'newSalesRatio')},
                'period': cell(row['_scope'], [row['_ref']])})
            # newSalesRatio is also a fractional share.
            rows[-1]['newSalesRatio'] = scalar(row, 'newSalesRatio', True)
        chart('concentration_'+dimension, CONCENTRATIONS[dimension]+'头部销量占比', 'competitors', items,
              'salesShare', ('brand', 'sellerName', 'asin'), True)
    table('market_concentration').update(rows=rows, missing=not rows,
        note='头部商品/品牌/卖家分别统计，不互相求和；份额直接来自来源分母，不以Top10之和归一化成100%。')
    profiles = listing_profiles(config, result)
    year, month = map(int, config['end_month'].split('-'))
    reference = date(year, month, monthrange(year, month)[1])
    threshold_index = year*12+month-1-6
    threshold = date(threshold_index//12, threshold_index%12+1,
                     min(reference.day, monthrange(threshold_index//12, threshold_index%12+1)[1]))
    entry_rows, cohorts = [], {'上架≤6个月': [], '上架>6个月': []}
    for asin, profile in profiles.items():
        launch = profile.get('launch', cell(None))
        try:
            launched = date.fromisoformat(str(launch['value'])[:10])
        except (ValueError, TypeError):
            launched = None
        refs = launch['refs']
        group = ('上架≤6个月' if launched > threshold else '上架>6个月') if launched and launched <= reference else '研究期后上架' if launched else '日期未取得'
        if group in cohorts:
            cohorts[group].append(profile)
        entry_rows.append({'asin': profile['asin'], 'launch': launch, 'cohort': cell(group, refs),
            'reviews': profile.get('reviews', cell(None)), 'rating': profile.get('rating', cell(None)),
            'price': profile.get('price', cell(None))})
    table('entry_profiles').update(rows=entry_rows, missing=not entry_rows,
        note=f'以上架日期相对研究期末{reference}划分6个月；按已选ASIN统计，不把变体上市时间当家族首次上市。评分人数为来源快照，并非历史期末评分数或文字评论数。')
    summary = []
    dated = sum(len(samples) for samples in cohorts.values())
    for group, samples in cohorts.items():
        counts = [p['reviews']['value'] for p in samples if p.get('reviews')]
        refs = [r for p in samples for c in p.values() for r in c['refs']]
        summary.append({'cohort': cell(group, refs), 'count': cell(len(samples), refs),
            'share': cell(len(samples)/dated*100 if dated else None,
                          [r for group_samples in cohorts.values() for p in group_samples for r in p.get('launch', {}).get('refs', [])]),
            'review_median': cell(median(counts) if counts else None, [r for p in samples if p.get('reviews') for r in p['reviews']['refs']]),
            'review_covered': cell(len(counts), refs)})
    table('entry_barriers').update(rows=summary if profiles else [], missing=not profiles,
        note='新品占比按上架日期已知且不晚于研究期末的所选ASIN计算；评分数中位数只是积累水平，不能解释为进入必需评论数。缺失不补零。')
    points = [{'label': r['cohort']['value'], 'value': r['count']['value'], 'ref': ', '.join(r['count']['refs'])} for r in summary]
    if profiles and any(p['value'] for p in points):
        report['charts'].append({'slot': 'entry_cohorts', 'chapter': 'competitors', 'title': '已选商品新老上架结构',
            'kind': 'horizontal_bar', 'unit': '个ASIN', 'note': table('entry_profiles')['note'],
            'series': [{'name': '已选ASIN样本', 'points': points}]})
