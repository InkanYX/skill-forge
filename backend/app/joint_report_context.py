"""Bounded report dossier. Local compilation only; never calls a provider."""
import hashlib
import json
from collections import defaultdict, deque

from app.joint_report_data import bind_saved_data, evidence_index, records
from app.joint_report_template import METRICS, TABLES, VISUALS


def encoded(value):
    return json.dumps(value, ensure_ascii=False)


def take_groups(groups, budget):
    """Round robin so a long first source cannot consume the entire section."""
    queues = deque(deque(group) for group in groups if group)
    output, used = [], 2
    while queues:
        group = queues.popleft()
        item = group.popleft()
        size = len(encoded(item)) + 1
        if used + size <= budget:
            output.append(item)
            used += size
        if group:
            queues.append(group)
    return output


def legacy_notes(config, calls, cache, resolve):
    """Find existing checkpoint hashes without asking the model to redo work."""
    if not cache:
        return [], 0
    def leaves(node, path):
        if isinstance(node, dict):
            for key, value in node.items():
                yield from leaves(value, path+'/'+str(key).replace('~', '~0').replace('/', '~1'))
        elif isinstance(node, list):
            for i, value in enumerate(node):
                yield from leaves(value, path+'/'+str(i))
        elif isinstance(node, str) and len(node) > 12000:
            for offset in range(0, len(node), 12000):
                yield {'ref': path, 'value': node[offset:offset+12000], 'text_offset': offset}
        else:
            yield {'ref': path, 'value': node}
    groups, reused = [], 0
    for call in calls:
        batch, size, batches = [], 0, []
        for value in leaves(call['response'], call['id']+'#'):
            length = len(json.dumps(value, ensure_ascii=False))
            if batch and size+length > 50000:
                batches.append(batch)
                batch, size = [], 0
            batch.append(value)
            size += length
        if batch:
            batches.append(batch)
        notes = []
        for batch in batches:
            key = hashlib.sha256(json.dumps([config, batch], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            findings = cache.get(key)
            if not isinstance(findings, list):
                continue
            refs = {item['ref'] for item in batch}
            valid = []
            for finding in findings:
                if not isinstance(finding, dict) or not isinstance(finding.get('text'), str):
                    continue
                pointers = finding.get('refs')
                if not isinstance(pointers, list) or not pointers or any(not isinstance(p, str) or p not in refs for p in pointers):
                    continue
                try:
                    for pointer in pointers:
                        resolve(pointer)
                except ValueError:
                    continue
                valid.append({'text': finding['text'][:1600], 'refs': pointers[:6]})
            if valid:
                reused += 1
                notes.extend(valid)
        groups.append(notes)
    return take_groups(groups, 14000), reused


def build_dossier(result, config):
    from app.joint_research import evidence_ref, safe_data
    from app.joint_source_status import source_gaps
    all_calls = result.get('calls', [])
    latest = {c['key']: c['id'] for c in all_calls if c.get('key') and c.get('status') == 'succeeded'}
    calls = [c for c in all_calls if c.get('status') == 'succeeded'
             and (not c.get('key') or latest[c['key']] == c['id'])
             and isinstance(c.get('response'), dict) and not c['response'].get('_tool_error')
             and c['response'].get('success') is not False]
    resolve = lambda ref: evidence_ref(calls, ref)
    report = {'charts': [], 'limitations': []}
    tables = [{'slot': t[0], 'rows': [], 'note': '', 'missing': True} for t in TABLES]
    metrics = [{'slot': s, 'label': label, 'unit': unit, 'value': None} for s, label, unit in METRICS]
    overview = [{'slot': s, 'title': title, 'unit': unit, 'index': None} for s, title, unit in VISUALS]
    index = bind_saved_data(report, config, result, tables, overview, metrics)
    numeric_rows = take_groups([[{'slot': t['slot'], 'cells': row} for row in t['rows']] for t in tables], 45000)
    chart_groups = []
    for chart in report['charts']:
        if (chart.get('slot') or '').startswith(('structure_', 'concentration_', 'entry_', 'depth_')):
            # These exact numeric values already exist in compiled table rows.
            continue
        for series in chart['series']:
            chart_groups.append([{'slot': chart['slot'], 'unit': chart['unit'],
                'series': series['name'], 'point': point} for point in series['points']])
    charts = take_groups(chart_groups, 18000)

    groups, seen, valid_count, truncated = defaultdict(list), set(), 0, 0
    for item in index['reviews']:
        row = resolve(item['ref'])
        body = str(row.get('content') or row.get('body') or row.get('text') or '')
        identity = str(row.get('reviewId') or row.get('review_id') or '')
        key = ('id', identity) if identity else (item['asin'], item['month'], item['star'], body)
        if key in seen:
            continue
        seen.add(key)
        valid_count += 1
        truncated += len(body) > 1400
        groups[(item['asin'], item['star'])].append({**item, 'body': body[:1400],
            'excerpt': len(body) > 1400})
    reviews = take_groups(list(groups.values()), 68000)

    # Keep product copy/specifications and other qualitative context, not images,
    # request envelopes, repeated arrays of numbers or arbitrary scalar fields.
    qualitative = []
    fields = ('asin', 'title', 'brand', 'features', 'bulletPoints', 'bullets', 'description',
              'specifications', 'material', 'dimensions', 'keyword')
    for call in calls:
        if call.get('tool') == 'asin_review_list':
            continue
        rows = []
        for row, path in records(call['response']):
            values = {key: {'value': str(row[key])[:1800],
                'ref': call['id']+'#'+path+'/'+key} for key in fields if row.get(key)}
            if values:
                rows.append(values)
        qualitative.append(rows)
    text = take_groups(qualitative, 18000)
    notes, cached = legacy_notes(config, calls, result.get('report_evidence_notes', {}), resolve)
    coverage = {'mode': 'compiled', 'source_count': len(calls), 'preparation_model_calls': 0,
        'numeric_rows_available': sum(len(t['rows']) for t in tables), 'numeric_rows_sent': len(numeric_rows),
        'reviews_available': valid_count, 'reviews_sent': len(reviews),
        'review_excerpts_available': truncated,
        'cached_batches_matched': cached, 'cached_findings_sent': len(notes),
        'qualitative_records_available': sum(map(len, qualitative)), 'qualitative_records_sent': len(text),
        'notice': '数字由程序遍历全部有效来源并生成完整表格；模型接收有界事实摘要及按ASIN和星级轮选的评论。未发送的原文仍在下载数据中，不宣称逐条全文分析。'}
    requirements = [{k: v for k, v in item.items() if k not in ('missing', 'tools')}
                    | {'missing_count': len(item['missing']), 'missing_examples': item['missing'][:8]}
                    for item in report['data_requirements']]
    dossier = {'coverage': coverage, 'source_gaps': source_gaps(result), 'metrics': take_groups([[m] for m in metrics], 8000), 'table_rows': numeric_rows,
        'market_scope': report.get('market_evidence', {}).get('notice'),
        'representative_family_metrics': report.get('representative_family_metrics', []),
        'observed_variant_metrics': report.get('observed_variant_metrics', []),
        'charts': charts, 'requirements': take_groups([[r] for r in requirements], 8000), 'reviews': reviews,
        'product_and_keyword_context': text, 'previous_analysis': notes,
        'sources': take_groups([[{k: c.get(k) for k in ('id', 'provider', 'tool', 'created_at')}] for c in calls], 12000)}
    dossier = safe_data(dossier)
    result['report_analysis_coverage'] = coverage
    dossier['coverage'] = coverage
    coverage['input_characters'] = 0
    for _ in range(3):
        coverage['input_characters'] = len(encoded(dossier))
    return dossier
