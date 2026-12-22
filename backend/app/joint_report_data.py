"""Report-driven coverage and deterministic binding of saved provider evidence.

No I/O. Preserve raw JSON pointers; never infer family sales from variant sales.
"""
import math
import re
from app.joint_keyword_data import keyword_evidence, coverage as keyword_coverage, targets as keyword_targets
from app.joint_keyword_data import trend_words
from app.joint_market_data import evidence as market_evidence


def months(start, end):
    year, month = map(int, start.split('-'))
    result = []
    while f'{year:04d}-{month:02d}' <= end:
        result.append(f'{year:04d}-{month:02d}')
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return result


def comparison_start(config):
    year, month = map(int, config['start_month'].split('-'))
    index = year * 12 + month - 1 - len(months(config['start_month'], config['end_month']))
    return f'{index // 12:04d}-{index % 12 + 1:02d}'


def number(value):
    if isinstance(value, bool): return None
    try: value = float(value)
    except (ValueError, TypeError): return None
    return value if math.isfinite(value) and value >= 0 else None


def records(node, pointer=''):
    if isinstance(node, dict):
        yield node, pointer
        for key, value in node.items():
            yield from records(value, pointer + '/' + str(key).replace('~', '~0').replace('/', '~1'))
    elif isinstance(node, list):
        for i, value in enumerate(node): yield from records(value, pointer + '/' + str(i))


