"""Selected-family study-period totals and explicit historical coverage. No I/O."""
from app.joint_report_data import months


def bind(report, config, result, tables, metrics, index, panel=()):
    periods = months(config['start_month'], config['end_month'])
    parents = {v['parent'] for v in index['identities'].values()}
    parents.update(f['parent']['value'] for f in panel)
    verified = set(index['identities']) | {f['asin']['value'] for f in panel}
    unknown = len(set(result.get('selected_asins', [])) - verified)
    table = next(t for t in tables if t['slot'] == 'monthly_sales')
    period = config['start_month']+'—'+config['end_month']
    for metric, field, title in zip(metrics[:2], ('sales', 'revenue'), ('总销量', '总销售额')):
        row_refs = {ref for row in table['rows'] for ref in row[field]['refs']}
        source_metric = 'parentSales' if field == 'sales' else 'parentSalesAmount'
        cells = {(p['parent'], p['month']): {'value': p['value'], 'refs': [p['ref']]}
                 for p in index['monthly'] if p['metric'] == source_metric and p['month'] in periods and p['ref'] in row_refs}
        for family in panel:
            for month, point in family['monthly'].items():
                value = point[field]
                if month in periods and value['value'] is not None and row_refs.intersection(value['refs']):
                    cells.setdefault((family['parent']['value'], month), value)
        values = list(cells.values())
        refs = list(dict.fromkeys(ref for cell in values for ref in cell['refs']))
        # Count actual family/month cells, not just populated months. Revenue
        # references reflect the same-call source guard in monthly aggregation.
        count = len(cells)
        expected = len(parents)*len(periods)
        complete = expected > 0 and count == expected and not unknown
        scope = f'所选样本按父体去重，共{len(parents)}个已核实家族；{len({m for _, m in cells})}/{len(periods)}个月有值，已覆盖{count}/{expected}个家族月份'
        if unknown: scope += f'；另{unknown}个样本父体待核实'
        scope += '；缺失不补零，不按当前价格推算销售额'
        metric.update(value=sum(v['value'] for v in values) if values else None,
                      refs=refs, period=period, scope=scope,
                      label='所选家族'+title+('' if complete else '（已获取部分）'),
                      coverage={'covered': count, 'expected': expected, 'complete': complete})
    queried = {s['asin'] for s in index['history_status']}
    missing = []
    for parent in sorted(parents):
        members = {parent, *(a for a, v in index['identities'].items() if v['parent'] == parent)}
        observed = sorted({m for s in index['history_status'] if s['asin'] in members for m in s['months']})
        usable = sorted({p['month'] for p in index['monthly'] if p['parent'] == parent and p['metric'] == 'parentSales' and p['month'] in periods})
        usable = sorted(set(usable) | {m for f in panel if f['parent']['value'] == parent for m, p in f['monthly'].items() if m in periods and p['sales']['value'] is not None})
        gaps = sorted(set(periods)-set(usable))
        if gaps:
            reason = ('尚未取得成功的家族历史响应' if not queried & members else
                      '来源有历史，但父体变更等口径尚未核实，未合并到当前家族' if set(observed)-set(usable) else
                      '来源未返回这些月份；不代表销量为零')
            missing.append({'parent': parent, 'source_months': observed, 'usable_months': usable, 'missing_months': gaps, 'reason': reason})
    report['family_history_gaps'] = missing
    changed = sum(bool(set(g['source_months'])-set(g['usable_months'])) for g in missing)
    notice = f'研究期请求为{period}，共{len(periods)}个月；{len(missing)}/{len(parents)}个家族仍有历史缺口。'
    if changed: notice += f'其中{changed}个家族已有原始历史，因父体口径变化未直接合计，原始值保留在历史复核明细。'
    notice += '继续联合调研会在既有费用确认和重试上限内补查失败、空结果及不完整历史；来源仍不提供的月份无法保证补齐。'
    report['family_history_notice'] = notice
    table['note'] += ' '+notice
