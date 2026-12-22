"""Field-level reuse and conservative batching; no provider I/O or price guesses."""
import json
import math
from copy import deepcopy


def product_gaps(config, result, targets):
    from app.joint_report_data import records, number
    fields = {a: set() for a in targets}
    parents = {a: set() for a in targets}
    for call in result.get('calls', []):
        args, raw = call.get('arguments') or {}, call.get('response')
        if (call.get('status') != 'succeeded' or not isinstance(raw, dict)
                or raw.get('_tool_error') or raw.get('error') or raw.get('success') is False
                or (args.get('marketplace') or args.get('country')) != config['marketplace']
                or call.get('tool') not in ('asin_list', 'asin_detail', 'get_asin_info', 'get_asin_variations')):
            continue
        for row, _ in records(raw):
            asin = row.get('asin') or row.get('inputAsin')
            if asin not in fields: continue
            parent = row.get('parentAsin') or row.get('parent_asin') or row.get('parentASIN')
            if isinstance(parent, str) and len(parent) == 10:
                parents[asin].add(parent)
                fields[asin].add('parent')
            for field in ('brand', 'title'):
                if isinstance(row.get(field), str) and row[field].strip(): fields[asin].add(field)
            for field in ('price', 'rating', 'reviewCount'):
                if number(row.get(field)) is not None: fields[asin].add(field)
            # A variant snapshot or natural-month history cannot satisfy a
            # parent-family rolling-window snapshot, even if it has a number.
            scope = str(row.get('monthlySalesScope') or row.get('salesScope') or '').casefold()
            period = row.get('dataMode') or raw.get('dataMode')
            if (call.get('collection_round', 0) == result.get('collection_round', 0)
                    and period in ('NEAR_30_DAYS', 'LAST_30_DAYS') and scope in ('parent', 'family', 'parent_asin', 'parent_family')):
                if number(row.get('monthlySales')) is not None: fields[asin].add('parent_recent_sales')
    required = {'parent', 'brand', 'title', 'price', 'rating', 'reviewCount', 'parent_recent_sales'}
    return {a: sorted((required - fields[a]) | ({'parent_conflict'} if len(parents[a]) > 1 else set())) for a in targets}


def refine_model_call(config, result, provider, tool, arguments, schema):
    """Apply the same reuse/batch rules to the fallback model's proposals."""
    args = deepcopy(arguments)
    reason = None
    if tool in ('asin_detail', 'get_asin_info') and isinstance(args.get('asins'), list):
        gaps = product_gaps(config, result, args['asins'])
        attempted = {a for c in result.get('calls', []) if c.get('provider') == provider and c.get('tool') == tool
            and c.get('collection_round', 0) == result.get('collection_round', 0)
            for a in c.get('arguments', {}).get('asins', [])}
        args['asins'] = [a for a in args['asins'] if gaps[a] and a not in attempted]
        if not args['asins']: reason = '商品字段已有合格证据，或该来源本轮已查询，未重复提交。'
    if tool == 'asin_sales_trend' and any(c.get('tool') == tool and c.get('provider') == provider
            and c.get('collection_round', 0) == result.get('collection_round', 0)
            and c.get('arguments', {}).get('asin') == args.get('asin') for c in result.get('calls', [])):
        reason = '该商品历史本轮已查询；缺项仅通过受限补查入口处理，不扩大窗口或更换参数重复扣费。'
    args, batch = batch_arguments(provider, tool, args, schema, result)
    return args, batch, reason


def narrow_history(config, result, call, schema):
    """One bounded retry, narrowed only through supported live input fields."""
    from app.joint_report_data import evidence_index, months
    args = deepcopy(call.get('arguments') or {})
    props = schema.get('properties') or {}
    if not {'metrics', 'monthRange'} <= props.keys(): return None
    window = args.get('monthRange') or {}
    start = max(config['start_month'], str(window.get('startDate', ''))[:7])
    end = min(config['end_month'], str(window.get('endDate', ''))[:7])
    if not start or not end or start > end: return None
    index = evidence_index(config, result)
    asin = args.get('asin')
    for entry in result.get('calls', []):
        if entry.get('tool') != 'asin_sales_trend' or entry.get('arguments', {}).get('asin') != asin: continue
        changes = (entry.get('response') or {}).get('parentChangeHis')
        if changes and (not isinstance(changes, list) or any(not isinstance(p, dict)
                or config['start_month'] <= str(p.get('date', ''))[:7] <= config['end_month'] for p in changes)):
            return None  # additional history cannot resolve ambiguous family identity
    parent = index['identities'].get(asin, {}).get('parent', asin)
    if parent not in {v['parent'] for v in index['identities'].values()}: return None
    requested = [m for m in args.get('metrics', []) if m in ('parentSales', 'parentSalesAmount')]
    covered = {(p['month'], p['metric']) for p in index['monthly'] if p['parent'] == parent}
    gaps = [(month, metric) for month in months(start, end) for metric in requested if (month, metric) not in covered]
    if not gaps: return None
    metrics = [m for m in requested if any(metric == m for _, metric in gaps)]
    args.update(metrics=metrics, monthRange={'startDate': min(m for m, _ in gaps), 'endDate': max(m for m, _ in gaps)})
    return {**call, 'arguments': args, 'gap_retry_plan': {
        'source_call': call['id'], 'metrics': metrics, 'months': sorted({m for m, _ in gaps}),
        'fee_note': '实时参数支持字段和月份裁剪；未承诺裁剪会降低扣费，不另发收费探测请求。'}}


