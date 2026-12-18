import json
from uuid import uuid4

from sqlalchemy.orm import Session

from test_auth import accounts, member
from app.keyword_rankings import KeywordSnapshot, Parameters
from app.monitor_engine import now
from app.competitor_monitor_models import MonitorDiscovery


def test_all_research_records_default_to_mine_and_filter_team_by_account(accounts):
    admin, _, engine, _ = accounts
    alice, a = member(accounts, 'alice')
    bob, b = member(accounts, 'bob')
    cases = [
        ('/api/market-insights', '/studies', {'title': '市场记录', 'marketplace': 'US'}),
        ('/api/category-research', '/studies', {'title': '品类记录', 'keywords': ['carport'], 'sources': ['web']}),
        ('/api/competitor-monitor', '/targets', {'title': '监控记录', 'url': 'https://www.walmart.com/ip/123', 'postal_code': '10001'}),
        ('/api/competitor-monitor/discoveries', '', {'brands': ['COBIZI'], 'keywords': ['carport']}),
    ]
    for base, path, body in cases:
        first = alice.post(base+path, json=body)
        second = bob.post(base+path, json=body)
        assert first.status_code in (201, 202), first.text
        assert second.status_code in (201, 202), second.text
        first_id, second_id = first.json()['id'], second.json()['id']
        assert [row['id'] for row in alice.get(base+path).json()] == [first_id]
        assert [row['id'] for row in bob.get(base+path+'?owner_id='+a['id']).json()] == [second_id]
        team = base+('/team/studies?' if 'category-research' in base else path+'?scope=team&')
        assert {row['id'] for row in bob.get(team).json()} == {first_id, second_id}
        assert [row['id'] for row in bob.get(team+'owner_id='+a['id']).json()] == [first_id]
        assert bob.get(team+'owner_id=missing').json() == []
        owners = bob.get(base+'/record-owners')
        assert owners.status_code == 200, owners.text
        assert {row['id'] for row in owners.json()} == {a['id'], b['id']}
        assert set(owners.json()[0]) == {'id', 'name', 'username'}

    # All keyword records are shared, including ones older than the first page.
    with Session(engine) as session, session.begin():
        for user, count, timestamp in [(a, 2, '2026-11-01'), (b, 35, '2026-12-01')]:
            for _ in range(count):
                session.add(KeywordSnapshot(id=str(uuid4()), owner_id=user['id'], author=user['username'],
                    signature=str(uuid4()), parameters=json.dumps(Parameters(asin='B012345678', marketplace='US').model_dump()),
                    shared=False, created_at=timestamp))
    base = '/api/keyword-rankings'
    assert len(bob.get(base+'/snapshots?owner_id='+a['id']).json()['items']) == 30
    result = bob.get(base+'/snapshots?scope=team&owner_id='+a['id']).json()
    assert len(result['items']) == 2 and not result['has_more']
    assert all(row['owner_id'] == a['id'] and row['shared'] and not row['can_edit'] for row in result['items'])
    assert len(bob.get(base+'/snapshots?scope=team&owner_id='+b['id']+'&offset=30').json()['items']) == 5
    assert {row['id'] for row in bob.get(base+'/record-owners').json()} == {a['id'], b['id']}
    assert admin.get('/api/market-insights/studies').json() == []


def test_discovery_team_read_does_not_allow_control_or_import(accounts):
    _, _, engine, _ = accounts
    alice, a = member(accounts, 'alice')
    bob, _ = member(accounts, 'bob')
    base = '/api/competitor-monitor/discoveries'
    created = alice.post(base, json={'brands': ['COBIZI'], 'keywords': ['carport']}).json()
    path = base+'/'+created['id']
    with Session(engine) as session, session.begin():
        row = session.get(MonitorDiscovery, created['id'])
        row.result = json.dumps({'browser_session': {'private': 'session'},
            'verification': {'challenge_id': str(uuid4())}, 'items': []})
    assert bob.get(path).status_code == 404
    shared = bob.get(path+'?scope=team').json()
    assert shared['owner_id'] == a['id'] and shared['can_manage'] is False
    assert 'browser_session' not in shared['result'] and 'verification' not in shared['result']
    assert bob.get(path+'/export?scope=team').status_code == 200
    assert bob.post(path+'/control?scope=team', json={'action': 'cancel'}).status_code == 404
    assert bob.post(path+'/import?scope=team', json={'item_ids': ['123']}).status_code == 404
    assert alice.get(path).json()['can_manage'] is True