def evidence_index(config, result):
    """Typed, compact index of actual response fields with original references."""
    calls = result.get('calls', [])
    latest = {c['key']: c['id'] for c in calls if c.get('key') and c.get('status') == 'succeeded'}
    calls = [c for c in calls if c.get('status') == 'succeeded'
             and (c.get('tool') == 'asin_sales_trend' or not c.get('key') or latest[c['key']] == c['id'])
             and isinstance(c.get('response'), dict)
             and not c.get('response', {}).get('_tool_error')
             and c.get('response', {}).get('success') is not False]
    selected = set(result.get('selected_asins', []))
    identities, histories, keywords, reviews, traffic, snapshots, keyword_info = {}, [], {}, [], {}, [], []
    history_status = []
    for call in calls:
        tool, response, args = call.get('tool'), call.get('response') or {}, call.get('arguments', {})
        if not isinstance(response, dict): continue
        site = args.get('marketplace') or args.get('country')
        if site and site != config.get('marketplace'): continue
        ref = lambda p: call['id'] + '#' + p
        if tool in ('asin_list', 'asin_detail', 'asin_content_list', 'get_asin_info', 'get_asin_variations'):
            for row, path in records(response):
                asin = row.get('asin') or row.get('inputAsin')
                parent_key = next((k for k in ('parentAsin', 'parent_asin', 'parent', 'parentASIN') if re.fullmatch(r'[A-Z0-9]{10}', str(row.get(k, '')))), None)
                if asin in selected and parent_key:
                    identities[asin] = {'parent': row[parent_key], 'ref': ref(path+'/'+parent_key)}
                if asin in selected and 'monthlySales' in row:
                    snapshots.append({'asin': asin, 'parent': row.get(parent_key) if parent_key else None,
                        'sales': number(row['monthlySales']), 'scope': row.get('monthlySalesScope'),
                        'period': response.get('dataMode'), 'ref': ref(path+'/monthlySales'),
                        'scope_ref': ref(path+'/monthlySalesScope'), 'period_ref': ref('/dataMode'),
                        'brand': row.get('brand'), 'revenue': number(row.get('monthlyRevenue')),
                        'revenue_ref': ref(path+'/monthlyRevenue') if 'monthlyRevenue' in row else None,
                        'currency': row.get('currency'),
                        'signature': (call.get('provider'), tool, args.get('marketplace') or args.get('country'), call.get('created_at', '')[:10])})
        if tool == 'asin_sales_trend' and call.get('provider') == 'sellersprite':
            series = response.get('series') or {}
            if not isinstance(series, dict): continue
            valid = [p for p in (series.get('parentSales') or []) if isinstance(p, dict)
                     and number(p.get('value')) is not None and config['start_month'] <= str(p.get('date', ''))[:7] <= config['end_month']] if isinstance(series.get('parentSales', []), list) else []
            history_status.append({'asin': args.get('asin'), 'months': sorted({str(p['date'])[:7] for p in valid}),
                'empty': not valid, 'ref': ref('/series/parentSales')})
            for key in ('parentSales', 'parentSalesAmount', 'childSales'):
                values = series.get(key) or []
                if not isinstance(values, list): continue
                for i, point in enumerate(values):
                    if not isinstance(point, dict) or number(point.get('value')) is None: continue
                    date = str(point.get('date', ''))[:7]
                    if not re.fullmatch(r'\d{4}-\d{2}', date): continue
                    histories.append({'asin': args.get('asin'), 'metric': key, 'month': date,
                        'value': number(point['value']), 'ref': ref(f'/series/{key}/{i}/value'),
                        'date_ref': ref(f'/series/{key}/{i}/date'), 'changes': response.get('parentChangeHis') or [],
                        'currency': response.get('currency'),
                        'signature': (call.get('provider'), tool, args.get('marketplace'), call.get('created_at', '')[:10])})
        if tool == 'keyword_trend' and call.get('provider') == 'sellersprite':
            if str(response.get('granularity', args.get('granularity', 'MONTH'))).upper() != 'MONTH': continue
            series = response.get('series') or {}
            if not isinstance(series, dict) or not isinstance(series.get('searchVolume', []), list): continue
            keyword = str(args.get('keyword') or response.get('keyword') or '').strip().casefold()
            points = keywords.setdefault(keyword, {})
            for i, point in enumerate(series.get('searchVolume') or []):
                if not isinstance(point, dict) or number(point.get('value')) is None: continue
                date = str(point.get('date', ''))[:7]
                if re.fullmatch(r'\d{4}-\d{2}', str(point.get('date', ''))):
                    points[date] = {'month': date, 'value': number(point['value']),
                        'ref': ref(f'/series/searchVolume/{i}/value'), 'date_ref': ref(f'/series/searchVolume/{i}/date')}
        if tool == 'asin_review_list':
            for row, path in records(response):
                body = row.get('content') or row.get('body') or row.get('text')
                star = number(row.get('star', row.get('rating')))
                date = str(row.get('date', row.get('reviewDate', '')))[:7]
                if body and star is not None and 1 <= star <= 5 and config['start_month'] <= date <= config['end_month']:
                    reviews.append({'asin': args.get('asin'), 'star': star, 'month': date, 'ref': ref(path),
                        'identity': str(row.get('reviewId') or row.get('review_id') or (str(args.get('asin'))+'|'+str(row.get('date', row.get('reviewDate')))+'|'+str(star)+'|'+str(body)))})
        if tool == 'get_asin_traffic' and call.get('provider') == 'xiyou':
            for row, path in records(response):
                if row.get('asin') in selected and any(number(row.get(k)) is not None for k in ('organicTrafficRatio', 'advertisingTrafficRatio')):
                    traffic[row['asin']] = {'asin': row['asin'], 'fields': {k: {'value': float(row[k]), 'ref': ref(path+'/'+k)}
                        for k in ('organicTrafficRatio', 'advertisingTrafficRatio', 'totalTrafficGrowthRate') if type(row.get(k)) in (int, float) and math.isfinite(row[k]) and (k == 'totalTrafficGrowthRate' or 0 <= row[k] <= 1)}}
    # Retain older successful historical months when a retry returns a shorter
    # series. New valid values replace overlapping months; known parent changes
    # remain conservative even when a later partial response omits metadata.
    changes_by_asin = {}
    for point in histories:
        changes = point['changes']
        if not isinstance(changes, list): changes_by_asin[point['asin']] = [None]
        else: changes_by_asin.setdefault(point['asin'], []).extend(changes)
    # Accept explicit parentSales series returned for a selected child only when
    # its verified parent remained stable throughout the research period.
    monthly = {}
    for point in histories:
        asin = point['asin']
        parent = identities.get(asin, {}).get('parent')
        if not parent and asin in {p['parent'] for p in identities.values()}: parent = asin
        if not parent: continue
        if point['metric'] == 'parentSalesAmount' and (point['currency'] not in (None, 'USD') or point['currency'] is None and point['signature'][2] != 'US'): continue
        if any(not isinstance(c, dict) or config['start_month'] <= str(c.get('date', ''))[:7] <= config['end_month'] for c in changes_by_asin[asin]): continue
        key = (parent, point['metric'], point['month'])
        previous = monthly.get(key)
        # A direct parent query takes precedence over a child's parent metric.
        if previous and previous['asin'] == parent and asin != parent: continue
        monthly[key] = {**point, 'parent': parent}
    unique_reviews = {r['identity']: r for r in reviews}
    keyword_rows = keyword_evidence(result, config.get('marketplace'))
    keyword_info = [{'keyword': row['keyword'], 'ref': row['ref'], 'fields': sorted(row['values'])}
                    for row in keyword_rows if row['values']]
    return {'identities': identities, 'monthly': list(monthly.values()), 'keywords': keywords,
            'reviews': [{k: v for k, v in row.items() if k != 'identity'} for row in unique_reviews.values()], 'traffic': list(traffic.values()), 'snapshots': snapshots,
            'keyword_info': keyword_info, 'keyword_evidence': keyword_rows, 'history_status': history_status}


