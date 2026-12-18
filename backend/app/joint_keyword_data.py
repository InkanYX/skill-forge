"""Bounded keyword discovery, typed evidence and reusable metric coverage. No I/O."""
MAX_WORDS = 40
MAX_SEEDS = 2
MAX_FAMILIES = 3
TOOLS = {'keyword_related_list', 'keyword_batch_info', 'get_asin_keywords', 'get_keyword_info'}


def normalized(value):
    return ' '.join(value.split()).casefold() if isinstance(value, str) else ''


def core_words(config):
    return list(dict.fromkeys(filter(None, (normalized(w) for w in
        [config.get('topic', ''), *(config.get('keywords') or [])]))))


def keyword_evidence(result, marketplace=None):
    from app.joint_report_data import number, records
    import re
    calls = result.get('calls', [])
    latest = {c['key']: c['id'] for c in calls if c.get('key') and c.get('status') == 'succeeded'}
    output = []
    brands = set()
    for call in calls:
        raw = call.get('response')
        if (call.get('status') == 'succeeded' and call.get('tool') in ('asin_detail', 'asin_list', 'get_asin_info')
                and isinstance(raw, dict) and not raw.get('_tool_error') and raw.get('success') is not False):
            for row, _ in records(raw):
                if row.get('asin') in result.get('selected_asins', []) and normalized(row.get('brand')):
                    brands.add(normalized(row['brand']))
    for call in calls:
        tool, raw = call.get('tool'), call.get('response')
        if (tool not in TOOLS or call.get('status') != 'succeeded' or not isinstance(raw, dict)
                or raw.get('_tool_error') or raw.get('success') is False
                or call.get('key') in latest and latest[call['key']] != call['id']):
            continue
        provider = call.get('provider')
        if (tool.startswith('keyword_') and provider != 'sellersprite'
                or tool.startswith('get_') and provider != 'xiyou'):
            continue
        args = call.get('arguments', {})
        site = args.get('marketplace') or args.get('country')
        if marketplace and site and site != marketplace:
            continue
        if tool == 'get_asin_keywords' and args.get('asin') not in result.get('selected_asins', []):
            continue
        for row, path in records(raw):
            key = next((k for k in ('keyword', 'searchTerm') if normalized(row.get(k))), None)
            if not key:
                continue
            word = normalized(row[key])
            if len(word) > 120:
                continue
            ref = lambda field: call['id']+'#'+path+'/'+field
            # Keep both periods and their own refs; never overwrite monthly with weekly.
            values = {}
            aliases = {'searches': ('searchVolume',), 'weekly': ('weeklySearchVolume',),
                'cpc': ('costPerClick', 'ppcBid', 'cpc', 'bid'),
                'difficulty': ('competitiveDifficulty',), 'competition': ('competition', 'products'),
                'click_share': ('monopolyClickRate',), 'purchase_rate': ('purchaseRate',),
                'purchases': ('purchaseVolume',), 'title_density': ('titleDensity',), 'spr': ('spr',)}
            no_data = row.get('noData') is True or str(row.get('status', '')).casefold() in ('no_data', 'unavailable')
            if tool != 'get_asin_keywords' and not no_data:
                for field, sources in aliases.items():
                    source = next((s for s in sources if number(row.get(s)) is not None), None)
                    if source:
                        numeric = number(row[source])
                        if field in ('click_share', 'purchase_rate') and not 0 <= numeric <= 1:
                            continue
                        values[field] = {'value': number(row[source]), 'refs': [ref(source)],
                            'unit': {'searches': '次/月', 'weekly': '次/周', 'cpc': 'USD',
                                     'competition': '商品数', 'click_share': '%', 'purchase_rate': '%'}.get(field, '')}
                        if field in ('click_share', 'purchase_rate'): values[field]['value'] *= 100
            envelope = raw.get('data') if isinstance(raw.get('data'), dict) else {}
            period = row.get('month') or row.get('queryPeriod') or raw.get('month') or raw.get('queryPeriod') or envelope.get('queryPeriod')
            # The collection date is explicitly labelled; it is NOT the metric's date.
            period_label = str(period) if period else '来源未提供统计日期'
            observed = str(call.get('created_at', ''))[:10]
            period_label = provider+' / '+period_label+(f'；采集 {observed}' if observed else '')
            summary = row.get('trafficSummary')
            traffic_values = summary.get('traffic') if isinstance(summary, dict) else None
            traffic = traffic_values.get('total') if isinstance(traffic_values, dict) else None
            output.append({'keyword': word, 'ref': ref(key), 'values': values, 'period': period_label,
                'excluded_brand': any(re.search(r'(?<!\w)'+re.escape(brand)+r'(?!\w)', word) for brand in brands),
                'provider': provider, 'tool': tool, 'asin': args.get('asin'), 'seed': normalized(args.get('seedKeyword')),
                'score': number(traffic) if tool == 'get_asin_keywords' else number(row.get('relevancy')),
                'volume': number(row.get('searchVolume')), 'collection_round': call.get('collection_round', 0)})
    return output


