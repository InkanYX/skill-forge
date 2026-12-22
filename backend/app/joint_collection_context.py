"""Small planning context; raw evidence remains available to the report compiler."""
from collections import Counter, defaultdict

from app.joint_report_context import take_groups
from app.joint_report_data import records


def planning_catalogs(catalogs):
    """Keep tool intent and exact live parameter schemas; omit display/output metadata.

    Validation and execution continue to use the original catalog. Never trim
    inputSchema recursively: refs, enums, defaults and vendor fields can matter.
    """
    fields = ('name', 'title', 'description', 'inputSchema', 'annotations')
    return {provider: {name: {key: tool[key] for key in fields if key in tool}
                       for name, tool in tools.items()} for provider, tools in catalogs.items()}


def compact_requirements(checklist):
    return [{k: v for k, v in item.items() if k != 'missing'} | {
        'missing': item['missing'][:12], 'missing_count': len(item['missing']),
        'missing_truncated': len(item['missing']) > 12} for item in checklist]


def compact_index(index):
    """Planner needs coverage, not every numeric point and repeated JSON pointer."""
    histories = defaultdict(set)
    for point in index['monthly']:
        histories[(point['parent'], point['metric'])].add(point['month'])
    reviews = defaultdict(Counter)
    for row in index['reviews']:
        reviews[row['asin']][str(row['star'])] += 1
    snapshots = {}
    for row in index['snapshots']:
        values = {k: row[k] if isinstance(row[k], (str, int, float, bool, type(None))) else None
                  for k in ('asin', 'parent', 'scope', 'period')}
        snapshots[tuple(values.values())] = values
    return {'identities': index['identities'],
        'monthly_coverage': [{'parent': parent, 'metric': metric, 'months': sorted(values)}
                             for (parent, metric), values in sorted(histories.items())],
        'keyword_coverage': [{'keyword': key, 'months': sorted(values)} for key, values in index['keywords'].items()],
        'review_coverage': [{'asin': asin, 'stars': dict(stars), 'count': sum(stars.values())}
                            for asin, stars in reviews.items()],
        'traffic_asins': sorted({r['asin'] for r in index['traffic']}),
        'snapshot_coverage': [snapshots[key] for key in sorted(snapshots, key=str)],
        'keyword_info': sorted({r['keyword'] for r in index['keyword_info']}),
        'keyword_metrics': [{'keyword': r['keyword'], 'fields': r.get('fields', [])}
                            for r in index['keyword_info']][:80]}


def collection_context(result, config, phase):
    """Keep query arguments/pagination exact; project only candidate facts."""
    from app.joint_research import safe_data
    from app.joint_source_status import source_gaps
    calls = result.get('calls', [])
    latest = {c['key']: c['id'] for c in calls if c.get('key') and c.get('status') == 'succeeded'}
    history, candidates = [], []
    aliases = {'asin': ('asin', 'inputAsin'), 'parent_asin': ('parentAsin', 'parent_asin', 'parentASIN'),
        'title': ('title', 'productTitle'), 'brand': ('brand',), 'price': ('price',),
        'sales': ('monthlySales', 'sales'), 'revenue': ('monthlyRevenue', 'revenue'), 'rating': ('rating', 'star')}
    for call in calls:
        entry = {k: call.get(k) for k in ('id', 'provider', 'tool', 'status', 'created_at', 'collection_round')}
        entry['arguments'] = {k: v for k, v in call.get('arguments', {}).items()
                              if k not in ('user_task', 'intent_summary')}
        raw = call.get('response')
        superseded = call.get('key') in latest and latest[call['key']] != call['id']
        if superseded:
            entry['superseded_by'] = latest[call['key']]
        good = (not superseded and call.get('status') == 'succeeded' and isinstance(raw, dict)
                and not raw.get('_tool_error') and raw.get('success') is not False)
        projections, product_facts = [], {}
        if good:
            if call.get('tool') == 'asin_review_list':
                entry['review_status'] = {k: raw[k] for k in ('allStarsDone', 'totalReviewCount', 'collectionStatus', 'coverageStartDate', 'coverageEndDate') if k in raw}
            pagination = []
            count, seen = 0, set()
            for row, path in records(raw):
                if any(k in row for k in ('hasMore', 'nextCursor', 'has_more', 'next_cursor', 'nextPage', 'nextToken')):
                    pagination.append({'ref': call['id']+'#'+path, **{k: row[k] for k in
                        ('hasMore', 'nextCursor', 'has_more', 'next_cursor', 'total', 'page', 'pageSize', 'nextPage', 'nextToken')
                        if k in row}})
                asin = row.get('asin') or row.get('inputAsin')
                if isinstance(asin, str):
                    seen.add(asin)
                    count = len(seen)
                    if phase == 'discovery':
                        fields = {}
                        for key, sources in aliases.items():
                            source = next((k for k in sources if isinstance(row.get(k), (str, int, float))
                                           and not isinstance(row[k], bool)), None)
                            if source:
                                value = row[source]
                                fields[key] = {'value': value[:600] if isinstance(value, str) else value,
                                    'ref': call['id']+'#'+path+'/'+source}
                        if len(fields) > len(product_facts.get(asin, {}).get('fields', {})):
                            product_facts[asin] = {'fields': fields}
                if phase == 'discovery' and any(k in row for k in ('categoryId', 'nodeIdPath', 'nodeLabelPath')):
                    values = {k: {'value': row[k], 'ref': call['id']+'#'+path+'/'+k}
                              for k in ('categoryId', 'nodeIdPath', 'nodeLabelPath', 'name', 'products', 'isLeaf')
                              if k in row and isinstance(row[k], (str, int, float, bool))}
                    projections.append({'category': values})
                if phase == 'discovery' and isinstance(row.get('keyword'), str):
                    values = {k: {'value': row[k][:600] if isinstance(row[k], str) else row[k],
                                  'ref': call['id']+'#'+path+'/'+k}
                              for k in ('keyword', 'searchVolume', 'weeklySearchVolume', 'cpc')
                              if k in row and isinstance(row[k], (str, int, float)) and not isinstance(row[k], bool)}
                    projections.append({'keyword': values})
            projections.extend(product_facts.values())
            entry['pagination'] = pagination
            entry['product_count'] = count
            entry['available_root_fields'] = list(raw)[:30]
        elif isinstance(raw, dict) and call.get('status') == 'failed':
            entry['error'] = str(raw.get('error') or raw.get('message') or '')[:300]
        candidates.append(projections)
        history.append(entry)
    facts = take_groups(candidates, 48000) if phase == 'discovery' else []
    # History has no raw responses and never drops exact query arguments. This
    # lets the planner avoid duplicate charges and follow real provider cursors.
    return safe_data({'query_history': history, 'source_gaps': source_gaps(result), 'candidate_facts': facts,
        'candidate_records_available': sum(map(len, candidates)), 'candidate_records_sent': len(facts),
        'notice': '这是查询与覆盖摘要，不含完整来源正文；引用候选商品时采用candidate_facts中的真实ref。'
                  '采样未展示的候选仍保留在原始数据中，不可宣称发现已穷尽。'})
