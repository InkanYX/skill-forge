import json
from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.sales_analysis import SalesFact, SalesReport
from app.material_registry import MaterialRecord
from app.sales_registry_sync import refresh_attribution
from test_auth import accounts, member
from test_sales_analysis import BASE, ROW, link, commit, analyze
from test_material_corrections import upload, check, save
from test_material_sales_corrections import owner, body, check as check_sales, save as save_sales

MATERIAL = '/api/material-registry'


def snapshot(engine):
    with Session(engine) as session:
        return {
            'facts': {r.id: {k: getattr(r, k) for k in ('id', 'import_id', 'identity', 'start', 'end', 'row_number', 'content', 'metrics')} for r in session.scalars(select(SalesFact))},
            'reports': {r.id: {k: getattr(r, k) for k in ('owner_id', 'author', 'shared', 'archived', 'family', 'file_hash', 'payload', 'metadata_json', 'start', 'end', 'account', 'marketplace', 'status')} for r in session.scalars(select(SalesReport))}}


def facts(client):
    return client.get(BASE+'/facts').json()['items']


def test_single_correction_refreshes_private_business_ads_and_permissions(accounts):
    admin, _, engine, _ = accounts
    relation = link(admin)
    alice, _ = member(accounts, 'alice'); bob, _ = member(accounts, 'bob')
    commit(alice, shared=False); commit(alice, ads=True, shared=False)
    original = snapshot(engine)
    changed = admin.put(MATERIAL+'/records/'+relation['id'], json={'revision': 1, 'data': relation['data'] | {'sales': '乙', 'team': '新团队', 'link_name': '修正链接'}})
    assert changed.status_code == 200, changed.text
    for fact in facts(alice):
        assert fact['attribution']['dimensions']['sales'] == '乙'
        assert fact['attribution']['dimensions']['link_name'] == '修正链接'
        assert fact['revision'] == 2
        assert fact['audit'][-1]['action'] == 'registry_sync'
        assert fact['audit'][-1]['before']['dimensions']['sales'] == '甲'
    assert snapshot(engine) == original
    assert analyze(alice)['totals']['sales'] == 100.1
    assert analyze(alice, kind='ads')['totals']['spend'] == 5.1
    assert analyze(bob)['rows'] == 0
    assert '乙' in alice.get(BASE+'/options').json()['fields']['sales']
    assert '甲' not in alice.get(BASE+'/options').json()['fields']['sales']
    assert admin.put(MATERIAL+'/records/'+relation['id'], json={'revision': 2, 'data': changed.json()['data']}).status_code == 200
    assert all(f['revision'] == 2 for f in facts(alice))


def test_batch_sales_and_spreadsheet_sync_selected_relations(accounts):
    client, _, engine, _ = accounts
    a = link(client); b = link(client, asin='B000000002', seller_sku='Other', sales='丙')
    commit(client, [ROW, ['P2', 'B000000002', 'Other', 1, 1, 1, '$20', 1]])
    target = owner(client)
    payload = body([a], target); preview = check_sales(client, payload)
    assert save_sales(client, payload, preview).status_code == 200
    rows = {f['data']['seller_sku']: f for f in facts(client)}
    assert rows['Online-M']['attribution']['dimensions']['sales'] == '乙'
    assert rows['Other']['attribution']['dimensions']['sales'] == '丙'
    p = upload(client, ['记录ID', '记录版本', 'online_sku', '销售'], [[b['id'], 1, '', '丁']])
    c = check(client, p)
    assert save(client, p, c).status_code == 200
    rows = {f['data']['seller_sku']: f for f in facts(client)}
    assert rows['Other']['attribution']['dimensions']['sales'] == '丁'
    assert analyze(client)['totals']['sales'] == 120.1