def coverage_reason(slot, data, result):
    if slot in ('keyword_history', 'keyword_yoy'):
        from app.joint_source_status import source_gaps, gap_notice
        gaps = [gap_notice(g) for g in source_gaps(result) if g['tool'] == 'keyword_trend']
        if gaps:
            return '；'.join(gaps) + ' 未取得的趋势保留为空，不补零，不代表搜索需求为零。'
    if slot == 'monthly_sales':
        queried = data['history_status']
        return f"市场总量须来自对应类目报告，不能以样本替代。已查{len(queried)}个ASIN历史，其中{sum(r['empty'] for r in queried)}个未返回研究期父体销量；仅汇总父体关系稳定的已知月份，其他历史仍可在明细复核。"
    if slot == 'recent_sales' and any(r['scope'] == 'representative_variant' for r in data['snapshots']):
        return '来源提供的是代表变体销量，已单独展示；缺少同口径家族合计，不能将变体值冒充家族总量。'
    if slot == 'reviews':
        return f"已取得{len(data['reviews'])}条去重研究期评论，覆盖{len({r['asin'] for r in data['reviews']})}个查询ASIN；其余家族尚无有效样本。"
    if slot == 'keywords':
        count = len({r['keyword'] for r in data['keyword_info']})
        return f'已取得{count}个词的有效指标；相关词与代表竞品流量词按优先样本采集。缺少搜索量、CPC或竞争难度的字段单独标记，空结果不补零；历史搜索量不能替代当前快照。'
    return result.get('unavailable_data', {}).get(slot, '') or '有效数据覆盖尚不完整，已取得的数据继续展示；缺失不补零。'