def targets(config, evidence):
    """Two bounded discovery channels, interleaved so one cannot crowd out the other."""
    words = core_words(config)
    related = sorted((r for r in evidence if r['tool'] == 'keyword_related_list' and not r.get('excluded_brand')),
                     key=lambda r: (r['score'] or 0, r['volume'] or 0), reverse=True)
    competitors = sorted((r for r in evidence if r['tool'] == 'get_asin_keywords' and not r.get('excluded_brand')),
                         key=lambda r: r['score'] or 0, reverse=True)
    for i in range(max(len(related), len(competitors))):
        for rows in (related, competitors):
            if i < len(rows) and rows[i]['keyword'] not in words:
                words.append(rows[i]['keyword'])
                if len(words) >= MAX_WORDS:
                    return words
    return words[:MAX_WORDS]


def metric_fields(evidence):
    fields = {}
    for row in evidence:
        fields.setdefault(row['keyword'], set()).update(row['values'])
    return fields


def trend_words(config, result, evidence):
    """Add at most four relevant unbranded demand terms, reusing current metrics."""
    import re
    from app.joint_report_data import records
    explicit = core_words(config)
    brands = set()
    for call in result.get('calls', []):
        if (call.get('status') != 'succeeded' or call.get('tool') not in
                ('asin_detail', 'asin_list', 'get_asin_info') or not isinstance(call.get('response'), dict)):
            continue
        for row, _ in records(call['response']):
            if row.get('asin') in result.get('selected_asins', []) and normalized(row.get('brand')):
                brands.add(normalized(row['brand']))
    ignored = {'for', 'with', 'and', 'the', 'of', 'in', 'a', 'an', 'to'}
    tokens = lambda text: {t.rstrip('s') for t in re.findall(r'[a-z0-9]+', text) if t not in ignored}
    anchors = set().union(*(tokens(word) for word in explicit)) if explicit else set()
    candidates = {}
    for entry in evidence:
        word = entry['keyword']
        if word in explicit or len(anchors & tokens(word)) < min(2, len(anchors)): continue
        if any(re.search(r'(?<!\w)'+re.escape(brand)+r'(?!\w)', word) for brand in brands): continue
        values = entry['values']
        volume = values.get('searches', values.get('weekly', {})).get('value') or entry.get('volume') or 0
        score = (volume, entry.get('score') or 0)
        if score > candidates.get(word, (-1, -1)): candidates[word] = score
    return explicit + sorted(candidates, key=lambda w: candidates[w], reverse=True)[:max(0, min(4, 12-len(explicit)))]


def representatives(result, index):
    """Confirmed child per family, prioritising available observed sales."""
    sales = {r['asin']: r.get('sales') or 0 for r in index.get('snapshots', [])}
    groups = {}
    for asin in sorted(result.get('selected_asins', []), key=lambda a: sales.get(a, 0), reverse=True):
        groups.setdefault(index.get('identities', {}).get(asin, {}).get('parent', asin), asin)
    return list(groups.values())[:MAX_FAMILIES]