def test_manual_choices_rederive_current_dimensions_and_invalid_choices_clear(accounts):
    client, _, _, _ = accounts
    relation = link(client)
    product = client.post(MATERIAL+'/records/products', json={'data': {'spu': 'SPC000001', 'size': '3x6', 'product_type': '车棚'}}).json()
    commit(client)
    f = facts(client)[0]
    assert client.put(BASE+'/facts/'+f['id']+'/resolve', json={'revision': f['revision'], 'link_id': relation['id'], 'product_id': product['id']}).status_code == 200
    result = client.put(MATERIAL+'/records/'+relation['id'], json={'revision': 1, 'data': relation['data'] | {'sales': '乙'}})
    assert result.status_code == 200
    f = facts(client)[0]
    assert f['attribution']['selected_link'] == relation['id']
    assert f['attribution']['selected_product'] == product['id']
    assert f['attribution']['dimensions']['sales'] == '乙'
    assert client.post(MATERIAL+'/bulk', json={'ids': [product['id']], 'action': 'delete'}).status_code == 200
    f = facts(client)[0]
    assert f['attribution']['selected_product'] == '' and 'size' not in f['attribution']['dimensions']
    assert client.post(MATERIAL+'/bulk', json={'ids': [relation['id']], 'action': 'delete'}).status_code == 200
    assert facts(client)[0]['attribution']['status'] == 'unmatched'
    assert facts(client)[0]['attribution']['selected_link'] == ''
    assert client.post(MATERIAL+'/bulk', json={'ids': [relation['id']], 'action': 'restore'}).status_code == 200
    assert facts(client)[0]['attribution']['dimensions']['sales'] == '乙'


def test_sync_does_not_import_excluded_sales_or_change_uploader_selection(accounts):
    client, _, engine, _ = accounts
    first = link(client); second = link(client, asin='B000000002', seller_sku='Other', sales='乙')
    batch = commit(client, [ROW, ['P2', 'B000000002', 'Other', 1, 1, 1, '$20', 1]], selected_sales=['甲'])
    original = snapshot(engine)
    assert client.put(MATERIAL+'/records/'+first['id'], json={'revision': 1, 'data': first['data'] | {'sales': '乙'}}).status_code == 200
    assert len(facts(client)) == 1 and facts(client)[0]['attribution']['dimensions']['sales'] == '乙'
    assert snapshot(engine) == original
    assert analyze(client)['totals']['sales'] == 100.1
    with Session(engine) as session:
        assert json.loads(session.get(SalesReport, batch['id']).metadata_json)['selected_sales'] == ['甲']


def test_sync_failure_rolls_back_relationship_and_audit(accounts):
    client, _, engine, _ = accounts
    relation = link(client); commit(client)
    with patch('app.sales_registry_sync.sync_material_changes', side_effect=RuntimeError('sync failed')):
        with pytest.raises(RuntimeError):
            client.put(MATERIAL+'/records/'+relation['id'], json={'revision': 1, 'data': relation['data'] | {'sales': '乙'}})
    with Session(engine) as session:
        row = session.get(MaterialRecord, relation['id'])
        assert row.revision == 1 and json.loads(row.content)['sales'] == '甲'
    assert facts(client)[0]['attribution']['dimensions']['sales'] == '甲'


def test_one_time_backfill_is_idempotent_and_repairs_manual_snapshots(accounts):
    client, _, engine, _ = accounts
    relation = link(client); commit(client)
    f = facts(client)[0]
    assert client.put(BASE+'/facts/'+f['id']+'/resolve', json={'revision': 1, 'link_id': relation['id']}).status_code == 200
    original = snapshot(engine)
    with Session(engine) as session, session.begin():
        from app.material_registry import apply_values
        row = session.get(MaterialRecord, relation['id'])
        apply_values(row, json.loads(row.content) | {'sales': '已更正销售'})
    with Session(engine) as session, session.begin():
        result = refresh_attribution(session, 'deployment-backfill')
        assert result['updated_facts'] == 1
    assert facts(client)[0]['attribution']['dimensions']['sales'] == '已更正销售'
    assert facts(client)[0]['attribution']['selected_link'] == relation['id']
    with Session(engine) as session, session.begin():
        assert refresh_attribution(session, 'deployment-backfill')['updated_facts'] == 0
    assert snapshot(engine) == original


def test_new_and_changed_product_dimensions_refresh_reports(accounts):
    client, _, _, _ = accounts
    link(client); commit(client)
    product = client.post(MATERIAL+'/records/products', json={'data': {'spu': 'SPC000001', 'size': '3x6', 'product_type': '车棚'}})
    assert product.status_code == 201
    assert facts(client)[0]['attribution']['dimensions']['size'] == '3x6'
    row = product.json()
    assert client.put(MATERIAL+'/records/'+row['id'], json={'revision': 1, 'data': row['data'] | {'size': '3x9'}}).status_code == 200
    assert facts(client)[0]['attribution']['dimensions']['size'] == '3x9'
