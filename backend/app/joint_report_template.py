"""Versioned reference layout and evidence-bound visual slots. No network access."""
import html
import re
from collections import defaultdict

from app.joint_report_validation import report_error

PROFILE = 'reference-market-report-v3'
# The order and columns are owned by the application, never by the model.
TABLES = (
    ('decision', 'decision', '判断依据', ('basis', '判断依据'), ('result', '结果'), ('meaning', '含义')),
    ('monthly_sales', 'sales', '市场与已选家族逐月销量', ('month', '月份'), ('market_sales', '市场统计总销量／件'), ('market_revenue', '市场统计总销售额／美元'), ('sales', '已覆盖家族销量合计／件'), ('revenue', '已覆盖家族收入／美元'), ('families', '有数据家族数'), ('coverage', '家族覆盖／已选总数'), ('fixed_sales', '固定完整家族销量／件')),
    ('keyword_demand', 'demand', '核心词搜索需求对照', ('keyword', '词'), ('current', '研究期搜索量'), ('previous', '前一等长期间'), ('yoy', '同比'), ('last', '末月搜索量'), ('peak', '研究期峰值')),
    ('competitor_compare', 'competitors', '已选竞品对照（保留来源口径）', ('brand_asin', '品牌／代表ASIN'), ('price', '报价'), ('xiyou_sales', '西柚近30天'), ('seller_sales', '卖家精灵近期'), ('rating_reviews', '评分／评论数'), ('rank', '小类排名')),
    ('parent_history', 'competitors', '历史复核也证明了父子体口径的重要性', ('asin', '核验ASIN'), ('parent_sales', '研究期父体销量'), ('child_sales', '研究期子体销量'), ('changes', '历史父体变动记录')),
    ('review_opportunities', 'reviews', '评论证据与产品验证方向', ('issue', '问题'), ('evidence', '具体评论证据（研究期）'), ('validation', '产品验证方向')),
    ('keywords', 'traffic', '当前关键词与流量：先拿精准需求', ('keyword', '关键词'), ('searches', '月搜索量'), ('weekly', '周搜索量'), ('cpc', 'CPC／美元'), ('difficulty', '竞争难度'), ('competition', '竞争商品数'), ('click_share', '点击集中度／%'), ('period', '来源与统计日期'), ('advice', '建议')),
    ('traffic', 'traffic', '近7日竞品流量结构', ('asin', 'ASIN'), ('organic', '自然流量占比'), ('paid', '广告流量占比'), ('change', '总流量较前7日')),
    ('market_structure', 'competitors', '类目市场结构分布', ('dimension', '维度'), ('bucket', '分组'), ('products', '商品数'), ('productShare', '商品占比／%'), ('sales', '销量'), ('salesShare', '销量占比／%'), ('period', '范围与期间')),
    ('market_concentration', 'competitors', '商品、品牌与卖家集中度', ('dimension', '维度'), ('name', '头部对象'), ('sales', '销量'), ('salesShare', '销量占比／%'), ('newProducts', '新品数'), ('newSalesRatio', '新品销量占比／%'), ('period', '范围与期间')),
    ('entry_profiles', 'competitors', '新品上架与评分积累样本', ('asin', '已选ASIN'), ('launch', '上架日期'), ('cohort', '新老分组'), ('reviews', '评分人数快照'), ('rating', '评分'), ('price', '报价')),
    ('entry_barriers', 'competitors', '新品进入门槛对照', ('cohort', '分组'), ('count', '已知上架日期ASIN数'), ('share', '已知日期样本占比／%'), ('review_median', '评分人数中位数'), ('review_covered', '有评分人数的ASIN数')),
    ('keyword_depth', 'traffic', '关键词深度分析与历史覆盖', ('keyword', '关键词'), ('relevance', '相关性分组'), ('purchase_rate', '末个有效月／来源快照购买率%'), ('title_density', '标题密度'), ('spr', 'SPR'), ('aba_rank', '末个有效月ABA排名'), ('click_share', 'ABA Top3点击%'), ('conversion_share', 'ABA Top3转化%'), ('coverage', '搜索趋势覆盖'), ('period', '数据期间')),
    ('sources', 'sources', '数据追溯', ('content', '内容'), ('file', '证据文件')),
)
COMPILED_SLOTS = {'market_structure', 'market_concentration', 'entry_profiles', 'entry_barriers', 'keyword_depth'}
METRICS = (
    ('recent_sales', '所选家族总销量', '件'),
    ('recent_revenue', '所选家族总销售额', '美元'),
    ('keyword_yoy', '核心词年搜索量同比', '%'),
    ('cr5', '样本前5家族销量占比', '%'),
)
VISUALS = (
    ('sales_history', '月度销量：小类总量与已选家族', '件'),
    ('keyword_history', '核心词月搜索量 · 卖家精灵', '次数'),
    ('brand_share', '品牌近期销量占比 · 仅观察样本', '%'),
)