def requirements(config, result, index=None):
    data = index or evidence_index(config, result)
    expected = months(config['start_month'], config['end_month'])
    selected = set(result.get('selected_asins', []))
    parents = {v['parent'] for v in data['identities'].values()}
    keywords = list(dict.fromkeys([*trend_words(config, result, data.get('keyword_evidence', [])), *data['keywords'].keys()]))
    keyword_status = keyword_coverage(config, result, data)
    market = market_evidence(config, result)
    market_missing = [f'市场:{m}' for m in expected if market['monthly'].get(m, {}).get('sales', {}).get('value') is None]
    def item(slot, title, missing, tools, **extra):
        return {'slot': slot, 'title': title, 'complete': not missing, 'missing': missing, 'tools': tools, **extra}
    sales = {(p['parent'], p['month']) for p in data['monthly'] if p['metric'] == 'parentSales'}
    review_asins = {r['asin'] for r in data['reviews']}
    review_parents = {data['identities'].get(a, {}).get('parent', a) for a in review_asins}
    latest_reviews = {}
    for c in result.get('calls', []):
        if c.get('provider') == 'sellersprite' and c.get('tool') == 'asin_review_list' and c.get('status') == 'succeeded':
            key = str(c.get('arguments', {}).get('asin'))+str(c.get('arguments', {}).get('star', ''))+str(c.get('arguments', {}).get('page', 1))
            latest_reviews[key] = c
    pending_reviews = [c['id']+':评论来源仍在异步采集' for c in latest_reviews.values()
                       if isinstance(c.get('response'), dict) and c['response'].get('allStarsDone') is False]
    pages = []
    for call in result.get('calls', []):
        response = call.get('response') or {}
        if call.get('status') != 'succeeded' or not isinstance(response, dict) or response.get('_tool_error'): continue
        page = response.get('page') or {}
        if call.get('tool') in ('asin_list', 'get_keyword_asin_analysis') and isinstance(page, dict) and page.get('hasMore') is True:
            args = call.get('arguments', {})
            cursor = page.get('nextCursor')
            followed = any(c.get('status') == 'succeeded' and c.get('tool') == call.get('tool')
                and c.get('provider') == call.get('provider')
                and {k:v for k,v in c.get('arguments', {}).items() if k != 'page'} == {k:v for k,v in args.items() if k != 'page'}
                and isinstance(c.get('arguments', {}).get('page'), dict)
                and c['arguments']['page'].get('cursor') == cursor
                for c in result.get('calls', [])) if cursor is not None else False
            if not followed: pages.append(call['id']+':仍有下一页；受样本上限约束时明确说明抽样边界')
    from app.joint_market_dimensions import coverage as dimension_coverage
    from app.joint_keyword_depth import coverage as depth_coverage
    return [
        item('sample_pagination', '商品发现分页与样本边界', pages, ['asin_list', 'get_keyword_asin_analysis']),
        item('identity', '商品规格与父体关系', sorted(selected - data['identities'].keys()), ['asin_detail', 'get_asin_variations']),
        item('monthly_sales', '市场及代表家族月度销量', market_missing+[f'{p}:{m}' for p in sorted(parents) for m in expected if (p, m) not in sales] + sorted(selected - data['identities'].keys()), ['category_report_detail', 'asin_sales_trend', 'get_asin_order_trends'], expected_families=len(parents), expected_months=expected),
        item('recent_sales', '所选家族研究期销量与销售额合计',
             [f'{p}:{m}:{metric}' for p in sorted(parents) for m in expected for metric in ('parentSales', 'parentSalesAmount')
              if not any(v['parent'] == p and v['month'] == m and v['metric'] == metric for v in data['monthly'])]
             + sorted(selected - data['identities'].keys()), ['asin_sales_trend'],
             notice='全部已选家族按父体去重、逐月累计；代表变体销量不能替代家族合计，缺失不补零。'),
        item('keyword_history', '核心关键词搜索趋势', [f'{k}:{m}' for k in keywords for m in expected if m not in data['keywords'].get(k, {})], ['keyword_trend']),
        item('keyword_yoy', '核心词前一等长期间搜索量', [f'{k}:{m}' for k in keywords for m in months(comparison_start(config), expected[0])[:-1] if m not in data['keywords'].get(k, {})], ['keyword_trend'], comparison_start=comparison_start(config)),
        item('reviews', '好差评与覆盖窗口', ([] if any(r['star'] >= 4 for r in data['reviews']) else ['研究期好评']) + ([] if any(r['star'] <= 3 for r in data['reviews']) else ['研究期差评']) + [p+':未采样评论' for p in sorted(parents-review_parents)] + pending_reviews, ['asin_review_list'], covered_asins=sorted(review_asins), valid_count=len(data['reviews']), notice='好差评均存在仅代表有效样本，不代表全部家族或研究期全量评论；按有效日期续页，异步结果未完成单独披露。'),
        item('keywords', '当前关键词与点击竞争', keyword_status.pop('missing'),
             ['keyword_related_list', 'get_asin_keywords', 'get_keyword_info', 'keyword_batch_info'], **keyword_status),
        item('traffic', '流量与广告结构', sorted(selected - {r['asin'] for r in data['traffic']}), ['get_asin_traffic'], notice='近7日快照，不能冒充研究期历史。'),
        *dimension_coverage(config, result), depth_coverage(config, result, data),
    ]


