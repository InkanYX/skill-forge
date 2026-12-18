"""Evidence-linked summaries of saved snapshots; never invokes a provider."""
import math
import re
from datetime import datetime, timezone

SECTIONS = {'overview': '市场概况', 'history': '需求趋势', 'distribution': '价格与门槛',
            'products': '商品竞争', 'brands': '品牌格局'}


def obj(value):
    return value if isinstance(value, dict) else {}


def rows(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def number(value):
    if value is None or isinstance(value, bool) or value == '': return None
    try: result = float(value)
    except (ValueError, TypeError): return None
    return result if math.isfinite(result) else None


def fmt(value, percent=False):
    n = number(value)
    if n is None: return '未提供'
    return f'{n * 100:,.1f}%' if percent else f'{n:,.2f}'.rstrip('0').rstrip('.')


def month_key(value):
    text = re.sub(r'[^0-9]', '', str(value or ''))
    if len(text) < 6 or not 1 <= int(text[4:6]) <= 12: return ''
    return text[:6]


def build_market_report(study, queries, provider, category_id, month=''):
    requested = month_key(month)
    chosen, sources, warnings = {}, [], []
    for q in sorted(queries, key=lambda x: (x['created_at'], x['id']), reverse=True):
        if q['status'] != 'succeeded' or q['provider'] != provider: continue
        args, result = obj(q['arguments']), obj(q['result'])
        data = obj(result.get('data')) if isinstance(result.get('data'), dict) else result
        section = q['section']
        if provider == 'xiyou':
            if section != 'search' or month_key(obj(args.get('cycleFilter')).get('startDate')) != requested: continue
            item = next((x for x in rows(data.get('list')) if str(x.get('categoryId', '')) == category_id), None)
            if item is None: continue
            section, data = 'overview', item
        else:
            if section not in SECTIONS or str(args.get('categoryId', '')) != category_id: continue
            if section != 'history' and month_key(args.get('currentMonth') or args.get('dataMonth')) != requested: continue
            actual = month_key(data.get('dataMonth') or data.get('currentMonth'))
            if section != 'history' and requested and actual and actual != requested:
                warnings.append(f'记录 {q["id"]} 实际返回月份 {actual} 与请求月份 {requested} 不同，未用于本报告。')
                continue
        if section in chosen: continue
        chosen[section] = (q, data)
        sources.append({'id': q['id'], 'section': section, 'provider': provider, 'tool': q['tool'],
                        'arguments': args, 'captured_at': q['updated_at'], 'reused_from': q.get('reused_from'),
                        'data_month': data.get('dataMonth') or data.get('currentMonth') or (month if provider == 'xiyou' else None),
                        'period_start': data.get('periodStart'), 'period_end': data.get('periodEnd'),
                        'window': '近24个月' if section == 'history' else '指定自然月' if requested else '来源最新可用窗口',
                        'sample_count': args.get('sampleCount') or args.get('topN'), 'currency': data.get('currency')})

    blocks = {key: {'id': key, 'title': title, 'observations': [], 'source_ids': [], 'available': False}
              for key, title in SECTIONS.items()}

    def add(section, text, source):
        block = blocks[section]
        block['observations'].append(text)
        block['available'] = True
        if source not in block['source_ids']: block['source_ids'].append(source)

    if 'overview' in chosen:
        q, d = chosen['overview']
        fields = [('样本商品数', 'productCount'), ('统计销量', 'totalSales'), ('统计销售额', 'totalRevenue'),
                  ('平均价格', 'avgPrice'), ('平均评分', 'avgRating')]
        if provider == 'xiyou':
            fields = [('月销量', 'sales'), ('月销售额', 'salesRevenue'), ('活跃父 ASIN', 'activePrimaryAsinCount')]
        for title, key in fields:
            value = obj(d.get(key)).get('value') if isinstance(d.get(key), dict) else d.get(key)
            if number(value) is not None: add('overview', f'{title}：{fmt(value)}。', q['id'])
        for key, title in [('competition', '头部商品销量集中度'), ('brandConcentration', '头部品牌集中度'), ('newSalesRatio', '新品销量占比')]:
            if number(d.get(key)) is not None: add('overview', f'{title}：{fmt(d[key], True)}。', q['id'])

    trend_source = chosen.get('history') or (chosen.get('overview') if provider == 'xiyou' else None)
    if trend_source:
        q, d = trend_source
        points = rows(obj(d.get('salesTrend')).get('trends')) if provider == 'xiyou' else rows(d.get('monthlyList'))
        series = {}
        for p in points:
            key = month_key(p.get('localDate') or p.get('month') or p.get('dataMonth') or p.get('yearMonth'))
            value = p.get('totalSales', p.get('sales'))
            if isinstance(value, dict): value = value.get('value')
            value = number(value)
            if key and value is not None and value >= 0: series[key] = value
        ordered = sorted(series.items())
        if ordered:
            latest, value = ordered[-1]
            add('history', f'已保存 {len(ordered)} 个月份的销量数据；最后一个月 {latest}，销量 {fmt(value)}。不将缺失月份视为零销量。', q['id'])
            if len(ordered) > 1:
                previous, base = ordered[-2]
                contiguous = int(latest[:4])*12+int(latest[4:]) == int(previous[:4])*12+int(previous[4:])+1
                if contiguous and base > 0:
                    add('history', f'{latest} 相比 {previous} 的销量变化为 {fmt((value-base)/base, True)}；仅描述这两个月，不能据此预测增长或判定季节性。', q['id'])

    for section in ('products', 'brands'):
        if section not in chosen: continue
        q, d = chosen[section]
        items = rows(d.get('items'))
        if items:
            add(section, f'已保存来源排名中的 {len(items)} 个{"品牌" if section == "brands" else "商品"}；不代表完整竞争名单。', q['id'])
            lead = items[0]
            name = str(lead.get('brand') if section == 'brands' else lead.get('title') or lead.get('asin') or '未命名')
            details = [f'{title} {fmt(lead[key], percent)}' for key, title, percent in
                       [('sales', '销量', False), ('salesShare', '销量份额', True), ('reviews', '评分人数', False)]
                       if number(lead.get(key)) is not None]
            add(section, f'来源榜单首位：{name}。' + '；'.join(details) + ('。' if details else ''), q['id'])

    if 'distribution' in chosen:
        q, d = chosen['distribution']
        for metric in rows(d.get('metrics')):
            buckets = rows(metric.get('buckets'))
            eligible = [b for b in buckets if number(b.get('salesShare')) is not None]
            if not eligible: continue
            lead = max(eligible, key=lambda b: number(b['salesShare']))
            title = {'price': '价格带', 'ratingValue': '评分区间', 'ratingsCount': '评分人数区间', 'shelfTime': '上架时长区间'}.get(metric.get('metric'))
            if title:
                add('distribution', f'当前分桶样本中销量份额最高的{title}为 {lead.get("label") or lead.get("key") or "未命名"}，占 {fmt(lead["salesShare"], True)}。这是样本分布，不构成利润或进入机会的保证。', q['id'])

    missing = [{'section': key, 'title': block['title'], 'reason': '当前来源、类目和统计范围内缺少可分析的成功数据。'}
               for key, block in blocks.items() if not block['available']]
    return {'title': study['title'] + ' · 调研报告', 'generated_at': datetime.now(timezone.utc).isoformat(),
            'scope': {'marketplace': study['marketplace'], 'provider': provider, 'category_id': category_id, 'month': month},
            'sections': list(blocks.values()), 'sources': sources, 'missing': missing, 'warnings': list(dict.fromkeys(warnings)),
            'questions': ['需求：需补充哪些目标人群、使用场景与购买痛点的证据？类目销量不能代替用户需求调研。',
                          '竞争：头部商品和品牌的差异化来自功能、价格、评价还是投放？当前数据不能证明因果。',
                          '价格：结合采购、物流、税费和广告成本后，目标价格带是否仍有利润？',
                          '验证：用产品资料、评论正负反馈和小规模测试核实定位，再决定卖点与素材方向。'],
            'notes': study.get('notes', ''),
            'limitations': '仅整理已保存快照，未新增 MCP 查询；第三方估算与样本不等于官方全量。各模块可能统计窗口不同，请逐项核对来源，不混算不同窗口。用户笔记不作为已验证事实。'}
