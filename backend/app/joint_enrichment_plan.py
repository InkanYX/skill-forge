"""Balanced evidence collection without a model turn for known tool schemas.

No I/O here. Every action still passes the live schema, scope and billing guards.
Unknown schemas fall back to the existing skill-driven planner.
"""
from app.joint_keyword_data import core_words, proposals as keyword_proposals
from app.joint_market_data import proposals as market_proposals
from app.joint_market_dimensions import proposals as dimension_proposals
from app.joint_sampling import family_fallback, review_actions
from app.joint_keyword_depth import proposals as depth_proposals, history_proposals
from app.joint_collection_policy import product_gaps, batch_arguments


def next_call(config, result, catalogs, index):
    from app.joint_research import guard_call, source_arguments, selection_issue

    selected = list(dict.fromkeys(result.get('selected_asins', [])))
    if not selected:
        return None
    calls = result.get('calls', [])
    current_round = result.get('collection_round', 0)

    def attempted(provider, tool, target=None):
        for call in calls:
            if call.get('provider') != provider or call.get('tool') != tool:
                continue
            # Success remains reusable; an explicit refresh permits new queries.
            if call.get('collection_round', 0) != current_round:
                continue
            args = call.get('arguments', {})
            if target is None or target in ([args.get('asin')] + (args.get('asins') or [])):
                return True
        return False

    proposals = []
    def add(provider, tool, arguments):
        proposals.append({'complete': False, 'call': {'provider': provider, 'tool': tool, 'arguments': arguments}})

    market = config['marketplace']
    missing_identity = [a for a in selected if a not in index['identities'] and not attempted('sellersprite', 'asin_detail', a)]
    if missing_identity:
        add('sellersprite', 'asin_detail', {'marketplace': market, 'asins': missing_identity[:20]})
    for action in market_proposals(config, result):
        add(*action)
    for action in dimension_proposals(config, result):
        add(*action)
    for action in keyword_proposals(config, result, index):
        add(*action)
    for action in depth_proposals(config, result, index):
        add(*action)
    gaps = product_gaps(config, result, selected)
    pending_info = [a for a in selected if gaps[a] and not attempted('xiyou', 'get_asin_info', a)]
    if pending_info:
        add('xiyou', 'get_asin_info', {'country': market, 'asins': pending_info[:100]})
    pending_traffic = [a for a in selected if a not in {r['asin'] for r in index['traffic']}]
    pending_traffic = [a for a in pending_traffic if not attempted('xiyou', 'get_asin_traffic', a)]
    if pending_traffic:
        add('xiyou', 'get_asin_traffic', {'country': market, 'asins': pending_traffic[:100]})
    for action in history_proposals(config, result, index):
        add(*action)
    # Choose a confirmed child once per family. Parent-only trend requests often
    # return no history, while a child's explicit parentSales series is usable.
    families = {}
    for asin in selected:
        families.setdefault(index['identities'].get(asin, {}).get('parent', asin), asin)
    groups = []
    for parent, child in families.items():
        histories = [c for c in calls if c.get('tool') == 'asin_sales_trend'
                     and c.get('collection_round', 0) == current_round
                     and c.get('arguments', {}).get('asin') in (child, parent)]
        # One child fallback is allowed after an empty parent result, never an
        # identical retry; failed/uncertain calls are not automatically replayed.
        child_done = any(c.get('arguments', {}).get('asin') == child for c in histories)
        parent_good = any(c.get('status') == 'succeeded' and isinstance(c.get('response'), dict)
                          and isinstance(c['response'].get('series'), dict)
                          and c['response']['series'].get('parentSales') for c in histories)
        actions = []
        if not child_done and not parent_good:
            actions.append(('sellersprite', 'asin_sales_trend', {'marketplace': market, 'asin': child,
                'metrics': ['parentSales', 'parentSalesAmount', 'childSales'],
                'monthRange': {'startDate': config['start_month'], 'endDate': config['end_month']}}))
        # One different selected sibling may resolve an empty/ambiguous family
        # response. Never replay an uncertain charge or walk every variation.
        alternative = family_fallback(config, result, index, parent, child)
        if alternative and not any(a[1] == 'asin_sales_trend' and a[2]['asin'] == alternative for a in actions):
            actions.append(('sellersprite', 'asin_sales_trend', {'marketplace': market, 'asin': alternative,
                'metrics': ['parentSales', 'parentSalesAmount', 'childSales'],
                'monthRange': {'startDate': config['start_month'], 'endDate': config['end_month']}}))
        actions.extend(review_actions(config, result, index, parent, child))
        groups.append(actions)
    # Alternate dimensions across families rather than exhausting all histories.
    for position in range(max(map(len, groups), default=0)):
        for actions in groups:
            if position < len(actions):
                add(*actions[position])
    # Prefer an unrepresented dimension over another call of a covered one.
    counts = {tool: sum(c.get('tool') == tool for c in calls) for tool in
              ('asin_sales_trend', 'asin_review_list')}
    def priority(proposal):
        call = proposal['call']
        if call['tool'] == 'keyword_aba_trend':
            # Obtain the basic family/review evidence before deepening demand.
            return 2 if not all(counts.values()) else 0
        if call['tool'] == 'keyword_trend' and call['arguments']['keyword'] not in core_words(config):
            # Expanded demand must not consume every checkpoint before the
            # first useful review and family history have been attempted.
            return -1 if all(counts.values()) else 1
        return counts.get(call['tool'], -1)
    proposals.sort(key=priority)
    for choice in proposals:
        call = choice['call']
        if call['tool'] not in catalogs.get(call['provider'], {}):
            continue
        schema = catalogs[call['provider']][call['tool']].get('inputSchema', {})
        # Do not guess an automatic call against a schema without named fields.
        if not schema.get('properties'):
            continue
        call['arguments'], batch = batch_arguments(call['provider'], call['tool'], call['arguments'], schema, result)
        if batch: choice['batch_policy'] = batch
        args = source_arguments(call['provider'], call['arguments'])
        if selection_issue(choice, catalogs):
            continue
        try:
            guard_call(config, result, 'enrichment', call['provider'], call['tool'], args, schema)
        except ValueError:
            continue
        return choice
    return None