def bind_saved_data(report, config, result, tables, overview, metrics, panel=()):
    """Fill fixed slots from raw evidence even if the narrative model omitted them."""
    from app.joint_source_status import source_gaps, gap_notice
    for gap in source_gaps(result):
        notice = gap_notice(gap)
        if notice not in report.setdefault('limitations', []):
            report['limitations'].append(notice)
    data = evidence_index(config, result)
    report['data_requirements'] = requirements(config, result, data)
    report['data_status'] = 'partial' if any(not r['complete'] for r in report['data_requirements']) else 'covered'
    report['data_status_label'] = '阶段性报告 · 基于已获取数据分析' if report['data_status'] == 'partial' else '已采集维度覆盖报告'
    report['coverage_summary'] = [{'slot': r['slot'], 'title': r['title'], 'complete': r['complete'],
        'missing_count': len(r['missing']), 'reason': coverage_reason(r['slot'], data, result)} for r in report['data_requirements']]
    for requirement in report['data_requirements']:
        if not requirement['complete']:
            reason = coverage_reason(requirement['slot'], data, result)
            report['limitations'].append(requirement['title'] + '：' + (reason or '有效数据覆盖尚不完整；详见下载数据中的缺口清单。'))
    cell = lambda value, refs=(): {'value': value, 'refs': list(refs), 'unit': ''}
    periods = months(config['start_month'], config['end_month'])
    def table(slot): return next(t for t in tables if t['slot'] == slot)
    def chart(slot, series, note):
        target = next(v for v in overview if v['slot'] == slot)
        report['charts'].append({'slot': slot, 'chapter': 'sales' if slot == 'sales_history' else 'demand',
            'title': target['title'], 'unit': target['unit'], 'kind': 'line', 'note': note, 'series': series})
        target['index'] = len(report['charts']) - 1
    recent_groups = {}
    for row in data['snapshots']:
        if row['parent'] and row['sales'] is not None and row['scope'] in ('parent', 'family') and row['period'] == 'NEAR_30_DAYS':
            recent_groups.setdefault(row['signature'], {})[row['parent']] = row
    recent = list(max(recent_groups.values(), key=len, default={}).values())
    if recent and metrics[0]['value'] is None:
        refs = [ref for r in recent for ref in (r['ref'], r['scope_ref'], r['period_ref'])]
        total = sum(r['sales'] for r in recent)
        metrics[0].update(value=total, refs=refs, scope=f'{len(recent)}个已核实父体；同来源近30天')
        metrics[3].update(value=sum(sorted((r['sales'] for r in recent), reverse=True)[:5])/total*100 if total else None,
                          refs=refs, scope=f'前5家族／{len(recent)}个有销量家族')
        incomes = [r for r in recent if r['revenue'] is not None and r['currency'] == 'USD']
        if incomes:
            metrics[1].update(value=sum(r['revenue'] for r in incomes), refs=[r['revenue_ref'] for r in incomes],
                              scope=f'{len(incomes)}个家族的来源美元收入，未按当前价格推算')
        if total:
            brands = {}
            for r in recent: brands[str(r['brand'] or '未提供品牌')] = brands.get(str(r['brand'] or '未提供品牌'), 0) + r['sales']
            target = next(v for v in overview if v['slot'] == 'brand_share')
            report['charts'].append({'slot': 'brand_share', 'chapter': 'demand', 'title': target['title'], 'unit': '%', 'kind': 'bar',
                'note': '仅已核实家族近30天样本销量份额，不能解释为全市场份额。', 'series': [{'name': '样本销量份额',
                    'points': [{'label': brand, 'value': sales/total*100, 'ref': ', '.join(refs)} for brand, sales in sorted(brands.items(), key=lambda v: -v[1])]}]})
            target['index'] = len(report['charts'])-1
    # Keep the canonical family metrics empty when only representative variants
    # exist. A separately labelled view makes usable observations visible without
    # changing their scope or claiming a family/market total.
    variant_groups = {}
    for row in data['snapshots']:
        if row['sales'] is not None and row['scope'] == 'representative_variant' and row['period'] == 'NEAR_30_DAYS':
            family = row['parent'] or data['identities'].get(row['asin'], {}).get('parent') or row['asin']
            group = variant_groups.setdefault(row['signature'], {})
            if family not in group or row['sales'] > group[family]['sales']:
                group[family] = row
    variants = list(max(variant_groups.values(), key=len, default={}).values())
    report['observed_variant_metrics'] = []
    if variants and metrics[0]['value'] is None:
        refs = [ref for row in variants for ref in (row['ref'], row['scope_ref'], row['period_ref'])]
        total = sum(row['sales'] for row in variants)
        scope = f'{len(variants)}个家族各取一个代表变体；不是家族合计或全市场总量'
        incomes = [row for row in variants if row['revenue'] is not None and row['currency'] == 'USD']
        report['observed_variant_metrics'] = [
            {**cell(total, refs), 'slot': 'recent_sales', 'label': '近30天代表变体样本销量', 'unit': '件', 'period': '近30天', 'scope': scope},
            {**cell(sum(row['revenue'] for row in incomes) if incomes else None,
                    [row['revenue_ref'] for row in incomes]), 'slot': 'recent_revenue', 'label': '近30天代表变体样本收入', 'unit': '美元', 'period': '近30天', 'scope': f'{len(incomes)}个有美元收入的代表变体；来源值，未按价格推算'},
            {**cell(sum(sorted((row['sales'] for row in variants), reverse=True)[:5])/total*100 if total else None, refs),
             'slot': 'cr5', 'label': '前5代表变体样本销量占比', 'unit': '%', 'period': '近30天', 'scope': scope}]
        if total and next(v for v in overview if v['slot'] == 'brand_share')['index'] is None:
            brands = {}
            for row in variants:
                brand = str(row['brand'] or '未提供品牌')
                brands[brand] = brands.get(brand, 0) + row['sales']
            target = next(v for v in overview if v['slot'] == 'brand_share')
            target['title'] = '品牌销量占比 · 代表变体观察样本'
            report['charts'].append({'slot': 'brand_share', 'chapter': 'demand', 'title': target['title'], 'unit': '%', 'kind': 'bar',
                'note': scope, 'series': [{'name': '代表变体样本销量份额', 'points': [
                    {'label': brand, 'value': sales/total*100, 'ref': ', '.join(refs)}
                    for brand, sales in sorted(brands.items(), key=lambda pair: -pair[1])]}]})
            target['index'] = len(report['charts'])-1
    # Natural-month history can be collected on different days. Keep the same
    # provider/tool/site, but do not discard a family solely for its capture day.
    groups = {}
    for p in data['monthly']:
        if p['month'] in periods: groups.setdefault(p['signature'][:3], []).append(p)
    points = max(groups.values(), key=lambda rows: len({(p['parent'], p['month']) for p in rows if p['metric'] == 'parentSales'}), default=[])
    sales = {(p['parent'], p['month']): p for p in points if p['metric'] == 'parentSales'}
    revenue = {(p['parent'], p['month']): p for p in points if p['metric'] == 'parentSalesAmount'}
    families = {parent for parent, _ in sales}
    fixed = {p for p in families if all((p, m) in sales for m in periods)}
    if sales:
        rows, totals, constants = [], [], []
        for month in periods:
            observed = [p for (parent, m), p in sales.items() if m == month]
            from app.joint_collection_policy import paired_history
            incomes = [p for (parent, m), p in revenue.items() if m == month and (parent, m) in sales
                       and paired_history(sales[(parent, m)], p, result)]
            fixed_points = [sales[(p, month)] for p in sorted(fixed)]
            refs = [r['ref'] for r in observed]
            value = sum(r['value'] for r in observed) if observed else None
            constant = sum(r['value'] for r in fixed_points) if fixed_points else None
            rows.append({'month': cell(month, [r['date_ref'] for r in observed]), 'sales': cell(value, refs),
                'revenue': cell(sum(r['value'] for r in incomes) if incomes else None, [r['ref'] for r in incomes]),
                'families': cell(len(observed) if observed else None, refs), 'fixed_sales': cell(constant, [r['ref'] for r in fixed_points])})
            totals.append({'label': month, 'value': value, 'ref': ', '.join(refs)})
            constants.append({'label': month, 'value': constant, 'ref': ', '.join(r['ref'] for r in fixed_points)})
        note = f'按已选样本父体去重，汇总同来源同月份销量；不同采集日可复用，每个家族每月只计一次。固定完整面板{len(fixed)}个家族；父体变更未核实的记录不纳入。缺失不补零。'
        table('monthly_sales').update(rows=rows, missing=False, note=note)
        chart('sales_history', [{'name': '当月有数据家族合计', 'points': totals}, {'name': '固定完整家族', 'points': constants}], note)
    demand_rows, keyword_series = [], []
    previous = months(comparison_start(config), periods[0])[:-1]
    for keyword, all_points in data['keywords'].items():
        current_points = [all_points[m] for m in periods if m in all_points]
        prior_points = [all_points[m] for m in previous if m in all_points]
        if not current_points: continue
        refs = [p['ref'] for p in current_points]
        total = sum(p['value'] for p in current_points) if len(current_points) == len(periods) else None
        prior = sum(p['value'] for p in prior_points) if len(prior_points) == len(previous) else None
        growth = (total / prior - 1) * 100 if total is not None and prior else None
        demand_rows.append({'keyword': cell(keyword, refs), 'current': cell(total, refs),
            'previous': cell(prior, [p['ref'] for p in prior_points]), 'yoy': cell(growth, refs + [p['ref'] for p in prior_points]),
            'last': cell(all_points[periods[-1]]['value'], [all_points[periods[-1]]['ref']]) if periods[-1] in all_points else cell(None),
            'peak': cell(max(p['value'] for p in current_points), refs)})
        keyword_series.append({'name': keyword, 'points': [{'label': m, 'value': all_points.get(m, {}).get('value'), 'ref': all_points.get(m, {}).get('ref', '')} for m in periods]})
        if keyword == config['topic'].casefold() and len(periods) == 12 and growth is not None:
            metrics[2].update(value=growth, refs=refs + [p['ref'] for p in prior_points], scope=keyword+'；完整研究期／前一等长期间')
    if demand_rows:
        existing = {str(row['keyword']['value']).casefold(): row for row in table('keyword_demand')['rows']}
        for row in demand_rows:
            old = existing.pop(str(row['keyword']['value']).casefold(), {})
            for key, value in row.items():
                if value['value'] is None and old.get(key, {}).get('value') is not None:
                    row[key] = old[key]
        demand_rows.extend(existing.values())
        table('keyword_demand').update(rows=demand_rows, missing=False, note='按来源月搜索量合计；不完整期间的合计与同比保留缺失，峰值仅指已观察月份。')
        chart('keyword_history', keyword_series, table('keyword_demand')['note'])
    if data['traffic']:
        rows = []
        for row in data['traffic']:
            out = {'asin': cell(row['asin'], [p['ref'] for p in row['fields'].values()])}
            for key, source in (('organic', 'organicTrafficRatio'), ('paid', 'advertisingTrafficRatio'), ('change', 'totalTrafficGrowthRate')):
                value = row['fields'].get(source)
                out[key] = cell(value['value'] * 100, [value['ref']]) if value else cell(None)
                out[key]['unit'] = '%'
            rows.append(out)
        table('traffic').update(rows=rows, missing=False, note='西柚近7日流量快照；与前7日相比，不能解释为年度趋势。')
    bind_detail_tables(report, config, result, tables)
    from app.joint_market_data import bind as bind_market
    bind_market(report, config, result, tables, overview, metrics, data)
    from app.joint_family_totals import bind as bind_family_totals
    bind_family_totals(report, config, result, tables, metrics, data, panel)
    from app.joint_market_dimensions import bind as bind_dimensions
    from app.joint_keyword_depth import bind as bind_depth
    bind_dimensions(report, config, result, tables)
    from app.joint_sample_structure import bind as bind_sample_structure
    bind_sample_structure(report, config, result, tables, overview, panel)
    bind_depth(report, config, result, tables, data)
    return data


