"""Disk-backed exact deduplication and conservative interval-conflict isolation.

The agreed report policy treats strictly contained periods as covered by the
outer period. Partial intersections cannot be subtracted without daily evidence.
"""
import hashlib
import json
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path

from sqlalchemy import bindparam, update
from sqlalchemy.orm import Session

from app.historical_ads_models import HistoricalAdFact as Fact, HistoricalImport
from app.historical_ads_parser import detect, normal

VERSION = 1
EXCLUDED = ('duplicate', 'contained', 'overlap')


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), default=str).encode('utf-8')).hexdigest()


class DedupAudit:
    def __init__(self, directory, stop):
        handle = tempfile.NamedTemporaryFile(prefix='ha-dedup-', suffix='.sqlite', dir=directory, delete=False)
        self.path = Path(handle.name)
        handle.close()
        self.db = sqlite3.connect(self.path)
        self.db.execute('PRAGMA journal_mode=OFF')
        self.db.execute('PRAGMA cache_size=-8192')
        self.db.execute('PRAGMA temp_store=FILE')
        self.db.execute('CREATE TABLE rows (line INTEGER PRIMARY KEY, identity TEXT, fingerprint TEXT, '
                        'start TEXT, end TEXT, reliable INTEGER, metrics TEXT, status TEXT DEFAULT \'included\', reference INTEGER)')
        self.stop = stop
        self.mapping = None
        self.missing_product = 0
        self.missing_scope = 0

    def check(self):
        if self.stop.is_set():
            raise InterruptedError()

    def add(self, line, value, headers, settings):
        self.check()
        if self.mapping is None:
            self.mapping = detect(headers, settings.get('mapping'))
            self.product_columns = [(normal(h),str(i)) for i,h in enumerate(headers)
                                    if (normal(h).startswith('推广的商品') or normal(h).startswith('advertisedproduct'))
                                    and i not in self.mapping.values()]
        original = value['details']
        # Product titles distinguish e.g. Black/Gray when both ASIN and SKU are blank.
        product_name = original.get(str(self.mapping.get('product_name', -1)), '')
        product = [value['asin'], value['seller_sku']]
        if not any(product):
            product += [product_name]
            # Keep available product descriptors; do not collapse variants/categories.
            product += [(name, original.get(i, '')) for name,i in self.product_columns]
            if not product_name:
                self.missing_product += 1
        if (value['marketplace'] == 'UNSPECIFIED'
                or not (value['campaign_id'] or value['campaign'])
                or not (value['ad_group_id'] or value['ad_group'])):
            self.missing_scope += 1
        identity = [value[k] for k in ('account', 'marketplace', 'currency', 'term_key', 'term_kind')]
        identity += [('id', value['campaign_id']) if value['campaign_id'] else ('name', value['campaign']),
                     ('id', value['ad_group_id']) if value['ad_group_id'] else ('name', value['ad_group']), product]
        # Compare every source field, including halo/new-customer metrics, not only headline sums.
        reliable = bool(any((value['asin'], value['seller_sku'])) and value['term']
                        and (value['campaign_id'] or value['campaign'])
                        and (value['ad_group_id'] or value['ad_group'])
                        and value['marketplace'] != 'UNSPECIFIED')
        metrics=json.dumps([value[k] for k in ('impressions','clicks','spend','purchases','sales','units')],default=str)
        self.db.execute('INSERT INTO rows (line, identity, fingerprint, start, end, reliable,metrics) VALUES (?,?,?,?,?,?,?)',
                        (line, digest(identity), digest(original), value['start'], value['end'], int(reliable),metrics))

    def finish(self, engine, identifier):
        self.check()
        self.db.execute('CREATE INDEX fingerprint_idx ON rows (fingerprint,line)')
        self.db.execute("UPDATE rows AS r SET status='duplicate', reference=(SELECT min(line) FROM rows s "
                        "WHERE s.fingerprint=r.fingerprint) WHERE line>(SELECT min(line) FROM rows s "
                        "WHERE s.fingerprint=r.fingerprint)")
        self.db.execute('CREATE INDEX identity_idx ON rows (identity,start,end,line)')
        # Same object, strictly nested interval: the outer cumulative record wins.
        # Equal periods with different source values are conflicts, never "latest wins".
        outer_identity = outer_start = outer_end = outer_line = None
        outer_metrics = None
        for identity, start, end_day, line, reliable, metrics in self.db.execute(
                "SELECT identity,start,end,line,reliable,metrics FROM rows WHERE status='included' "
                "ORDER BY identity,start,end DESC,line"):
            self.check()
            metrics=[Decimal(str(v)) if v is not None else None for v in json.loads(metrics)]
            if (reliable and identity == outer_identity and end_day <= outer_end
                    and (start, end_day) != (outer_start, outer_end)
                    and all(a is None or b is None or a>=b for a,b in zip(outer_metrics,metrics))):
                self.db.execute("UPDATE rows SET status='contained', reference=? WHERE line=?", (outer_line, line))
            elif identity != outer_identity or end_day > outer_end:
                outer_identity, outer_start, outer_end, outer_line = identity, start, end_day, line
                outer_metrics=metrics
        current = None
        first = end = first_line = None
        count = 0
        groups = 0

        def hold():
            nonlocal groups
            if count > 1:
                self.db.execute("UPDATE rows SET status='overlap',reference=? WHERE identity=? "
                                "AND start>=? AND start<=? AND status='included'",
                                (first_line, current, first, end))
                groups += 1

        cursor = self.db.execute("SELECT identity,start,end,line FROM rows WHERE status='included' "
                                 "ORDER BY identity,start,end,line")
        for identity, start, finish, line in cursor:
            self.check()
            if identity != current or start > end:
                hold()
                current, first, end, first_line, count = identity, start, finish, line, 1
            else:
                count += 1
                end = max(end, finish)
        hold()
        counts = dict(self.db.execute('SELECT status,count(*) FROM rows GROUP BY status'))
        summary = {'version': VERSION, 'included_rows': counts.get('included', 0),
                   'duplicate_rows': counts.get('duplicate', 0), 'contained_rows':counts.get('contained', 0),
                   'overlap_rows': counts.get('overlap', 0),
                   'overlap_groups': groups, 'missing_product_rows': self.missing_product,
                   'missing_scope_rows': self.missing_scope,
                   'policy': 'prefer_containing_period_and_hold_partial_overlap'}
        # Bounded writes and persistent progress; the import stays processing until all decisions exist.
        statement = update(Fact.__table__).where(Fact.import_id == identifier,
                    Fact.row_number == bindparam('source_line')).values(
                    dedup_status=bindparam('decision'), dedup_reference=bindparam('reference_line'))
        cursor = self.db.execute("SELECT line,status,reference FROM rows WHERE status!='included' ORDER BY line")
        while items := cursor.fetchmany(2000):
            self.check()
            with Session(engine) as session, session.begin():
                batch = session.get(HistoricalImport, identifier)
                if batch.status != 'processing':
                    raise InterruptedError()
                session.execute(statement, [{'source_line': r, 'decision': status, 'reference_line': ref}
                                             for r, status, ref in items])
        return summary

    def close(self):
        self.db.close()
        self.path.unlink(missing_ok=True)