def contract():
    return '\n固定模板版本：' + PROFILE + '''。不得自行增删报表板块或更换指标口径。
charts增加slot：sales_history（总市场来源类目统计与代表家族两条曲线）、keyword_history（输入词与最多4个扩展核心词月搜索量）、brand_share（品牌样本销量百分比，不能用商品数代替）。
highlights增加slot：recent_sales,recent_revenue,keyword_yoy,cr5。前两项由程序按所选样本去重家族，绑定研究期逐月销量和销售额合计，模型不填写；缺失不补零，标明实际覆盖。类目市场数据另作对照，不替代所选家族合计。
tables增加slot并严格使用下列key；每张表均返回，缺失字段为null，无对应证据rows为空数组。不要把表格数据写成散文。
''' + '\n'.join(f'{s[0]}（{s[1]}）：' + ', '.join(f'{k}={label}' for k, label in s[3:]) for s in TABLES if s[0] not in COMPILED_SLOTS) + '''
market_structure,market_concentration,entry_profiles,entry_barriers,keyword_depth表和图由程序绑定，模型不用重抄，只在章节中解释市场结构、新品门槛、关键词深度证据的决策含义，不按缺失值编造结论。
competitors章sections可用slot:new_entries写新入场信号；strategy章写产品方向、定位假设、进入条件；其余章节写具体解释而非重复表格。
价格带、评分分布与品牌集中度仅统计用户所选ASIN范围，按核实父体去重、取用户首个代表。品牌销量区分家族/代表变体及统计周期，缺失不得补零；不使用类目分桶或全类目品牌排名替代。其他类目结构另标明范围。
可选family_panel用于程序计算同口径样本总量、收入、品牌份额、CR5与固定家族月趋势（不能由模型心算）。数组每项：
{"asin_ref":"代表ASIN标量引用","parent_ref":"父体标量引用","brand_ref":"品牌标量引用","price_ref":"报价标量引用（可省略）","sales_ref":"家族近30天销量引用（可省略）","revenue_ref":"家族近30天收入引用（可省略，不能用当前价乘销量）","period_ref":"来源明确写近30天/30d的期间字段引用","scope_ref":"来源明确写parent/family/父体/家族的范围字段引用","monthly":[{"date_ref":"真实月份引用","sales_ref":"该家族该月销量引用","revenue_ref":"该月收入引用，可省略"}]}。
仅纳入本次已选样本及已证实父体；每家族一行。scope_ref/period_ref必须是来源真实字段，没有这些字段时省略family_panel，不可引用描述无关的字段。不同工具、期间、币种、站点的记录不得混合聚合。
所有*_ref均必须是有效成功来源引用。旧报告没有此结构时仍可编译，但不凭空补出聚合数字。
'''


def empty_cell():
    return {'value': None, 'refs': [], 'unit': ''}


def cell(value, refs=(), unit=''):
    return {'value': value, 'refs': list(dict.fromkeys(refs)), 'unit': unit}


