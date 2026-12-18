"""Recorded source failures are coverage gaps, never numeric evidence."""
from app.sellersprite import ResearchError, business_error


def source_failure(raw, tool):
    """Classify only error fields, without treating successful data as errors."""
    details = {key: raw[key] for key in ('error', 'code', 'status', 'message', 'msg') if key in raw}
    error = business_error(details, tool)
    nested = raw.get('error')
    code = nested.get('code') if isinstance(nested, dict) else raw.get('code')
    if str(code) in ('401', '403') or str(raw.get('status')) in ('401', '403'):
        return ResearchError('数据源鉴权或权限被拒绝，请管理员检查共享配置。', auth=True,
                             diagnostic={'phase': 'query', 'error_type': 'permission', 'tool': tool})
    if error.auth or error.diagnostic.get('error_type') == 'quota':
        return error
    if code == 'NOT_FOUND' or (raw.get('billing') or {}).get('reason') == 'NOT_FOUND':
        error.message = '来源未收录该查询的数据，已记录缺口并继续其他查询。'
        error.diagnostic['error_type'] = 'not_found'
    else:
        error.message = '本项来源查询失败，响应与实际扣费已记录，继续其他查询。'
    return error


def source_gaps(result):
    """Also derive gaps from historical records; retain original call IDs/fees."""
    gaps = []
    for call in result.get('calls', []):
        if call.get('status') != 'failed':
            continue
        raw = call.get('response')
        error = source_failure(raw, call.get('tool')) if isinstance(raw, dict) else None
        args = call.get('arguments', {})
        target = args.get('keyword') or args.get('asin') or ', '.join(map(str, args.get('asins') or []))
        reason = call.get('error') or (error.message if error else '查询失败，未取得可用结果。')
        gaps.append({'id': call['id'], 'provider': call.get('provider'), 'tool': call.get('tool'),
                     'target': str(target or '')[:200], 'reason': reason,
                     'error_type': (call.get('diagnostic') or {}).get('error_type') or
                                   (error.diagnostic.get('error_type') if error else 'query_failed')})
    return gaps


def gap_notice(gap):
    return f"{gap['id']} · {gap['tool']}" + (f"（{gap['target']}）" if gap['target'] else '') + '：' + gap['reason']
