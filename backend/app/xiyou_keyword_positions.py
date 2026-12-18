"""Xiyou keyword observations: preserve source coordinates, never infer pages."""
from app.market_insights import XiyouClient
from app.sellersprite import ResearchError


class PositionClient(XiyouClient):
    allowed_tools = frozenset(('get_asin_keywords', 'get_asin_keywords_monthly'))


def arguments(config, cursor):
    args = {'asin': config['asin'], 'country': config['marketplace'],
            'page': cursor // 50 + 1, 'page_size': 50,
            'sort_field': 'traffic', 'sort_order': 'desc',
            'user_task': '这个位置信息的获取应该从西柚mcp去获取，修正一下',
            'intent_summary': '获取指定ASIN关键词及来源实际自然、广告位置和采集时间'}
    if config['traffic_type'] != 'ALL':
        args['filters'] = [{'field': 'displayPosition', 'type': 'or',
                            'filter': ['or', 'ac', 'oor'] if config['traffic_type'] == 'ORGANIC' else ['sp', 'sb', 'sbv', 'sor']}]
    if config['data_range'] == 'MONTH':
        args.update(start_month=config['month'], end_month=config['month'])
    return args


def adapt(raw, config, cursor):
    data = raw.get('data') if isinstance(raw, dict) else None
    if not isinstance(raw, dict) or raw.get('status') != 200 or not isinstance(data, dict) or not isinstance(data.get('list'), list):
        raise ResearchError('西柚未返回有效关键词数据，未自动重发。', uncertain=True)
    total = data.get('total')
    if type(total) is not int or total < 0:
        raise ResearchError('西柚未返回有效关键词总数，无法确认分页。', uncertain=True)
    period = data.get('queryPeriod')
    actual_month = None
    if config['data_range'] == 'MONTH':
        if not isinstance(period, dict) or period.get('startMonth') != config['month'] or period.get('endMonth') != config['month']:
            raise ResearchError('西柚实际查询月份与请求不一致，未混入当前快照；请核对来源。', uncertain=True)
        actual_month = period['startMonth'].replace('-', '')
    if len(data['list']) > 50 or len(data['list']) + cursor > total:
        raise ResearchError('西柚分页条数与总数不一致，请核对来源。', uncertain=True)
    items = []
    for row in data['list']:
        if not isinstance(row, dict) or not isinstance(row.get('searchTerm'), str) or not row['searchTerm'].strip() or not isinstance(row.get('ranks'), list):
            raise ResearchError('西柚关键词位置格式异常，未混入结果。', uncertain=True)
        if row.get('country') not in (None, config['marketplace']):
            raise ResearchError('西柚返回站点与请求不一致。', uncertain=True)
        positions = []
        for rank in row['ranks']:
            if not isinstance(rank, dict):
                raise ResearchError('西柚排名格式异常。', uncertain=True)
            def positive(key):
                v = rank.get(key)
                return v if type(v) is int and v > 0 else None
            positions.append({'type': str(rank.get('position') or 'unknown'), 'page': positive('page'),
                'index': positive('pageRank'), 'rank': positive('totalRank'),
                'observed_at': rank.get('rankTime') if isinstance(rank.get('rankTime'), str) else None})
        natural = next((r for r in positions if r['type'] == 'or'), {})
        ad = next((r for r in positions if r['type'] == 'sp'), {})
        summary = row.get('trafficSummary')
        ratio = summary.get('trafficRatio') if isinstance(summary, dict) else None
        ratio = ratio if isinstance(ratio, dict) else {}
        items.append({'keyword': row['searchTerm'], 'trafficWordTypes': list(dict.fromkeys(
            'ORGANIC' if r['type'] in ('or', 'ac', 'oor') else 'ADS' for r in positions
            if r['type'] in ('or', 'ac', 'oor', 'sp', 'sb', 'sbv', 'sor'))),
            'matchedAsins': [{'asin': config['asin'], 'rank': natural.get('rank'), 'adRank': ad.get('rank'),
                'adRankTime': ad.get('observed_at'), 'trafficShare': ratio.get('total')}],
            'positions': positions, 'naturalRankTime': natural.get('observed_at')})
    has_more = cursor + len(items) < total
    if has_more and len(items) != 50:
        raise ResearchError('西柚分页未返回完整一页但仍有剩余结果，已暂停以避免跳过关键词，请核对来源。', uncertain=True)
    return {'provider': 'xiyou', 'items': items,
        'page': {'cursor': cursor, 'hasMore': has_more, 'nextCursor': cursor + 50 if has_more else None,
                 'truncated': has_more and cursor + 50 >= 3000},
        'summary': {'keywordCount': total}, 'dataMonth': actual_month,
        'queryPeriod': period, 'cost_credits': raw.get('cost_credits'), 'raw': raw}