def family_caption(rows):
    unknown = sum(not row['parent']['value'] for row in rows)
    return f'{len(rows)}个去重家族 · 可搜索明细' if not unknown else f'{len(rows)}组样本 · 可搜索明细（含{unknown}组父体未核实ASIN）'


def months_between(start, end):
    year, month = map(int, start.split('-'))
    values = []
    while f'{year:04d}-{month:02d}' <= end:
        values.append(f'{year:04d}-{month:02d}')
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return values


def compile_family_panel(config, result, draft):
    """Aggregate only a verified, homogeneous parent-family panel, never ASIN counts."""
    from app.joint_research import evidence_ref
    from app.joint_research_report import scalar_number, date_label
    records = draft.get('family_panel') or []
    if not isinstance(records, list): report_error('report.family_panel', '家族面板应为数组。')
    calls = result['calls']
    selected = set(result.get('selected_asins', []))
    periods = months_between(config['start_month'], config['end_month'])
    families, signature, monthly_signature = {}, None, None
    def read(record, key, path, required=False):
        ref = record.get(key)
        if not ref:
            if required: report_error(path+'.'+key, '家族面板缺少必要来源引用。')
            return None, []
        return evidence_ref(calls, ref), [ref]
    def number(record, key, path):
        value, refs = read(record, key, path)
        from app.joint_research_report import chart_number
        parsed = chart_number(value, '美元' if key in ('revenue_ref', 'price_ref') else '件')
        missing = value is None or isinstance(value, str) and value.strip().lower() in ('', 'n/a', 'na', 'null', 'none', '--', '-', '暂无', '未提供')
        if not missing and (parsed is None or parsed < 0):
            report_error(path+'.'+key, '家族销量、收入与价格必须是非负数或缺失。')
        return cell(parsed, refs)
    for i, record in enumerate(records[:100]):
        path = f'report.family_panel[{i}]'
        if not isinstance(record, dict): report_error(path, '家族记录应为对象。')
        asin, ar = read(record, 'asin_ref', path, True)
        parent, pr = read(record, 'parent_ref', path, True)
        if asin not in selected: report_error(path+'.asin_ref', '家族代表必须属于本次选择的样本。')
        parent = str(parent or '')
        if not re.fullmatch(r'[A-Z0-9]{10}', parent): report_error(path+'.parent_ref', '必须提供有效父体ASIN。')
        if record['asin_ref'].rsplit('/', 1)[0] != record['parent_ref'].rsplit('/', 1)[0]:
            report_error(path+'.parent_ref', '父体关系必须来自同一商品证据。')
        if parent in families: report_error(path+'.parent_ref', '同一家族不能重复纳入聚合。')
        scope, sr = read(record, 'scope_ref', path, True)
        period, wr = read(record, 'period_ref', path, True)
        if str(scope).lower().strip() not in ('parent', 'family', '父体', '家族'):
            report_error(path+'.scope_ref', '只能聚合来源明确标记为家族或父体的销量。')
        if re.sub(r'\s+', '', str(period)).lower() not in ('近30天', '最近30天', '30d', 'last30days', 'past30days', '30days'):
            report_error(path+'.period_ref', '近期面板必须是来源明确的近30天口径。')
        sales_call = next((c for c in calls if c['id'] == (record.get('sales_ref') or record['period_ref']).split('#')[0]), {})
        period_call = next((c for c in calls if c['id'] == record['period_ref'].split('#')[0]), {})
        scope_call = next((c for c in calls if c['id'] == record['scope_ref'].split('#')[0]), {})
        if sales_call.get('id') not in (period_call.get('id'),) or sales_call.get('id') != scope_call.get('id'):
            report_error(path, '销量、期间与父体口径必须绑定同一次来源响应。')
        args = sales_call.get('arguments', {})
        current = (sales_call.get('provider'), sales_call.get('tool'), args.get('marketplace') or args.get('country'), sales_call.get('created_at', '')[:10])
        if signature is not None and current != signature:
            report_error(path, '家族面板不能混合不同来源工具、站点或采集日期。')
        signature = current
        for key in ('revenue_ref',):
            if record.get(key) and record[key].split('#')[0] != sales_call['id']:
                report_error(path+'.'+key, '家族近期收入必须和销量绑定相同来源、期间与口径。')
        for key in ('sales_ref', 'revenue_ref'):
            if record.get(key) and record[key].rsplit('/', 1)[0] != record['parent_ref'].rsplit('/', 1)[0]:
                report_error(path+'.'+key, '家族近期指标必须来自已核实父体所在的同一商品记录。')
        brand, br = read(record, 'brand_ref', path)
        monthly = {}
        points = record.get('monthly') or []
        if not isinstance(points, list): report_error(path+'.monthly', '家族月度数据应为数组。')
        for mi, item in enumerate(points[:120]):
            mp = path+f'.monthly[{mi}]'
            if not isinstance(item, dict): report_error(mp, '月度记录应为对象。')
            date, dr = read(item, 'date_ref', mp, True)
            parsed = date_label(date)
            if not parsed: report_error(mp+'.date_ref', '月份必须引用有效来源日期。')
            month = parsed[1]
            if month not in periods: continue
            if month in monthly: report_error(mp, '同一家族同一月份不能重复。')
            mc = next((c for c in calls if c['id'] == item['date_ref'].split('#')[0]), {})
            ma = mc.get('arguments', {})
            # A child history must not silently become a parent-family history.
            if str(ma.get('asin', '')).upper() != parent:
                report_error(mp, '家族月趋势必须来自对该父体ASIN的历史查询。')
            ms = (mc.get('provider'), mc.get('tool'), ma.get('marketplace') or ma.get('country'))
            if monthly_signature is not None and monthly_signature != ms:
                report_error(mp, '月度面板不能混合不同来源工具或站点。')
            monthly_signature = ms
            for key in ('sales_ref', 'revenue_ref'):
                if item.get(key) and item[key].rsplit('/', 1)[0] != item['date_ref'].rsplit('/', 1)[0]:
                    report_error(mp+'.'+key, '月度数值与月份必须引用同一来源记录。')
            monthly[month] = {'sales': number(item, 'sales_ref', mp), 'revenue': number(item, 'revenue_ref', mp), 'refs': dr}
        families[parent] = {'asin': cell(asin, ar), 'parent': cell(parent, pr), 'brand': cell(brand, br),
            'price': number(record, 'price_ref', path), 'sales': number(record, 'sales_ref', path),
            'revenue': number(record, 'revenue_ref', path), 'monthly': monthly, 'refs': sr+wr,
            'provider': sales_call.get('provider')}
    return list(families.values()), periods


