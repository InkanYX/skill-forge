"""Refresh derived report attribution in the same transaction as master edits."""
import json
from collections import Counter

from sqlalchemy import select, text

from app.sales_analysis import SalesFact, SalesReport, registry, match_fact, dumps, now, MATCHING_VERSION


def lock_attribution(session):
    # Serialize derived writes on PostgreSQL, including report import and manual
    # resolution. SQLite already serializes writers for the local preview.
    if session.get_bind().dialect.name == 'postgresql':
        session.execute(text('SELECT pg_advisory_xact_lock(731904221)'))


def refresh_attribution(session, actor, *, reason='对应关系更新', report_ids=None):
    """Never reimport excluded rows or change source metrics, owners or periods."""
    lock_attribution(session)
    session.flush()
    index = registry(session)
    query = select(SalesReport).where(SalesReport.status == 'committed')
    if report_ids is not None:
        query = query.where(SalesReport.id.in_(report_ids))
    updated = 0
    changed_reports = 0
    cleared = 0
    for batch in session.scalars(query.order_by(SalesReport.id).with_for_update()):
        counts = Counter()
        changed = 0
        for fact in session.scalars(select(SalesFact).where(SalesFact.import_id == batch.id).order_by(SalesFact.id).with_for_update()):
            before = json.loads(fact.attribution)
            data = json.loads(fact.content)
            meta = {'account': batch.account, 'marketplace': batch.marketplace}
            # Keep explicit link/specification choices when still valid, but
            # always derive their current sales and product dimensions anew.
            automatic = match_fact(data, meta, index)
            selected_link = before.get('selected_link', '')
            selected_product = before.get('selected_product', '')
            if selected_link not in {r['id'] for r in automatic['candidate_links']}:
                selected_link = ''
            chosen = match_fact(data, meta, index, selected_link) if selected_link else automatic
            if selected_product not in {r['id'] for r in chosen['candidate_products']}:
                selected_product = ''
            after = match_fact(data, meta, index, selected_link, selected_product) if selected_product else chosen
            counts[after['status']] += 1
            if {k:v for k,v in before.items() if k != 'matched_at'} == {k:v for k,v in after.items() if k != 'matched_at'}:
                continue
            history = json.loads(fact.audit)
            history.append({'actor': actor, 'at': now(), 'action': 'registry_sync', 'reason': reason, 'before': before, 'after': after})
            fact.attribution = dumps(after)
            fact.audit = dumps(history)
            fact.revision += 1
            changed += 1
            cleared += int(bool(before.get('selected_link') and not selected_link or before.get('selected_product') and not selected_product))
        summary = json.loads(batch.report)
        if changed or summary.get('matches') != dict(counts) or summary.get('matching_version') != MATCHING_VERSION:
            summary.update({'matching_version': MATCHING_VERSION, 'matches': dict(counts), 'attribution_policy': 'relationship_table_only',
                            'registry_sync': {'at': now(), 'actor': actor, 'updated': changed}})
            batch.report = dumps(summary)
            changed_reports += 1
        updated += changed
    return {'updated_facts': updated, 'updated_reports': changed_reports, 'cleared_invalid_choices': cleared}


def sync_material_changes(session, actor, kinds):
    if set(kinds) & {'links', 'products', 'bundles'}:
        return refresh_attribution(session, actor)
    return {'updated_facts': 0, 'updated_reports': 0, 'cleared_invalid_choices': 0}