def paired_history(sales, revenue, result):
    """An explicitly recorded revenue-only supplement may join its original sale.

    Unrelated or refreshed observations still cannot be spliced together.
    """
    sid, rid = sales['ref'].split('#')[0], revenue['ref'].split('#')[0]
    if sid == rid: return True
    calls = {c['id']: c for c in result.get('calls', [])}
    original, supplement = calls.get(sid, {}), calls.get(rid, {})
    plan = supplement.get('gap_retry_plan') or {}
    a, b = original.get('arguments') or {}, supplement.get('arguments') or {}
    window = b.get('monthRange') or {}
    return bool(supplement.get('gap_retry_of') == sid and plan.get('source_call') == sid
        and supplement.get('status') == 'succeeded' and original.get('status') == 'succeeded'
        and original.get('provider') == supplement.get('provider') == 'sellersprite'
        and original.get('tool') == supplement.get('tool') == 'asin_sales_trend'
        and a.get('marketplace') == b.get('marketplace') and a.get('asin') == b.get('asin')
        and b.get('metrics') == plan.get('metrics') == ['parentSalesAmount']
        and revenue['month'] == sales['month'] and revenue['parent'] == sales['parent']
        and revenue['month'] in plan.get('months', [])
        and str(window.get('startDate', ''))[:7] <= revenue['month'] <= str(window.get('endDate', ''))[:7])


def batch_arguments(provider, tool, args, schema, result):
    """Respect real maxItems; split only when comparable observed costs justify it.

    Observations stay inside this study, provider, site, tool and identical other
    parameters. Unknown costs are not extrapolated from request counts.
    """
    args = deepcopy(args)
    props = schema.get('properties') or {}
    field = next((k for k in ('asins', 'keywords') if isinstance(args.get(k), list)), None)
    if field is None: return args, None
    targets = list(dict.fromkeys(args[field]))
    definition = props.get(field) or {}
    maximum = definition.get('maxItems', len(targets))
    if type(maximum) is not int or maximum < 1: maximum = len(targets)
    limit = min(len(targets), maximum, 100)
    minimum = definition.get('minItems', 1)
    if type(minimum) is not int or minimum < 1: minimum = 1
    if limit < minimum: return args, None  # schema guard explains unsupported remainder
    # Do not leave an impossible final singleton when a tool requires pairs.
    sizes, left = [], len(targets)
    while left:
        size = min(limit, left)
        if 0 < left-size < minimum: size -= minimum-(left-size)
        if size < minimum: return args, None
        sizes.append(size)
        left -= size
    limit = sizes[0]
    def signature(arguments):
        return json.dumps({k: v for k, v in arguments.items() if k not in (field, 'user_task', 'intent_summary')}, sort_keys=True)
    observations = {}
    for call in result.get('calls', []):
        old = call.get('arguments') or {}
        if call.get('provider') != provider or call.get('tool') != tool or call.get('status') != 'succeeded': continue
        if signature(old) != signature(args) or not isinstance(old.get(field), list): continue
        raw = call.get('response') if isinstance(call.get('response'), dict) else {}
        billing = call.get('billing') or raw.get('billing') or {}
        cost = billing.get('chargedUnits') if provider == 'sellersprite' else billing.get('cost_credits', raw.get('cost_credits'))
        if type(cost) not in (int, float) or not math.isfinite(cost) or cost < 0: continue
        size = len(old[field])
        if minimum <= size <= maximum: observations.setdefault(size, []).append(float(cost))
    # A single quote or varying prices are not evidence of a tariff schedule.
    rates = {n: values[0] for n, values in observations.items() if len(set(values)) == 1}
    n = len(targets)
    default = sizes
    chosen, basis = limit, 'schema_limit_cost_unknown'
    if len(rates) >= 2 and all(size in rates and size >= minimum for size in default):
        dp = {0: (0, [])}
        for total in range(1, n+1):
            options = [(dp[total-size][0]+cost, dp[total-size][1]+[size])
                       for size, cost in rates.items() if minimum <= size <= limit and total-size in dp]
            if options: dp[total] = min(options, key=lambda p: (p[0], len(p[1]), -p[1][0]))
        if n in dp and dp[n][0] < sum(rates[size] for size in default):
            chosen, basis = dp[n][1][0], 'lower_observed_charge'
        else: basis = 'no_lower_observed_charge'
    args[field] = targets[:chosen]
    return args, {'field': field, 'targets': len(args[field]), 'pending': n-len(args[field]), 'basis': basis,
                  'notice': '仅比较同来源同工具同参数实际扣费；历史收费不保证未来价格。未知收费不按请求数推算节省。'}