def bind_template(report, config, result, draft):
    """Keep fixed slots even when older drafts or incomplete evidence are used."""
    tables = []
    for spec in TABLES:
        slot, chapter, title = spec[:3]
        columns = [{'key': k, 'label': label} for k, label in spec[3:]]
        matches = [t for t in report['tables'] if t.get('slot') == slot]
        # Older drafts can supply exact canonical columns without a slot.
        if not matches:
            matches = [t for t in report['tables'] if t['chapter'] == chapter and {c['key'] for c in columns} <= {c['key'] for c in t['columns']}]
        rows = [{c['key']: row.get(c['key'], empty_cell()) for c in columns} for t in matches for row in t['rows']]
        tables.append({'slot': slot, 'chapter': chapter, 'title': title, 'columns': columns, 'rows': rows,
            'note': '\n'.join(t['note'] for t in matches if t['note']), 'missing': not rows})
    metrics = []
    for slot, label, unit in METRICS:
        found = next((h for h in report['highlights'] if h.get('slot') == slot), None)
        if found and found['value'] is not None:
            from app.joint_research_report import chart_number
            found = {**found, 'value': chart_number(found['value'], unit)}
            if found['value'] is None: report_error('report.highlights.'+slot, '固定核心指标必须引用数值。')
            if slot in ('recent_sales', 'recent_revenue', 'cr5') and (not re.search('样本|家族|sample|famil', found['scope'], re.I) or re.search('单.?ASIN|单.?商品', found['scope'], re.I)):
                report_error('report.highlights.'+slot, '样本聚合指标不能使用单ASIN或未说明样本范围的数据。')
            if slot == 'cr5' and not 0 <= found['value'] <= 100: report_error('report.highlights.cr5', '前五家族销量占比应为百分数。')
        metrics.append({**(found or empty_cell()), 'slot': slot, 'label': label, 'unit': unit,
            'period': found['period'] if found else '近30天' if slot != 'keyword_yoy' else '研究期与前一等长期间',
            'scope': found['scope'] if found else '尚未取得同口径聚合证据'})
    demand_table = next(t for t in tables if t['slot'] == 'keyword_demand')
    from app.joint_research_report import scalar_number
    months = months_between(config['start_month'], config['end_month'])
    if len(months) == 12 and metrics[2]['value'] is None:
        preferred = [config['topic'], *(config.get('keywords') or [])]
        row = next((row for keyword in preferred for row in demand_table['rows'] if str(row['keyword']['value']).casefold() == keyword.casefold()), None)
        if row:
            current, previous = scalar_number(row['current']['value']), scalar_number(row['previous']['value'])
            if current is not None and previous is not None and previous > 0:
                metrics[2].update(value=(current/previous-1)*100, refs=row['current']['refs']+row['previous']['refs'], scope=str(row['keyword']['value'])+'；研究期／前一等长期间')
    overview = []
    for slot, title, unit in VISUALS:
        index = next((i for i, c in enumerate(report['charts']) if c.get('slot') == slot), None)
        if index is None and slot != 'brand_share':
            pattern = '总样本|样本合计|家族合计|完整家族面板' if slot == 'sales_history' else '搜索|关键词'
            index = next((i for i, c in enumerate(report['charts']) if c['kind'] == 'line' and c['unit'] == unit and re.search(pattern, c['title'])), None)
        if index is not None:
            chart = report['charts'][index]
            if chart['unit'] != unit: report_error('report.charts.'+slot, '固定图表与来源单位不一致，不能替换口径。')
            if slot == 'brand_share':
                values = [p['value'] for s in chart['series'] for p in s['points'] if p['value'] is not None]
                if len(chart['series']) != 1 or any(v < 0 or v > 100 for v in values) or sum(values) > 100.5:
                    report_error('report.charts.brand_share', '品牌份额必须为同一销量样本的单组百分比，合计不能超过百分之百。')
        overview.append({'slot': slot, 'title': title, 'unit': unit, 'index': index})
    # Canonical source tables also feed visuals, so a model cannot supply a full
    # monthly table while accidentally omitting its chart.
    monthly_table = next(t for t in tables if t['slot'] == 'monthly_sales')
    if overview[0]['index'] is None and monthly_table['rows']:
        series = []
        for key, name in (('sales', '当月有数据家族合计'), ('fixed_sales', '固定完整家族')):
            points = []
            for row in monthly_table['rows']:
                from app.joint_research_report import date_label
                parsed = date_label(row['month']['value'])
                if not parsed or parsed[1] not in months: continue
                points.append({'label': parsed[1], 'value': scalar_number(row[key]['value']), 'ref': ', '.join(row[key]['refs'])})
            if points: series.append({'name': name, 'points': sorted(points, key=lambda p: p['label'])})
        if any(p['value'] is not None for s in series for p in s['points']):
            report['charts'].append({'slot': 'sales_history', 'chapter': 'sales', 'title': VISUALS[0][1], 'unit': '件', 'kind': 'line', 'note': monthly_table['note'], 'series': series})
            overview[0]['index'] = len(report['charts'])-1
    panel, periods = compile_family_panel(config, result, draft)
    if panel:
        available = [f for f in panel if f['sales']['value'] is not None]
        total = sum(f['sales']['value'] for f in available)
        refs = [ref for f in available for ref in f['sales']['refs']+f['refs']]
        if available:
            metrics[0].update(value=total, refs=refs, scope=f'{len(available)}个已核实家族；同一来源近30天')
            metrics[3].update(value=sum(sorted((f['sales']['value'] for f in available), reverse=True)[:5])/total*100 if total else None,
                refs=refs, scope=f'同一销量样本，前5家族／{len(available)}家族')
            brands = defaultdict(float)
            for f in available: brands[str(f['brand']['value'] or '未提供品牌')] += f['sales']['value']
            if total:
                report['charts'].append({'slot': 'brand_share', 'chapter': 'demand', 'title': VISUALS[2][1], 'unit': '%', 'kind': 'bar',
                    'note': f'{len(available)}个已核实家族的近30天销量；未纳入无销量证据家族，不代表全市场。',
                    'series': [{'name': '样本销量份额', 'points': [{'label': brand, 'value': value/total*100, 'ref': ', '.join(refs)} for brand, value in sorted(brands.items(), key=lambda x: -x[1])]}]})
                overview[2]['index'] = len(report['charts'])-1
        revenue_families = [f for f in panel if f['revenue']['value'] is not None]
        if revenue_families:
            metrics[1].update(value=sum(f['revenue']['value'] for f in revenue_families),
                refs=[ref for f in revenue_families for ref in f['revenue']['refs']+f['refs']], scope=f'{len(revenue_families)}个家族的来源收入，未按当前价推算')
        complete = [f for f in panel if all(f['monthly'].get(m, {}).get('sales', {}).get('value') is not None for m in periods)]
        month_rows, total_points, fixed_points = [], [], []
        for month in periods:
            observed = [f['monthly'][month] for f in panel if month in f['monthly'] and f['monthly'][month]['sales']['value'] is not None]
            revenue = [f['monthly'][month]['revenue'] for f in panel if month in f['monthly'] and f['monthly'][month]['revenue']['value'] is not None]
            month_refs = [ref for p in observed for ref in p['sales']['refs']+p['refs']]
            value = sum(p['sales']['value'] for p in observed) if observed else None
            fixed_refs = [ref for f in complete for ref in f['monthly'][month]['sales']['refs']]
            fixed = sum(f['monthly'][month]['sales']['value'] for f in complete) if complete else None
            month_rows.append({'month': cell(month, month_refs), 'sales': cell(value, month_refs),
                'revenue': cell(sum(r['value'] for r in revenue) if revenue else None, [ref for r in revenue for ref in r['refs']]),
                'families': cell(len(observed) if observed else None, month_refs), 'fixed_sales': cell(fixed, fixed_refs)})
            total_points.append({'label': month, 'value': value, 'ref': ', '.join(month_refs)})
            fixed_points.append({'label': month, 'value': fixed, 'ref': ', '.join(fixed_refs)})
        if any(p['value'] is not None for p in total_points):
            table = next(t for t in tables if t['slot'] == 'monthly_sales')
            table.update(rows=month_rows, missing=False, note=f'固定完整面板{len(complete)}个家族；可变覆盖样本不等于市场增长；缺失不补零。收入覆盖可能不同。')
            report['charts'].append({'slot': 'sales_history', 'chapter': 'sales', 'title': VISUALS[0][1], 'unit': '件', 'kind': 'line', 'note': table['note'],
                'series': [{'name': '当月有数据家族合计', 'points': total_points}, {'name': f'固定{len(complete)}家族' if complete else '无完整家族面板', 'points': fixed_points}]})
            overview[0]['index'] = len(report['charts'])-1
    from app.joint_report_data import bind_saved_data
    bind_saved_data(report, config, result, tables, overview, metrics, panel)
    source_table = next(t for t in tables if t['slot'] == 'sources')
    source_table.update(rows=[{'content': cell(' · '.join(str(s.get(k) or '') for k in ('id','provider','tool','status','created_at'))),
        'file': cell('research_data.json → calls/'+s['id'])} for s in report['sources']], missing=not report['sources'])
    family_rows = []
    if panel:
        family_rows = [{**{k:f[k] for k in ('brand','asin','parent','price')},
            'sales': f['sales'] if f['provider'] == 'xiyou' else empty_cell(),
            'months': cell(sum(m['sales']['value'] is not None for m in f['monthly'].values()), [ref for m in f['monthly'].values() for ref in m['sales']['refs']])} for f in panel]
    seen = {f['parent']['value'] for f in family_rows}
    for p in report['products']:
        group = p.get('parent_asin') or p['asin']
        if group in seen: continue
        seen.add(group)
        refs = p.get('refs') or {}
        family_rows.append({k:cell(p.get(source), [refs[source]] if refs.get(source) else []) for k,source in (('brand','brand'),('asin','asin'),('parent','parent_asin'),('price','price'))} | {'sales':empty_cell(), 'months':empty_cell()})
    report.update(profile=PROFILE, template_tables=tables, template_metrics=metrics, template_overview=overview, family_panel=panel, template_families=family_rows)
    for part in report['chapters']:
        part['charts'] = [i for i,c in enumerate(report['charts']) if c.get('chapter') == part['id']]


