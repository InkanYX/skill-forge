"""Selected-sample structure and brand shares compiled from saved evidence only."""
import math


def sample_data(config, result, panel=()):
    from app.joint_market_dimensions import listing_profiles
    from app.joint_report_data import evidence_index
    index = evidence_index(config, result)
    profiles = listing_profiles(config, result)
    for f in panel:
        asin = f['asin']['value']
        index['identities'].setdefault(asin, {'parent': f['parent']['value']})
        profile = profiles.setdefault(asin, {})
        for field in ('brand', 'price'): profile.setdefault(field, f[field])
        if f['sales']['value'] is not None:
            index['snapshots'].append({'asin': asin, 'sales': f['sales']['value'], 'scope': 'family',
                'period': 'NEAR_30_DAYS', 'ref': f['sales']['refs'][0], 'scope_ref': f['refs'][0],
                'signature': (f['provider'], 'validated_family_panel', config['marketplace'], '')})
    # Keep the user's first representative per verified family, rather than
    # selecting the most expensive/highest-selling sibling after observation.
    families = {}
    for asin in dict.fromkeys(result.get('selected_asins', [])):
        parent = index['identities'].get(asin, {}).get('parent', asin)
        families.setdefault(parent, asin)
    selected = set(families.values())
    groups = {}
    for row in index['snapshots']:
        if row['asin'] not in selected or row['sales'] is None:
            continue
        if row['scope'] not in ('parent', 'family', 'representative_variant'):
            continue
        # Unknown periods remain usable as explicitly unverified snapshots.
        # Never combine them with known rolling-month or monthly observations.
        key = (row['signature'], row['period'], 'family' if row['scope'] in ('parent', 'family') else 'variant')
        parent = index['identities'].get(row['asin'], {}).get('parent', row['asin'])
        groups.setdefault(key, {})[parent] = row
    key, values = max(groups.items(), key=lambda pair: (len(pair[1]), pair[0][1] == 'NEAR_30_DAYS'), default=(None, {}))
    sales = list(values.values())
    period = ('近30天' if key and key[1] == 'NEAR_30_DAYS' else
              '来源月度快照（未明确月份）' if key and key[1] == 'MONTHLY' else '近期快照（来源未提供统计周期）')
    scope = '家族销量' if key and key[2] == 'family' else '代表变体销量，非家族合计'
    return {'families': families, 'profiles': profiles, 'sales': sales,
            'period': period, 'sales_scope': scope,
            'unknown': sum(a not in index['identities'] for a in families.values())}


def coverage(config, result):
    data = sample_data(config, result)
    profiles, families = data['profiles'], data['families']
    missing = []
    for asin in families.values():
        p = profiles.get(asin, {})
        if not p.get('price') or p.get('currency', {}).get('value') != 'USD': missing.append(asin+':美元价格')
        if not p.get('rating') or not 1 <= p['rating']['value'] <= 5: missing.append(asin+':评分')
        if not str(p.get('brand', {}).get('value') or '').strip(): missing.append(asin+':品牌')
    covered = {r['asin'] for r in data['sales']}
    missing += [a+':同口径销量' for a in families.values() if a not in covered]
    return missing or ([] if families else ['尚无所选样本'])


