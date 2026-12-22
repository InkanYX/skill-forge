"""One bounded gap retry on explicit Continue; never replays uncertain requests."""
import hashlib
import json
import math
from datetime import datetime, timezone


def call_key(call):
    return hashlib.sha256(json.dumps([call.get('provider'), call.get('tool'), call.get('arguments', {})], sort_keys=True).encode()).hexdigest()


def empty_result(call):
    raw = call.get('response')
    if not isinstance(raw, dict): return False
    # Only known collection containers; zero-valued metrics are valid data.
    containers = {'asin_detail': ('items',), 'get_asin_info': ('items', 'entities'),
        'asin_review_list': ('reviews',), 'asin_sales_trend': ('series',),
        'get_asin_order_trends': ('series',), 'keyword_trend': ('series',),
        'get_asin_traffic': ('items', 'entities'), 'keyword_related_list': ('items',),
        'get_asin_keywords': ('items',), 'keyword_batch_info': ('items',)}
    names = containers.get(call.get('tool'), ())
    for _ in range(4):
        if raw.get('allStarsDone') is False: return False
        values = [raw[n] for n in names if n in raw]
        if values:
            def has_data(value):
                if isinstance(value, dict): return any(has_data(v) for v in value.values())
                if isinstance(value, list): return bool(value)
                return value is not None  # includes 0 and False
            return not any(has_data(v) for v in values)
        if not isinstance(raw.get('data'), dict): return False
        raw = raw['data']
    return False


def incomplete_history(call):
    """Successful is not complete: require every requested metric/month.

    Only an explicit monthRange is eligible. A real zero counts as coverage.
    Existing billing, consent and once-per-round guards still apply.
    """
    if call.get('provider') != 'sellersprite' or call.get('tool') != 'asin_sales_trend': return False
    from app.joint_report_data import months, number
    import re
    args = call.get('arguments') or {}
    window = args.get('monthRange') or {}
    start, end = str(window.get('startDate', ''))[:7], str(window.get('endDate', ''))[:7]
    if not all(re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', m) for m in (start, end)) or start > end: return False
    expected = set(months(start, end))
    series = (call.get('response') or {}).get('series')
    if not isinstance(series, dict): return False
    metrics = [m for m in args.get('metrics', []) if m in ('parentSales', 'parentSalesAmount')]
    for metric in metrics:
        values = series.get(metric)
        covered = {str(p.get('date', ''))[:7] for p in values if isinstance(p, dict) and number(p.get('value')) is not None} if isinstance(values, list) else set()
        if expected - covered: return True
    return False


def eligible(call):
    if call.get('resolution') or call.get('gap_retry_of'): return False
    diagnostic = call.get('diagnostic') or {}
    if diagnostic.get('error_type') in ('permission', 'quota', 'authentication') or diagnostic.get('http_status') in (401, 403): return False
    if diagnostic.get('rpc_code') in (-32600, -32601, -32602): return False
    # A definite 429 rejection, or a local cooldown before submission, is safe
    # to retry later. Other missing/uncertain billing is never assumed free.
    if call.get('status') == 'failed' and diagnostic.get('error_type') == 'rate_limit': return True
    raw = call.get('response') or {}
    if not isinstance(raw, dict): return False
    billing = call.get('billing') or raw.get('billing') or {}
    amount = billing.get('chargedUnits') if call.get('provider') == 'sellersprite' else billing.get('cost_credits', raw.get('cost_credits'))
    if type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0: return False
    if call.get('status') == 'succeeded': return empty_result(call) or incomplete_history(call)
    if call.get('status') != 'failed': return False
    from app.joint_source_status import source_failure
    error = source_failure(raw, call.get('tool'))
    return not error.auth and error.diagnostic.get('error_type') != 'quota'


def prepare(result):
    """Preserve round and ledger; one extra attempt per query per data round."""
    round_number = result.get('collection_round', 0)
    calls = [c for c in result.get('calls', []) if c.get('collection_round', 0) == round_number]
    latest = {call_key(c): c for c in calls}
    retried = {call_key(c) for c in calls if c.get('gap_retry_of')}
    origins = {c['gap_retry_of'] for c in calls if c.get('gap_retry_of')}
    result['gap_retry_candidates'] = [c['id'] for key, c in latest.items() if key not in retried and c['id'] not in origins and eligible(c)]
    result['gap_retry_summary'] = {'eligible': len(result['gap_retry_candidates']), 'limit_per_query': 1}


def next_retry(config, result, catalogs):
    from app.joint_research import guard_call
    candidates = set(result.get('gap_retry_candidates', []))
    round_number = result.get('collection_round', 0)
    latest = {call_key(c): c for c in result.get('calls', []) if c.get('collection_round', 0) == round_number}
    for call in result.get('calls', []):
        if call['id'] not in candidates or latest.get(call_key(call)) is not call or not eligible(call): continue
        if any(c.get('gap_retry_of') == call['id'] and c.get('collection_round', 0) == round_number for c in result.get('calls', [])): continue
        provider, tool = call.get('provider'), call.get('tool')
        if tool not in catalogs.get(provider, {}): continue
        schema = catalogs[provider][tool].get('inputSchema', {})
        if call.get('status') == 'succeeded' and tool == 'asin_sales_trend' and incomplete_history(call):
            from app.joint_collection_policy import narrow_history
            call = narrow_history(config, result, call, schema)
            if call is None: continue
        diagnostic = call.get('diagnostic') or {}
        if diagnostic.get('error_type') == 'rate_limit':
            try:
                when = datetime.fromisoformat(call['created_at'].replace('Z', '+00:00'))
                if when.tzinfo is None: when = when.replace(tzinfo=timezone.utc)
                seconds = diagnostic.get('retry_after_seconds', 60)
                if (datetime.now(timezone.utc)-when).total_seconds() < seconds:
                    result['completion_feedback'] = '限流来源仍在冷却，先继续其他缺失查询；冷却后点击继续可补采。'
                    continue
            except (ValueError, TypeError, KeyError): continue
        try:
            guard_call(config, result, 'enrichment', provider, tool, call.get('arguments', {}), schema)
        except ValueError: continue  # sample/site/period may have changed
        return call
    return None
