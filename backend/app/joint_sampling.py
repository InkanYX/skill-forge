"""Gap-driven bounded sampling, including asynchronous review snapshots. No I/O."""
from datetime import datetime, timezone


def family_fallback(config, result, index, parent, child):
    from app.joint_report_data import months
    expected = set(months(config['start_month'], config['end_month']))
    covered = {p['month'] for p in index['monthly'] if p['parent'] == parent and p['metric'] == 'parentSales'}
    if expected <= covered:
        return None
    calls = [c for c in result.get('calls', []) if c.get('provider') == 'sellersprite'
             and c.get('tool') == 'asin_sales_trend'
             and c.get('collection_round', 0) == result.get('collection_round', 0)
             and (c.get('arguments', {}).get('asin') == parent
                  or index['identities'].get(c.get('arguments', {}).get('asin'), {}).get('parent') == parent)]
    queried = {c.get('arguments', {}).get('asin') for c in calls}
    if not calls or len(queried) >= 2 or any(c.get('status') != 'succeeded' for c in calls):
        return None
    # Preserve the existing empty parent -> selected child fallback.
    if child not in queried:
        return child
    alternatives = [a for a in result.get('selected_asins', [])
                    if index['identities'].get(a, {}).get('parent') == parent and a not in queried]
    # Only a proven parent is allowed; unknown identity is not a guessed ASIN.
    if not alternatives and parent != child and parent not in queried and child in index['identities']:
        alternatives = [parent]
    return alternatives[0] if alternatives else None


def review_actions(config, result, index, parent, child):
    """At most three pages plus one polarity sample per family per round.

    A second snapshot is only allowed for explicit asynchronous incompleteness,
    after 20 seconds; it is not a retry of a failed/unknown billed request.
    """
    from app.joint_report_data import number, records
    members = {parent, child, *(a for a, p in index['identities'].items() if p['parent'] == parent)}
    calls = [c for c in result.get('calls', []) if c.get('provider') == 'sellersprite'
             and c.get('tool') == 'asin_review_list' and c.get('arguments', {}).get('asin') in members
             and c.get('collection_round', 0) == result.get('collection_round', 0)]
    target = config.get('review_limit', 100)
    base = {'marketplace': config['marketplace'], 'asin': child, 'page': 1,
            'size': min(100, target), 'sortField': 'DATE', 'sortOrder': 'DESC'}
    if not calls:
        return [('sellersprite', 'asin_review_list', base)]
    if any(c.get('status') != 'succeeded' for c in calls):
        return []
    latest = calls[-1]
    raw = latest.get('response') or {}
    if not isinstance(raw, dict) or raw.get('_tool_error') or raw.get('error') or raw.get('success') is False:
        return []
    if raw.get('allStarsDone') is False:
        if async_review_poll_allowed(result, latest.get('arguments', {})):
            return [('sellersprite', 'asin_review_list', dict(latest['arguments']))]
        return []
    valid = [r for r in index['reviews'] if r['asin'] in members]
    unfiltered = [c for c in calls if not c.get('arguments', {}).get('star')]
    last = unfiltered[-1] if unfiltered else latest
    root = last.get('response') or {}
    rows = [r for r, _ in records(root) if isinstance(r.get('content') or r.get('body'), str)
            and number(r.get('star', r.get('rating'))) is not None]
    page = last.get('arguments', {}).get('page', 1)
    dates = [str(r.get('date', r.get('reviewDate', '')))[:7] for r in rows]
    size = last.get('arguments', {}).get('size', 100)
    total = number(root.get('totalReviewCount'))
    if (len(valid) < target and type(page) is int and page < 3 and len(rows) >= size
            and dates and all(d >= config['start_month'] for d in dates)
            and (total is None or total > page*size) and root.get('allStarsDone') is not False):
        return [('sellersprite', 'asin_review_list', {**last['arguments'], 'page': page+1})]
    # The recent page can contain only good or bad reviews. A single targeted
    # query improves balance without walking the full archive.
    if valid and not any(c.get('arguments', {}).get('star') for c in calls):
        stars = [1, 2, 3] if not any(r['star'] <= 3 for r in valid) else [4, 5] if not any(r['star'] >= 4 for r in valid) else None
        if stars:
            return [('sellersprite', 'asin_review_list', {**base, 'size': min(30, target), 'star': stars})]
    return []


def async_review_poll_allowed(result, arguments):
    calls = [c for c in result.get('calls', []) if c.get('tool') == 'asin_review_list'
             and c.get('provider') == 'sellersprite' and c.get('arguments') == arguments
             and c.get('collection_round', 0) == result.get('collection_round', 0)]
    if len(calls) != 1 or calls[0].get('status') != 'succeeded':
        return False
    raw = calls[0].get('response')
    if not isinstance(raw, dict) or raw.get('allStarsDone') is not False or raw.get('error') or raw.get('_tool_error'):
        return False
    try:
        created = datetime.fromisoformat(calls[0]['created_at'].replace('Z', '+00:00'))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc)-created).total_seconds() >= 20
    except (ValueError, TypeError, KeyError):
        return False