def svg_chart(chart):
    """Offline SVG; native per-point hover titles remain available without JS."""
    esc = lambda x: html.escape(str(x), quote=True)
    colors = ('#5eead4', '#a5b4fc', '#fbbf24', '#f472b6')
    series = chart['series']
    if chart.get('kind') == 'horizontal_bar':
        labels = list(dict.fromkeys(p['label'] for s in series for p in s['points']))
        values = [p['value'] for s in series for p in s['points'] if type(p.get('value')) in (int, float)]
        maximum = max(values, default=0) or 1
        stride = 24 + 18 * len(series)
        height = 20 + stride * len(labels)
        parts = [f'<svg class="horizontal-svg" viewBox="0 0 620 {height}" role="img" aria-label="{esc(chart["title"])}"><title>{esc(chart["title"])}</title>']
        for i, label in enumerate(labels):
            short = re.sub(r'([A-Z0-9]{10})', lambda m: '…'+m[0][-4:], label)
            yy = 22 + i * stride
            parts.append(f'<text x="0" y="{yy+12}">{esc(short[:23])}<title>{esc(label)}</title></text>')
            for si, s in enumerate(series):
                point = next((p for p in s['points'] if p['label'] == label), None)
                if not point or type(point.get('value')) not in (int, float):
                    parts.append(f'<text x="525" y="{yy+si*18+12}">未取得</text>')
                    continue
                value = point['value']
                width = max(0, value) / maximum * 330
                ybar = yy + si * 18
                tooltip = esc(f"{label} · {s['name']}：{value:,.2f} {chart['unit']}\n来源：{point.get('ref', '')}")
                parts.append(f'<rect x="180" y="{ybar}" width="330" height="12" rx="3" fill="#1b2d43"/>')
                parts.append(f'<rect x="180" y="{ybar}" width="{width}" height="12" rx="3" fill="{colors[si%len(colors)]}" tabindex="0"><title>{tooltip}</title></rect>')
                parts.append(f'<text x="525" y="{ybar+12}">{value:,.2f}'.rstrip('0').rstrip('.')+'</text>')
        return ''.join(parts)+'</svg>'
    if chart.get('slot') == 'brand_share':
        points = series[0]['points'] if series else []
        return '<div class="brand-bars">'+''.join(
            '<div class="brand-row" title="'+esc(f"{p['label']}：{p['value']:.2f}%\n{p.get('ref', '')}")+'"><span>'+esc(p['label'])+'</span><div class="brand-track"><i style="width:'+str(max(0, min(100, p['value'])))+'%"></i></div><b>'+f"{p['value']:.1f}%"+'</b></div>'
            for p in points if isinstance(p.get('value'), (int, float)))+'</div>'
    labels = list(dict.fromkeys(p['label'] for s in series for p in s['points']))
    values = [p['value'] for s in series for p in s['points'] if isinstance(p.get('value'), (int, float))]
    if not values: return '<p class="chart-missing">未取得可绘制的来源数值；缺失不视为零。</p>'
    width, height, left, top, bottom = 1100, 330, 78, 25, 270
    low, high = min(0, min(values)), max(1, max(values))
    plot = width-left-25
    x = lambda label: left + (labels.index(label)+.5)*plot/max(1, len(labels))
    y = lambda value: bottom-(value-low)/(high-low)*(bottom-top)
    parts = [f'<svg class="trend-svg" viewBox="0 0 {width} {height}" role="img" aria-label="{esc(chart["title"])}"><title>{esc(chart["title"])}</title>']
    for i in range(5):
        value = low+(high-low)*i/4
        yy = y(value)
        parts.append(f'<line x1="{left}" x2="{width-25}" y1="{yy}" y2="{yy}" stroke="#26394f"/><text x="{left-12}" y="{yy+4}" text-anchor="end">{value:,.0f}</text>')
    every = max(1, (len(labels)+11)//12)
    for i, label in enumerate(labels):
        if i % every == 0: parts.append(f'<text x="{x(label)}" y="300" text-anchor="middle">{esc(label[:18])}</text>')
    for si, s in enumerate(series):
        color = colors[si % len(colors)]
        segments, hits = [], []
        for p in s['points']:
            value = p.get('value')
            if value is None:
                if segments: parts.append(f'<path d="{" ".join(segments)}" fill="none" stroke="{color}" stroke-width="2.5"/>'); segments = []
                continue
            xx, yy = x(p['label']), y(value)
            tooltip = esc(f"{p['label']} · {s['name']}：{value:,.2f} {chart['unit']}"+
                          (f"\n家族覆盖：{p['coverage']}" if p.get('coverage') else '')+f"\n来源：{p.get('ref', '')}")
            if chart.get('kind') == 'bar':
                bar_width = max(2, plot/max(1,len(labels))/(len(series)+1))
                hits.append(f'<rect x="{xx+bar_width*(si-len(series)/2)}" y="{min(yy,y(0))}" width="{max(1,bar_width-2)}" height="{max(1,abs(y(0)-yy))}" fill="{color}"><title>{tooltip}</title></rect>')
            else:
                segments.append(f'{"L" if segments else "M"}{xx:.2f},{yy:.2f}')
                hits.append(f'<circle cx="{xx}" cy="{yy}" r="5" fill="{color}" tabindex="0"><title>{tooltip}</title></circle>')
        if segments: parts.append(f'<path d="{" ".join(segments)}" fill="none" stroke="{color}" stroke-width="2.5"/>')
        parts.extend(hits)
    # A shared hover region shows every series at this label, including points
    # that overlap exactly (e.g. fixed panel == observed sample in one month).
    for label in labels:
        details = [label]
        for s in series:
            point = next((p for p in s['points'] if p['label'] == label), None)
            if point:
                value = '未取得' if point['value'] is None else f"{point['value']:,.2f} {chart['unit']}"
                details.append(f"{s['name']}：{value}"+
                               (f"\n家族覆盖：{point['coverage']}" if point.get('coverage') else '')+f"\n来源：{point.get('ref', '')}")
        tooltip = esc('\n'.join(details))
        parts.append(f'<rect class="chart-hit" x="{x(label)-plot/max(1,len(labels))/2}" y="{top}" width="{plot/max(1,len(labels))}" height="{bottom-top}" fill="transparent" tabindex="0" aria-label="{tooltip}"><title>{tooltip}</title></rect>')
    return ''.join(parts)+'</svg>'