def discovery_gaps(config, result, index):
    calls = result.get('calls', [])
    round_ = result.get('collection_round', 0)
    def tried(provider, tool, field, value):
        return any(c.get('provider') == provider and c.get('tool') == tool
            and c.get('collection_round', 0) == round_
            and normalized(c.get('arguments', {}).get(field)) == normalized(value) for c in calls)
    seeds = [w for w in core_words(config)[:MAX_SEEDS]
             if not tried('sellersprite', 'keyword_related_list', 'seedKeyword', w)]
    asins = [a for a in representatives(result, index)
             if not tried('xiyou', 'get_asin_keywords', 'asin', a)]
    return seeds, asins


def proposals(config, result, index):
    evidence = index.get('keyword_evidence', [])
    words = targets(config, evidence)
    fields = metric_fields(evidence)
    seeds, asins = discovery_gaps(config, result, index)
    market = config['marketplace']
    actions = [('sellersprite', 'keyword_related_list', {'marketplace': market, 'seedKeyword': word,
        'page': {'cursor': 0, 'size': 100}, 'orderField': 'relevancy', 'desc': True,
        'includeFields': ['keyword', 'month', 'searchVolume', 'ppcBid', 'competition',
                          'monopolyClickRate', 'relevancy', 'purchaseVolume', 'purchaseRate', 'titleDensity', 'spr']}) for word in seeds]
    actions += [('xiyou', 'get_asin_keywords', {'country': market, 'asin': asin,
        'page': 1, 'page_size': 100, 'sort_field': 'traffic', 'sort_order': 'desc'}) for asin in asins]
    for provider, tool, needed, size in (
            ('sellersprite', 'keyword_batch_info', {'searches', 'cpc'}, 20),
            ('xiyou', 'get_keyword_info', {'difficulty'}, 100)):
        tried = {normalized(w) for c in result.get('calls', [])
                 if c.get('provider') == provider and c.get('tool') == tool
                 and c.get('collection_round', 0) == result.get('collection_round', 0)
                 for w in c.get('arguments', {}).get('keywords', [])}
        # Legacy saved requests without arguments still count as attempted.
        legacy = any(c.get('provider') == provider and c.get('tool') == tool
                     and not c.get('arguments', {}).get('keywords')
                     and c.get('collection_round', 0) == result.get('collection_round', 0)
                     for c in result.get('calls', []))
        missing = [w for w in words if not needed <= fields.get(w, set()) and w not in tried]
        if missing and not legacy:
            actions.append((provider, tool, {'marketplace' if provider == 'sellersprite' else 'country': market,
                                           'keywords': missing[:size]}))
    return actions


def coverage(config, result, index):
    evidence = index.get('keyword_evidence', [])
    words, fields = targets(config, evidence), metric_fields(evidence)
    seeds, asins = discovery_gaps(config, result, index)
    missing = [f'相关词发现:{w}' for w in seeds]+[f'竞品流量词:{a}' for a in asins]
    for word in core_words(config)[:MAX_SEEDS]:
        if word not in seeds and not any(r['tool'] == 'keyword_related_list' and r['seed'] == word for r in evidence):
            missing.append('相关词未返回有效样本:'+word)
    for asin in representatives(result, index):
        if asin not in asins and not any(r['tool'] == 'get_asin_keywords' and r['asin'] == asin for r in evidence):
            missing.append('竞品流量词未返回有效样本:'+asin)
    for word in words:
        available = fields.get(word, set())
        for name, ok in (('搜索量', bool(available & {'searches', 'weekly'})),
                         ('CPC', 'cpc' in available), ('竞争难度', 'difficulty' in available)):
            if not ok:
                missing.append(word+':'+name)
    return {'missing': missing, 'target_count': len(words), 'target_words': words,
        'discovered_count': len({r['keyword'] for r in evidence if r['tool'] in ('keyword_related_list', 'get_asin_keywords')}),
        'metric_word_count': sum(bool(fields.get(w)) for w in words),
        'notice': f'关键词为相关词和最多{MAX_FAMILIES}个代表家族流量词的优先样本（最多{MAX_WORDS}词），不是全量关键词；输入词与最多4个相关非品牌扩展词查询历史。空结果保留，不重复查询。'}