def bind(report, config, result, tables, overview, panel=()):
    from app.joint_report_template import cell
    data = sample_data(config, result, panel)
    owned = {'brand_share', 'concentration_brand', 'structure_price', 'structure_ratingValue'}
    kept = [(i, c) for i, c in enumerate(report['charts']) if c.get('slot') not in owned]
    remap = {old: new for new, (old, _) in enumerate(kept)}
    report['charts'] = [c for _, c in kept]
    for visual in overview:
        visual['index'] = remap.get(visual['index'])
    families, profiles, sales = data['families'], data['profiles'], data['sales']
    total = len(families)
    unknown = data['unknown']
    base = f'仅用户所选范围，{total}个去重样本；同父体只取用户首个代表ASIN'
    if unknown: base += f'；{unknown}个ASIN父体未核实，暂单列'
    structure = next(t for t in tables if t['slot'] == 'market_structure')
    concentration = next(t for t in tables if t['slot'] == 'market_concentration')
    structure['title'] = '所选样本价格与评分分布 / 其他类目结构'
    concentration['title'] = '所选样本品牌集中度 / 类目商品与卖家集中度'
    # Fixed, readable bins; never move thresholds based on which product sells.
    bounds = [0, 100, 200, 300, 500, 1000, 2000, math.inf]
    for field, label, slot in (('price', '价格带', 'structure_price'), ('rating', '评分', 'structure_ratingValue')):
        buckets = {}
        for asin in families.values():
            p = profiles.get(asin, {})
            metric = p.get(field)
            if not metric: continue
            value = metric['value']
            if field == 'price':
                if p.get('currency', {}).get('value') != 'USD': continue
                i = next(i for i in range(len(bounds)-1) if bounds[i] <= value < bounds[i+1])
                name = f'${bounds[i]}–<{bounds[i+1]}' if math.isfinite(bounds[i+1]) else f'≥${bounds[i]}'
            else:
                if not 1 <= value <= 5: continue
                i = 0 if value < 3 else 1 if value < 4 else 2 if value < 4.5 else 3
                name = ('1–<3星', '3–<4星', '4–<4.5星', '4.5–5星')[i]
            b = buckets.setdefault(i, {'name': name, 'count': 0, 'refs': []})
            b['count'] += 1
            b['refs'].extend(metric['refs'])
        valid = sum(b['count'] for b in buckets.values())
        all_refs = [r for b in buckets.values() for r in b['refs']]
        note = base+f'；{label}有效{valid}/{total}，缺失{total-valid}；占比分母为有效样本数，非全类目；当前报价/评分快照，不代表研究期历史。'
        points = []
        for _, b in sorted(buckets.items()):
            structure['rows'].append({'dimension': cell('所选样本'+label, b['refs']), 'bucket': cell(b['name'], b['refs']),
                'products': cell(b['count'], b['refs']), 'productShare': cell(b['count']/valid*100, all_refs),
                'sales': cell(None), 'salesShare': cell(None), 'period': cell(note, all_refs)})
            points.append({'label': b['name'], 'value': b['count'], 'ref': ', '.join(b['refs'])})
        if points:
            report['charts'].append({'slot': slot, 'chapter': 'competitors', 'title': f'所选样本{label}分布（有效{valid}/{total}）',
                'kind': 'horizontal_bar', 'unit': '个样本', 'note': note, 'series': [{'name': '所选样本', 'points': points}]})
        report.setdefault('sample_structure_coverage', {})[field] = {'covered': valid, 'selected': total, 'missing': total-valid}
    brands = {}
    for asin in families.values():
        p = profiles.get(asin, {})
        brand = str(p.get('brand', {}).get('value') or '').strip() or '未提供品牌'
        b = brands.setdefault(brand.casefold(), {'name': brand, 'count': 0, 'sales': [], 'refs': []})
        b['count'] += 1
        b['refs'].extend(p.get('brand', {}).get('refs', []))
        b['sales'].extend(r for r in sales if r['asin'] == asin)
    total_sales = sum(r['sales'] for r in sales)
    coverage_note = base+f'；品牌{sum(b["name"] != "未提供品牌" for b in brands.values())}个；同口径销量覆盖{len(sales)}/{total}；{data["period"]}；{data["sales_scope"]}。缺失不补零，份额仅以已覆盖销量为分母。'
    all_refs = [ref for r in sales for ref in (r['ref'], r['scope_ref'])]
    points = []
    for b in sorted(brands.values(), key=lambda b: -sum(r['sales'] for r in b['sales'])):
        value = sum(r['sales'] for r in b['sales']) if b['sales'] else None
        refs = b['refs']+[r['ref'] for r in b['sales']]
        share = value/total_sales*100 if value is not None and total_sales else None
        concentration['rows'].append({'dimension': cell('所选样本品牌', refs), 'name': cell(b['name'], b['refs']),
            'sales': cell(value, refs), 'salesShare': cell(share, all_refs), 'newProducts': cell(None), 'newSalesRatio': cell(None),
            'period': cell(coverage_note+f' 本品牌覆盖{len(b["sales"])}/{b["count"]}个样本。', refs)})
        points.append({'label': b['name'], 'value': share, 'ref': ', '.join(refs+all_refs)})
    report['sample_brand_coverage'] = {'selected': total, 'covered': len(sales), 'brands': len(brands), 'period': data['period'], 'scope': data['sales_scope']}
    target = next(v for v in overview if v['slot'] == 'brand_share')
    title = f'所选样本品牌销量占比（覆盖{len(sales)}/{total}） · '+data['period']
    target['title'] = title
    chart = {'slot': 'brand_share', 'chapter': 'demand', 'title': title, 'unit': '%', 'kind': 'horizontal_bar',
        'note': coverage_note, 'series': [{'name': '已覆盖样本销量占比', 'points': points}]}
    if target['index'] is None:
        if brands:
            report['charts'].append(chart)
            target['index'] = len(report['charts'])-1
    else:
        report['charts'][target['index']] = chart
    # The fifth chapter and overview deliberately use exactly the same rows.
    if brands: report['charts'].append({**chart, 'slot': 'concentration_brand', 'chapter': 'competitors', 'title': '所选样本品牌集中度'})
    structure.update(missing=not structure['rows'], note=structure['note']+' 所选样本价格/评分单独按有效样本计算。')
    concentration.update(missing=not concentration['rows'], note=concentration['note']+' 品牌仅按所选样本统计，全部品牌列出；缺销量的品牌保留为空。')
