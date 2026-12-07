from test_auth import accounts, member
from test_material_registry import records
from test_sales_analysis import link

BASE = '/api/material-registry'


def owner(client, **patch):
    result = client.post(BASE+'/records/sales', json={'data': {'sales': '乙', 'sales_key': '销售-乙', 'department': '销售144部', 'team': '乙团队', 'group': '二组', **patch}})
    assert result.status_code == 201, result.text
    return result.json()


def body(rows, sales):
    return {'records': [{'id': r['id'], 'revision': r['revision']} for r in rows], 'sales_record_id': sales['id']}


def check(client, payload):
    response = client.post(BASE+'/sales-corrections/check', json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def save(client, payload, preview):
    return client.post(BASE+'/sales-corrections/confirm', json={**payload, 'token': preview['token']})


def test_batch_updates_selected_ownership_only_and_audits(accounts):
    client, _, _, _ = accounts
    a = link(client, team='旧团队'); b = link(client, seller_sku='Second'); untouched = link(client, seller_sku='Untouched')
    target = owner(client)
    payload = body([a, b], target); preview = check(client, payload)
    assert preview['counts'] == {'ready': 2}
    assert records(client, 'links')['items'][0]['revision'] == 1
    response = save(client, payload, preview)
    assert response.status_code == 200, response.text
    assert response.json() == {'updated': 2, 'skipped': 0}
    saved = {r['id']: r for r in records(client, 'links')['items']}
    for original in (a, b):
        row = saved[original['id']]
        assert row['revision'] == 2
        for key in ('sales', 'sales_key', 'department', 'team', 'group'):
            assert row['data'][key] == target['data'][key]
        for key in ('spu', 'sku', 'seller_sku', 'asin', 'account', 'marketplace', 'link_name'):
            assert row['data'][key] == original['data'][key]
        assert row['source']['sales_corrections'][0]['sales_record_id'] == target['id']
        history = client.get(BASE+'/records/'+row['id']+'/history').json()
        assert history[0]['action'] == 'sales_correct'
        assert history[0]['before']['data']['sales'] == '甲'
    assert saved[untouched['id']]['data'] == untouched['data']
    assert save(client, payload, preview).status_code == 409
    payload = body([saved[a['id']], saved[b['id']]], target)
    preview = check(client, payload)
    assert preview['counts'] == {'unchanged': 2}
    assert save(client, payload, preview).json() == {'updated': 0, 'skipped': 2}


def test_exact_master_selection_clears_old_hierarchy_and_rejects_stale_owner(accounts):
    client, _, _, _ = accounts
    a = link(client, team='旧团队', group='旧小组')
    owner(client)
    target = owner(client, sales_key='销售-乙b', department='销售143部', team='', group='')
    payload = body([a], target); preview = check(client, payload)
    assert preview['ownership']['sales_key'] == '销售-乙b'
    assert preview['empty_fields'] == ['团队', '小组']
    assert client.put(BASE+'/records/'+target['id'], json={'revision': target['revision'], 'data': target['data'] | {'team': '新团队'}}).status_code == 200
    assert save(client, payload, preview).status_code == 409
    preview = check(client, payload)
    assert save(client, payload, preview).status_code == 200
    row = records(client, 'links')['items'][0]
    assert row['data']['team'] == '新团队' and row['data']['group'] == ''


def test_permissions_missing_inactive_and_nonlink_targets(accounts):
    client, _, _, _ = accounts
    a = link(client); target = owner(client); payload = body([a], target)
    preview = check(client, payload)
    other, _ = member(accounts)
    assert other.get(BASE+'/sales-corrections/options').status_code == 200
    assert other.post(BASE+'/sales-corrections/check', json=payload).status_code == 200
    assert client.post(BASE+'/sales-corrections/check', json=body([target], target)).status_code == 409
    assert client.post(BASE+'/sales-corrections/check', json={**payload, 'sales_record_id': 'missing'}).status_code == 422
    incomplete = owner(client, sales_key='missing-name', sales='')
    assert client.post(BASE+'/sales-corrections/check', json=body([a], incomplete)).status_code == 422
    assert client.put(BASE+'/records/'+target['id'], json={'revision': 1, 'data': target['data'], 'active': False}).status_code == 200
    assert target['id'] not in [o['id'] for o in client.get(BASE+'/sales-corrections/options').json()]
    assert save(client, payload, preview).status_code == 422


def test_conflicting_result_and_stale_relation_are_atomic(accounts):
    client, _, _, _ = accounts
    a = link(client); b = link(client, sales='丙'); target = owner(client)
    payload = body([a, b], target); preview = check(client, payload)
    assert preview['counts'] == {'invalid': 2}
    assert save(client, payload, preview).status_code == 409
    assert {r['data']['sales'] for r in records(client, 'links')['items']} == {'甲', '丙'}
    payload = body([a], target); preview = check(client, payload)
    assert client.put(BASE+'/records/'+a['id'], json={'revision': 1, 'data': a['data'] | {'sales': '修改'}}).status_code == 200
    assert save(client, payload, preview).status_code == 409
    assert client.post(BASE+'/sales-corrections/check', json=body([b, b], target)).status_code == 422


def test_collision_with_unselected_relation_is_visible(accounts):
    client, _, _, _ = accounts
    a = link(client); target = owner(client)
    link(client, **{k: target['data'][k] for k in ('sales', 'sales_key', 'department', 'team', 'group')})
    payload = body([a], target); preview = check(client, payload)
    assert preview['counts'] == {'invalid': 1}
    assert save(client, payload, preview).status_code == 409
    assert next(r for r in records(client, 'links')['items'] if r['id'] == a['id'])['revision'] == 1