def bind_detail_tables(report, config, result, tables):
    """Display every available selected record without relying on model copying."""
    selected = set(result.get('selected_asins', []))
    cell = lambda value, refs=(), unit='': {'value': value, 'refs': list(refs), 'unit': unit}
    def target(slot): return next(t for t in tables if t['slot'] == slot)
    def merge(slot, key, rows):
        table = target(slot)
        def identity(row):
            text = str(row[key]['value'])
            asin = re.search(r'(?<![A-Z0-9])[A-Z0-9]{10}(?![A-Z0-9])', text) if key == 'brand_asin' else None
            return asin[0] if asin else text.casefold()
        old = {identity(r): r for r in table['rows']}
        for row in rows:
            identifier = identity(row)
            previous = old.get(identifier, {})
            for name, value in row.items():
                if value['value'] is None and previous.get(name, {}).get('value') is not None: row[name] = previous[name]
            old[identifier] = {**previous, **row}
        table.update(rows=list(old.values()), missing=not old)
    products, keywords, histories = {}, {}, []
    known_parents = {v['parent'] for v in evidence_index(config, result)['identities'].values()}
    latest = {c['key']: c['id'] for c in result.get('calls', []) if c.get('key') and c.get('status') == 'succeeded'}
    for call in result.get('calls', []):
        raw = call.get('response') or {}
        if call.get('status') != 'succeeded' or not isinstance(raw, dict) or raw.get('_tool_error'): continue
        if call.get('key') in latest and latest[call['key']] != call['id']: continue
        ref = lambda path: call['id']+'#'+path
        tool = call.get('tool')
        if tool in ('asin_list', 'asin_detail', 'get_asin_info'):
            for row, path in records(raw):
                asin = row.get('asin')
                if asin not in selected: continue
                product = products.setdefault(asin, {})
                for key in ('brand', 'price', 'rating', 'reviewCount', 'monthlySales', 'monthlySalesScope'):
                    if row.get(key) is not None:
                        product[key] = cell(row[key], [ref(path+'/'+key)])
                        if key == 'monthlySales': product['sales_provider'] = call.get('provider')
                product['asin'] = cell(asin, [ref(path+'/asin')])
                for i, rank in enumerate(row.get('subcategories') or []):
                    if isinstance(rank, dict) and number(rank.get('rank')) is not None:
                        product['rank'] = cell(rank['rank'], [ref(path+f'/subcategories/{i}/rank')])
                        break
        if tool == 'asin_sales_trend':
            asin = call.get('arguments', {}).get('asin')
            if asin not in selected and asin not in known_parents: continue
            series = raw.get('series') or {}
            if not isinstance(series, dict): continue
            points = {}
            for metric, key in (('parentSales','parent_sales'), ('childSales','child_sales')):
                values = series.get(metric) or []
                if not isinstance(values, list): continue
                for i, point in enumerate(values):
                    if not isinstance(point, dict): continue
                    month = str(point.get('date', ''))[:7]
                    if not config['start_month'] <= month <= config['end_month'] or number(point.get('value')) is None: continue
                    points.setdefault(month, {})[key] = cell(point['value'], [ref(f'/series/{metric}/{i}/value')])
            for month, values in sorted(points.items()):
                histories.append({'asin': cell(asin+' / '+month, [ref('/asin')]),
                    'parent_sales': values.get('parent_sales', cell(None)), 'child_sales': values.get('child_sales', cell(None)),
                    'changes': cell('逐月来源值；父体变更记录仅供个别分析，不与其他家族直接合计。' if raw.get('parentChangeHis') else '逐月来源值；缺失不补零。', [ref('/parentChangeHis')] if 'parentChangeHis' in raw else [])})
    compare = []
    for asin, p in products.items():
        identity = cell(str(p.get('brand', {}).get('value') or '未提供品牌')+' / '+asin,
                        p.get('brand', {}).get('refs', [])+p['asin']['refs'])
        rating = p.get('rating', cell(None)); count = p.get('reviewCount', cell(None))
        compare.append({'brand_asin': identity, 'price': p.get('price', cell(None)),
            'seller_sales': p.get('monthlySales', cell(None)) if p.get('sales_provider') == 'sellersprite' else cell(None),
            'xiyou_sales': cell(None), 'rank': p.get('rank', cell(None)),
            'rating_reviews': cell(f"{rating['value'] if rating['value'] is not None else '未取得'} / {count['value'] if count['value'] is not None else '未取得'}", rating['refs']+count['refs'])})
    if compare:
        merge('competitor_compare', 'brand_asin', compare)
        target('competitor_compare')['note'] += '\n逐项列出已选商品。近期销量保留来源口径；代表变体不等于家族销量，缺失不补零。'
    evidence = keyword_evidence(result)
    wanted = keyword_targets(config, evidence)
    for entry in evidence:
        word = entry['keyword']
        if word not in wanted: continue
        out = keywords.setdefault(word, {'keyword': cell(word, [entry['ref']])})
        for name, value in entry['values'].items():
            out[name] = dict(value)
        old = out.get('period', {}).get('value', '')
        if entry['period'] not in old:
            out['period'] = cell((old+'；' if old else '')+entry['period'],
                                 out.get('period', {}).get('refs', [])+[entry['ref']])
    # A discovered word with no metrics remains visible as missing, not dropped.
    for word in wanted:
        if word in keywords:
            row = keywords[word]
            for key in ('searches','weekly','cpc','difficulty','competition','click_share','period','advice'):
                row.setdefault(key, cell(None))
    if keywords:
        target_table = target('keywords')
        previous = {str(r['keyword']['value']).casefold(): r for r in target_table['rows']}
        for word, row in keywords.items():
            if row['advice']['value'] is None and word in previous:
                row['advice'] = previous[word].get('advice', cell(None))
        # The compiler owns factual columns; model-only guesses must not fill
        # a missing difficulty with product count, or monthly with weekly volume.
        target_table.update(rows=[keywords[w] for w in wanted if w in keywords], missing=False)
        target('keywords')['note'] += '\n'+keyword_coverage(config, result, evidence_index(config, result))['notice']+' 月搜索量与周搜索量分别展示；商品数不是难度评分，点击集中度按来源0至1比例换算为百分比。日期未返回时只标注采集日期，不当作统计日期。'
    if histories:
        target('parent_history').update(rows=histories, missing=False, note='全部已取得的逐月父体／子体销量，保留ASIN与月份；父体变更不妨碍单独展示，禁止混合求和。')
