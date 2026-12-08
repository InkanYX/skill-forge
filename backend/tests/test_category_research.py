import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import initialize_admin
from app.database import Base, CreationProject, make_engine
from app.main import create_app
from app.category_research import CategoryStudy, process_category_one, validate_demands, validate_matches
from app.category_sources import PublicReader, SourceError, SourceRedirect, collect_youtube, collect_web, evidence

PREFIX = '/api/category-research'
SETTINGS = {'title': '车棚品类', 'keywords': ['metal carport'], 'sources': ['youtube', 'web']}


@pytest.fixture
def research(tmp_path, monkeypatch):
    engine = make_engine(f'sqlite:///{(tmp_path / "research.db").as_posix()}')
    Base.metadata.create_all(engine)
    initialize_admin(engine, 'admin', 'temporary-password')
    app = create_app(tmp_path / 'data', db_url=str(engine.url), enable_auth=True, start_image_worker=False)
    store = app.state.image_configs
    monkeypatch.setattr(store, 'resolve_text', lambda owner: ('https://model.example/v1', 'secret', 'text-model'))
    with TestClient(app) as client:
        assert client.post('/api/auth/login', json={'username': 'admin', 'password': 'temporary-password'}).status_code == 200
        client.post('/api/auth/password', json={'current_password': 'temporary-password', 'new_password': 'changed-password'})
        yield client, engine, store, app
    engine.dispose()


def sample():
    return evidence('youtube', 'https://www.youtube.com/watch?v=abcdefghijk', 'Assembly is very difficult and the instructions are confusing.',
                    'Carport owner review', datetime.now(timezone.utc).isoformat(), parent='abcdefghijk', kind='comment')


def report(row):
    return {'summary': '安装是样本中的关注点。', 'demands': [{'title': '安装便利', 'kind': 'pain',
        'explanation': '用户希望更易理解的安装过程。', 'severity': 'high',
        'mentions': [{'evidence_id': row['id'], 'sentiment': 'negative', 'quote': 'Assembly is very difficult'}]}], 'limitations': []}


def collected(research):
    client, engine, store, _ = research
    study = client.post(PREFIX + '/studies', json=SETTINGS).json()
    assert client.post(PREFIX + '/studies/' + study['id'] + '/actions', json={'action': 'collect'}).status_code == 202
    item = sample()
    assert process_category_one(store, collectors={name: lambda _: ([item], {'status': 'succeeded'}) for name in ('youtube', 'web')})
    return study['id'], item


def test_collect_deduplicates_and_never_automatically_reissues(research):
    client, _, store, _ = research
    identifier, item = collected(research)
    detail = client.get(PREFIX + '/studies/' + identifier).json()
    assert detail['status'] == 'collected' and detail['evidence_count'] == 1
    assert len(detail['data']['source_results']) == 2
    assert client.post(PREFIX + '/studies/' + identifier + '/actions', json={'action': 'collect'}).status_code == 409
    assert not process_category_one(store)


def test_category_analysis_excludes_product_and_counts_are_server_derived(research):
    client, _, store, _ = research
    identifier, item = collected(research)
    assert client.post(PREFIX + '/studies/' + identifier + '/actions', json={'action': 'analyze'}).status_code == 202
    seen = []
    def analyze(action, payload):
        seen.append(payload)
        assert action == 'analyze' and 'product_information' not in payload
        return report(item)
    process_category_one(store, analyzer=analyze)
    detail = client.get(PREFIX + '/studies/' + identifier).json()
    assert detail['status'] == 'ready'
    demand = detail['data']['report']['demands'][0]
    assert demand['mentions_count'] == demand['sample_count'] == demand['discussion_count'] == 1
    assert demand['sentiment_counts']['negative'] == 1
    assert seen


def test_bogus_citations_do_not_replace_previous_report(research):
    client, _, store, _ = research
    identifier, item = collected(research)
    path = PREFIX + '/studies/' + identifier
    client.post(path + '/actions', json={'action': 'analyze'})
    process_category_one(store, analyzer=lambda *_: report(item))
    before = client.get(path).json()['data']['report']
    bad = report(item)
    bad['demands'][0]['mentions'][0]['quote'] = 'Invented quotation never mentioned'
    client.post(path + '/actions', json={'action': 'analyze'})
    process_category_one(store, analyzer=lambda *_: bad)
    after = client.get(path).json()
    assert after['status'] == 'failed' and after['data']['report'] == before


def test_source_failure_retains_other_evidence(research):
    client, _, store, _ = research
    study = client.post(PREFIX + '/studies', json=SETTINGS).json()
    client.post(PREFIX + '/studies/' + study['id'] + '/actions', json={'action': 'collect'})
    def fail(_):
        raise SourceError('管理员尚未配置 YouTube API Key。')
    process_category_one(store, collectors={'youtube': fail, 'web': lambda _: ([sample()], {'status': 'succeeded'})})
    result = client.get(PREFIX + '/studies/' + study['id']).json()
    assert result['status'] == 'collected' and result['evidence_count'] == 1
    assert result['data']['source_results']['youtube']['status'] == 'failed'


def test_private_studies_and_product_matching_permissions(research):
    client, engine, store, app = research
    identifier, item = collected(research)
    path = PREFIX + '/studies/' + identifier
    client.post(path + '/actions', json={'action': 'analyze'})
    process_category_one(store, analyzer=lambda *_: report(item))
    user = client.get('/api/auth/me').json()['user']
    product_id = str(uuid4())
    with Session(engine) as session, session.begin():
        session.add(CreationProject(id=product_id, owner_id=user['id'], kind='product', title='我们的车棚',
                    content=json.dumps({'goal': 'Includes numbered assembly parts.'}), created_at='2026-12-07', updated_at='2026-12-07'))
    assert client.post(path + '/actions', json={'action': 'adapt', 'product_id': product_id}).status_code == 202
    def match(_, payload):
        assert 'Includes numbered assembly parts.' in payload['product_information']
        return {'summary': '可围绕配件标记解释安装。', 'matches': [{'demand_id': 'demand-1', 'fit': 'supported',
            'claim': '配件编号便于识别', 'product_quote': 'Includes numbered assembly parts.', 'recommendation': '展示编号细节，不能承诺安装时间。'}]}
    process_category_one(store, analyzer=match)
    assert client.get(path).json()['data']['adaptation']['product']['id'] == product_id
    issued = client.post('/api/admin/users', json={'username': 'other'}).json()
    with TestClient(app) as other:
        other.post('/api/auth/login', json={'username': 'other', 'password': issued['temporary_password']})
        other.post('/api/auth/password', json={'current_password': issued['temporary_password'], 'new_password': 'other-password'})
        assert other.get(PREFIX + '/studies').json() == []
        assert other.get(path).status_code == 404
        assert other.post(path + '/actions', json={'action': 'analyze'}).status_code == 404


def test_action_validation_and_origin_gate(research):
    client, _, _, app = research
    with TestClient(app) as anonymous:
        assert anonymous.get(PREFIX + '/studies').status_code == 401
    assert client.post(PREFIX + '/studies', json=SETTINGS, headers={'Origin': 'https://evil.example'}).status_code == 403
    assert client.post(PREFIX + '/studies', json={**SETTINGS, 'keywords': [' ']}).status_code == 422
    assert client.post(PREFIX + '/studies', json={**SETTINGS, 'sources': ['sellersprite']}).status_code == 422
    study = client.post(PREFIX + '/studies', json=SETTINGS).json()
    path = PREFIX + '/studies/' + study['id'] + '/actions'
    assert client.post(path, json={'action': 'analyze'}).status_code == 422
    assert client.post(path, json={'action': 'adapt', 'product_id': str(uuid4())}).status_code == 422
    assert client.post(path, json={'action': 'collect'}).status_code == 202
    assert client.post(path, json={'action': 'collect'}).status_code == 409


def test_team_research_read_copy_and_owner_only_mutations(research):
    client, engine, store, app = research
    identifier, item = collected(research)
    path = PREFIX + '/studies/' + identifier
    client.post(path + '/actions', json={'action': 'analyze'})
    process_category_one(store, analyzer=lambda *_: report(item))
    issued = client.post('/api/admin/users', json={'username': 'research-reader'}).json()
    with TestClient(app) as other:
        other.post('/api/auth/login', json={'username': 'research-reader', 'password': issued['temporary_password']})
        other.post('/api/auth/password', json={'current_password': issued['temporary_password'], 'new_password': 'reader-password'})
        assert other.get(PREFIX + '/studies').json() == []
        shared_path = PREFIX + '/team/studies/' + identifier
        listing = other.get(PREFIX + '/team/studies').json()
        assert any(x['id'] == identifier and x['author_name'] and not x['is_mine'] for x in listing)
        shared = other.get(shared_path).json()
        assert shared['data']['evidence'][0]['id'] == item['id']
        assert shared['data']['report']['demands'][0]['mentions_count'] == 1
        assert other.get(path).status_code == 404
        assert other.delete(path).status_code == 404
        assert other.post(path + '/actions', json={'action': 'analyze'}).status_code == 404
        copied = other.post(shared_path + '/copy', json={}).json()
        assert copied['id'] != identifier and copied['status'] == 'ready' and copied['action'] == ''
        assert copied['data']['copied_from']['id'] == identifier
        assert copied['data']['report'] == shared['data']['report']
        assert client.get(PREFIX + '/studies/' + copied['id']).status_code == 404
        assert other.delete(PREFIX + '/studies/' + copied['id']).status_code == 200
        assert client.get(path).json()['status'] == 'ready'
        client.delete(path)
        assert other.get(shared_path).status_code == 404
        assert other.post(shared_path + '/copy', json={}).status_code == 404
        assert all(x['id'] != identifier for x in other.get(PREFIX + '/team/studies').json())
    with TestClient(app) as anonymous:
        assert anonymous.get(PREFIX + '/team/studies').status_code == 401
        assert anonymous.post(PREFIX + '/team/studies/' + identifier + '/copy', json={}).status_code == 401


def test_team_copy_does_not_schedule_work_or_transfer_pending_inputs(research):
    client, engine, store, _ = research
    identifier, _ = collected(research)
    with Session(engine) as session, session.begin():
        row = session.get(CategoryStudy, identifier)
        data = json.loads(row.content)
        data.update(pending_sources=['reddit'], pending_product={'facts': 'not ready for sharing'},
                    collection_round='pending-round')
        data['source_results']['reddit'] = {'status': 'running', 'phase': 'verification_required'}
        row.content = json.dumps(data)
        row.status, row.action = 'running', 'collect'
    shared_path = PREFIX + '/team/studies/' + identifier
    shared = client.get(shared_path).json()
    assert 'pending_product' not in shared['data']
    response = client.post(shared_path + '/copy', json={})
    assert response.status_code == 201
    copied = response.json()
    assert copied['status'] == 'collected' and not copied['action']
    assert not {'pending_sources', 'pending_product', 'collection_round'} & copied['data'].keys()
    assert copied['data']['source_results']['reddit']['status'] == 'partial'
    assert client.get(PREFIX + '/studies/' + identifier).json()['status'] == 'running'


def test_new_keys_encrypted_admin_only_and_not_echoed(research):
    client, engine, _, _ = research
    for provider in ('youtube', 'brave'):
        secret = 'test-' + provider + '-secret'
        reply = client.put('/api/admin/center/integrations/' + provider,
                           json={'revision': 0, 'enabled': True, 'api_key': secret})
        assert reply.status_code == 200
        result = client.get('/api/admin/center/integrations')
        assert secret not in result.text
        status = client.get(PREFIX + '/services').json()
        assert status[provider]
        from app.database import AdminIntegration
        with Session(engine) as session:
            assert secret not in session.get(AdminIntegration, provider).encrypted_key


def test_quote_validation_and_unverified_claim_suppression():
    item = sample()
    result = validate_demands(report(item), [item])
    bad = report(item)
    bad['demands'][0]['mentions'].append({'evidence_id': item['id'], 'sentiment': 'negative', 'quote': 'invented duplicate quote'})
    with pytest.raises(ValueError):
        validate_demands(bad, [item])
    match = {'summary': '', 'matches': [{'demand_id': 'demand-1', 'fit': 'verify', 'claim': 'easy assembly',
                                       'product_quote': '', 'recommendation': '待核实'}]}
    assert validate_matches(match, result, 'steel frame')['matches'][0]['claim'] == ''
    match['matches'][0].update(fit='supported', product_quote='easy assembly')
    with pytest.raises(ValueError):
        validate_matches(match, result, 'steel frame')


def test_repeated_quotes_count_once_and_merge_sentiment():
    item = sample()
    item['text'] += ' The frame is sturdy.'
    value = report(item)
    value['demands'][0]['mentions'] += [
        {'evidence_id': item['id'], 'sentiment': 'positive', 'quote': 'The frame is sturdy'},
        value['demands'][0]['mentions'][0].copy(),
    ]
    result = validate_demands(value, [item])
    demand = result['demands'][0]
    assert len(demand['mentions']) == demand['mentions_count'] == demand['discussion_count'] == 1
    assert demand['sample_ratio'] == 1
    assert demand['source_counts'] == {'youtube': 1}
    assert demand['sentiment_counts'] == {'positive': 0, 'negative': 0, 'neutral': 0, 'mixed': 1}
    assert demand['mentions'][0]['sentiment'] == 'mixed'
    assert '合并 2 条' in result['method']


def test_duplicate_analysis_finishes_and_is_not_automatically_reissued(research):
    client, _, store, _ = research
    identifier, item = collected(research)
    path = PREFIX + '/studies/' + identifier
    value = report(item)
    value['demands'][0]['mentions'] *= 2
    client.post(path + '/actions', json={'action': 'analyze'})
    assert process_category_one(store, analyzer=lambda *_: value)
    detail = client.get(path).json()
    assert detail['status'] == 'ready' and not detail['error']
    assert detail['data']['report']['demands'][0]['mentions_count'] == 1
    assert not process_category_one(store)


def test_youtube_only_records_comment_text_and_date(monkeypatch):
    import app.category_sources as sources
    monkeypatch.setattr(sources, 'source_key', lambda _: 'private-test-key')
    class Reader:
        def json(self, url):
            if '/videos?' in url:
                return {'items': []}
            if '/search?' in url:
                return {'items': [{'id': {'videoId': 'abcdefghijk'}, 'snippet': {'title': 'Review'}}]}
            return {'items': [{'snippet': {'topLevelComment': {'id': 'comment1', 'snippet': {
                'textOriginal': 'Assembly is hard.', 'publishedAt': datetime.now(timezone.utc).isoformat(),
                'authorDisplayName': 'Private name', 'authorProfileImageUrl': 'private-avatar'}}}}]}
    rows, info = collect_youtube(Reader(), {'keywords': ['carport'], 'days': 365, 'market': 'US',
        'language': 'en', 'video_limit': 1, 'comments_per_video': 30})
    assert len(rows) == 1 and info['calls'] == 3
    assert 'Private name' not in json.dumps(rows) and 'private-test-key' not in json.dumps(rows)


def test_reader_respects_robots_and_blocks_social_platforms(monkeypatch):
    reader = PublicReader()
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        return b'User-agent: *\nDisallow: /', 'text/plain', url
    monkeypatch.setattr(reader, 'get', get)
    try:
        with pytest.raises(SourceError):
            reader.page('https://forum.example/thread')
        assert calls == ['https://forum.example/robots.txt']
        with pytest.raises(SourceError):
            reader.page('https://www.facebook.com/public-post')
        assert len(calls) == 2  # Facebook is attempted, but its robots rules still apply.
    finally:
        reader.close()


def test_public_reader_rejects_private_dns_before_request(monkeypatch):
    import app.model_configs as configs
    monkeypatch.setattr(configs.socket, 'getaddrinfo', lambda *_args, **_kwargs: [(2, 1, 6, '', ('127.0.0.1', 443))])
    reader = PublicReader()
    try:
        with pytest.raises(SourceError):
            reader.get('https://attacker.example/internal')
    finally:
        reader.close()


def test_search_snippets_are_not_saved_and_old_pages_are_excluded(monkeypatch):
    import app.category_sources as sources
    monkeypatch.setattr(sources, 'discover', lambda *_: (['https://forum.example/old', 'https://new.example/thread'], 'test'))
    monkeypatch.setattr(sources, 'alternative_discover', lambda *_: [])
    class Reader:
        def page(self, url):
            return {'url': url, 'text': 'actual carport page text', 'title': 'Discussion',
                    'published_at': '2000-01-01' if 'old' in url else ''}
    rows, result = collect_web(Reader(), {'seed_urls': [], 'keywords': ['carport'], 'market': 'US', 'days': 365, 'page_limit': 5})
    assert len(rows) == 1 and rows[0]['url'] == 'https://new.example/thread'
    assert any(p['status'] == 'skipped' and '/old' in p['url'] for p in result['pages'])


def test_mcp_partial_failure_keeps_success_and_billing(research, monkeypatch):
    from app.category_research import collect_amazon
    from app.sellersprite import ResearchError
    import app.sellersprite as sellersprite
    import app.admin_policy as policy
    calls = []
    class Client:
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def call(self, name, args):
            calls.append(args)
            if len(calls) > 1:
                raise ResearchError('Uncertain timeout', uncertain=True)
            return {'reviews': [{'reviewId': 'sample-review', 'content': 'The assembly instructions are difficult.', 'star': 2}],
                    'billing': {'chargedUnits': 1}}
    monkeypatch.setattr(sellersprite, 'SellerSpriteClient', Client)
    monkeypatch.setattr(policy, 'reserve_attempt', lambda *_: None)
    rows, result = collect_amazon({'asins': ['B012345678'], 'market': 'DE'}, research[1], 'test-owner', 'test-study')
    assert len(rows) == 1 and rows[0]['url'].startswith('https://www.amazon.de/')
    assert result['status'] == 'partial' and result['billing'] == [{'chargedUnits': 1}]
    assert len(calls) == 2 and result['warnings']


def test_youtube_paginates_old_videos_and_backfills_disabled_comments(monkeypatch):
    import app.category_sources as sources
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.setattr(sources, 'source_key', lambda _: 'private-test-key')
    calls = []
    class Reader:
        def json(self, url):
            calls.append(url)
            params = parse_qs(urlsplit(url).query)
            if '/videos?' in url:
                return {'items': []}
            if '/search?' in url:
                assert 'publishedAfter' not in params
                return {'items': [{'id': {'videoId': x}, 'snippet': {'title': 'Old carport video'}}
                                  for x in ('disabled123', 'abcdefghijk', 'zyxwvutsrqp')]}
            if params['videoId'] == ['disabled123']:
                raise SourceError('HTTP 403（该视频关闭了评论）')
            second = 'pageToken' in params
            text = ('page two ' if second else 'page one ') + params['videoId'][0]
            item = {'snippet': {'topLevelComment': {'id': text, 'snippet': {'textOriginal': text,
                    'publishedAt': datetime.now(timezone.utc).isoformat()}}}}
            return {'items': [item], **({} if second else {'nextPageToken': 'next'})}
    rows, info = collect_youtube(Reader(), {'keywords': ['carport'], 'days': 365, 'market': 'US',
        'language': 'en', 'video_limit': 2, 'comments_per_video': 10})
    assert len(rows) == 4 and info['calls'] == 7
    assert info['attempted'] == 3 and info['succeeded'] == 2
    assert [x['pages'] for x in info['videos']] == [0, 2, 2]
    assert 'private-test-key' not in json.dumps(info)


def test_youtube_fatal_quota_stops_without_retries(monkeypatch):
    import app.category_sources as sources
    monkeypatch.setattr(sources, 'source_key', lambda _: 'private-test-key')
    calls = []
    class Reader:
        def json(self, url):
            calls.append(url)
            if '/videos?' in url:
                return {'items': []}
            if '/search?' in url:
                return {'items': [{'id': {'videoId': x}} for x in ('abcdefghijk', 'zyxwvutsrqp')]}
            raise SourceError('YouTube quota exceeded', fatal=True)
    rows, info = collect_youtube(Reader(), {'keywords': ['carport'], 'days': 365, 'market': 'US',
        'language': 'en', 'video_limit': 2, 'comments_per_video': 100})
    assert not rows and info['status'] == 'empty' and len(calls) == 3


def test_youtube_prioritizes_videos_with_real_discussion(monkeypatch):
    import app.category_sources as sources
    from urllib.parse import parse_qs, urlsplit
    monkeypatch.setattr(sources, 'source_key', lambda _: 'private-test-key')
    selected = []
    class Reader:
        def json(self, url):
            if '/search?' in url:
                return {'items': [{'id': {'videoId': x}} for x in ('abcdefghijk', 'zyxwvutsrqp')]}
            if '/videos?' in url:
                return {'items': [{'id': 'abcdefghijk', 'statistics': {'commentCount': '1'},
                                  'snippet': {'title': 'Carport owner', 'description': 'My notes https://forum.example/carport'}},
                                  {'id': 'zyxwvutsrqp', 'statistics': {'commentCount': '400'}}]}
            selected.append(parse_qs(urlsplit(url).query)['videoId'][0])
            return {'items': [{'snippet': {'topLevelComment': {'id': 'comment', 'snippet': {
                'textOriginal': 'Carport owner discussion', 'publishedAt': datetime.now(timezone.utc).isoformat()}}}}]}
    rows, info = collect_youtube(Reader(), {'keywords': ['carport'], 'days': 365, 'market': 'US',
        'language': 'en', 'video_limit': 1, 'comments_per_video': 100})
    assert selected == ['zyxwvutsrqp'] and len(rows) == 1
    assert info['public_links'][0]['url'] == 'https://forum.example/carport'


def test_material_word_alone_does_not_pass_relevance():
    from app.category_sources import candidate, relevant
    assert not relevant('Metal prices and metal chemistry', ['metal carport'])
    assert relevant('Carport owners discuss assembly', ['metal carport'])
    assert relevant('用户讨论车棚安装问题', ['车棚'])
    assert candidate({'url': 'https://example.com', 'title': 'Metal prices'}, ['metal carport'])[0] is None


def test_web_filters_noise_and_retries_another_thread_not_same_request(monkeypatch):
    import app.category_sources as sources
    links = [{'url': 'https://translate.google.com', 'title': 'Translate'},
             {'url': 'https://unrelated.example', 'title': 'Hong Kong football'},
             {'url': 'https://forum.example/carport/failed', 'title': 'Carport forum'},
             {'url': 'https://forum.example/carport/good', 'title': 'Carport owners'}]
    monkeypatch.setattr(sources, 'discover', lambda *_: (links, 'test'))
    monkeypatch.setattr(sources, 'alternative_discover', lambda *_: [])
    called = []
    class Reader:
        def page(self, url):
            called.append(url)
            if 'failed' in url:
                raise SourceError('HTTP 403')
            return {'url': url, 'text': 'Carport assembly is difficult.', 'title': 'Owner feedback', 'published_at': ''}
    rows, info = collect_web(Reader(), {'seed_urls': [], 'keywords': ['metal carport'], 'market': 'US', 'days': 365, 'page_limit': 1})
    assert len(rows) == 1 and len(called) == 2
    assert info['attempted'] == 2 and info['filtered'] == 2 and info['succeeded'] == 1


def test_web_empty_is_not_success_and_falls_back(monkeypatch):
    import app.category_sources as sources
    monkeypatch.setattr(sources, 'discover', lambda *_: ([{'url': 'https://noise.example', 'title': 'unrelated'}], 'test'))
    fallback = []
    def discover(*args):
        fallback.append(args)
        return [{'url': 'https://forum.example/carport', 'title': 'Carport owners'}]
    monkeypatch.setattr(sources, 'alternative_discover', discover)
    class Reader:
        def page(self, _):
            raise SourceError('HTTP 403')
    rows, info = collect_web(Reader(), {'seed_urls': [], 'keywords': ['carport'], 'days': 365, 'page_limit': 1})
    assert not rows and info['status'] == 'empty' and fallback
    assert info['attempted'] == 1  # Exact failed URL is not requested again.


def test_web_can_discover_from_video_description_without_search(monkeypatch):
    import app.category_sources as sources
    monkeypatch.setattr(sources, 'discover', lambda *_: pytest.fail('No search needed after reaching target'))
    class Reader:
        def page(self, url):
            return {'url': url, 'title': 'Carport owner', 'text': 'Carport assembly experience.', 'published_at': ''}
    rows, info = collect_web(Reader(), {'seed_urls': [], 'keywords': ['carport'], 'days': 365, 'page_limit': 1,
        'discovered_urls': [{'url': 'https://forum.example/carport', 'title': 'Carport owner'}]})
    assert len(rows) == 1 and not info['searches'] and info['attempted'] == 1


def test_redirect_checks_destination_rules_before_reading(monkeypatch):
    reader = PublicReader()
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        if url == 'https://forum.example/robots.txt':
            return b'User-agent: *\nAllow: /', 'text/plain', url
        if url == 'https://forum.example/carport':
            raise SourceRedirect('https://other.example/carport')
        if url == 'https://other.example/robots.txt':
            return b'User-agent: *\nDisallow: /', 'text/plain', url
        pytest.fail('Forbidden destination body must not be read')
    monkeypatch.setattr(reader, 'get', get)
    try:
        with pytest.raises(SourceError, match='robots'):
            reader.page('https://forum.example/carport')
        assert calls[-1] == 'https://other.example/robots.txt'
    finally:
        reader.close()


def test_collect_keeps_more_than_200_comments_and_web(research):
    client, _, store, _ = research
    study = client.post(PREFIX + '/studies', json=SETTINGS).json()
    assert study['settings']['video_limit'] == 8
    client.post(PREFIX + '/studies/' + study['id'] + '/actions', json={'action': 'collect'})
    comments = [evidence('youtube', 'https://youtube.com/watch?v=abcdefghijk', f'Carport comment {i}') for i in range(250)]
    web = evidence('web', 'https://forum.example/carport', 'Carport owners discussion')
    process_category_one(store, collectors={'youtube': lambda _: (comments, {'status': 'succeeded'}),
        'web': lambda _: ([web], {'status': 'succeeded'})})
    result = client.get(PREFIX + '/studies/' + study['id']).json()
    assert result['evidence_count'] == 251
    assert any(x['source'] == 'web' for x in result['data']['evidence'])


def test_recollect_selected_source_merges_and_marks_old_reports(research):
    client, _, store, _ = research
    identifier, old = collected(research)
    path = PREFIX + '/studies/' + identifier
    client.post(path + '/actions', json={'action': 'analyze'})
    process_category_one(store, analyzer=lambda *_: report(old))
    assert client.post(path + '/actions', json={'action': 'collect', 'sources': ['web'], 'refresh': True}).status_code == 202
    assert client.post(path + '/actions', json={'action': 'collect', 'sources': ['web'], 'refresh': True}).status_code == 409
    added = evidence('web', 'https://forum.example/thread', 'Carport roof leaks in heavy rain.')
    process_category_one(store, collectors={'web': lambda _: ([added, added], {'status': 'succeeded'}),
        'youtube': lambda _: pytest.fail('Unselected source must not be called')})
    result = client.get(path).json()
    assert result['evidence_count'] == 2 and result['data']['report_stale']
    assert result['data']['report']['summary'] == report(old)['summary']
    assert result['data']['source_results']['web']['new_count'] == 1
    assert result['data']['collection_runs'][0]['sources'] == ['web']
    assert client.post(path + '/actions', json={'action': 'adapt', 'product_id': str(uuid4())}).status_code == 409
    client.post(path + '/actions', json={'action': 'analyze'})
    process_category_one(store, analyzer=lambda *_: report(old))
    assert not client.get(path).json()['data']['report_stale']


def test_recollect_failure_preserves_evidence_and_old_billing(research):
    client, _, store, _ = research
    identifier, old = collected(research)
    path = PREFIX + '/studies/' + identifier
    client.post(path + '/actions', json={'action': 'collect', 'sources': ['web'], 'refresh': True})
    def fail(_):
        raise SourceError('HTTP 403')
    process_category_one(store, collectors={'web': fail})
    result = client.get(path).json()
    assert result['evidence_count'] == 1 and result['data']['evidence'][0]['id'] == old['id']
    assert result['data']['source_results']['web']['status'] == 'failed'
    assert result['status'] == 'collected'


def test_edit_sources_and_validate_seed_urls(research):
    client, _, store, _ = research
    identifier, _ = collected(research)
    path = PREFIX + '/studies/' + identifier
    old = client.get(path).json()['settings']
    scope = {key: old[key] for key in ('sources', 'seed_urls', 'asins', 'video_limit', 'comments_per_video', 'page_limit')}
    scope['sources'] += ['reddit', 'facebook', 'instagram']
    scope['seed_urls'] = ['https://www.reddit.com/r/test/comments/123/carport/']
    assert client.put(path + '/collection', json=scope).status_code == 200
    assert client.get(path).json()['evidence_count'] == 1
    assert client.get(path).json()['settings']['sources'] == scope['sources']
    assert client.put(path + '/collection', json={**scope, 'seed_urls': ['http://localhost/private']}).status_code == 422
    assert client.post(path + '/actions', json={'action': 'collect', 'sources': ['sellersprite']}).status_code == 422
    assert client.post(path + '/actions', json={'action': 'collect', 'sources': ['reddit']}).status_code == 202
    assert client.put(path + '/collection', json=scope).status_code == 409
    process_category_one(store, collectors={'reddit': lambda _: ([], {'status': 'empty'})})


def test_delete_recover_and_block_delete_while_running(research):
    client, _, store, _ = research
    identifier, old = collected(research)
    path = PREFIX + '/studies/' + identifier
    assert client.delete(path).json()['recoverable']
    assert client.get(path).status_code == 404
    assert all(x['id'] != identifier for x in client.get(PREFIX + '/studies').json())
    assert any(x['id'] == identifier for x in client.get(PREFIX + '/studies?deleted=true').json())
    assert client.get(path + '?deleted=true').json()['data']['evidence'][0]['id'] == old['id']
    assert client.post(path + '/actions', json={'action': 'analyze'}).status_code == 404
    assert client.post(path + '/restore', json={}).status_code == 200
    assert client.get(path).json()['status'] == 'collected'
    client.post(path + '/actions', json={'action': 'analyze'})
    assert client.delete(path).status_code == 409
    process_category_one(store, analyzer=lambda *_: report(old))


def test_other_account_cannot_delete_or_restore(research):
    client, _, _, app = research
    identifier, _ = collected(research)
    issued = client.post('/api/admin/users', json={'username': 'research-other'}).json()
    with TestClient(app) as other:
        other.post('/api/auth/login', json={'username': 'research-other', 'password': issued['temporary_password']})
        other.post('/api/auth/password', json={'current_password': issued['temporary_password'], 'new_password': 'other-password'})
        path = PREFIX + '/studies/' + identifier
        assert other.delete(path).status_code == 404
        assert other.post(path + '/restore', json={}).status_code == 404
        assert other.get(path + '?deleted=true').status_code == 404


@pytest.mark.parametrize('platform,url', [('reddit', 'https://www.reddit.com/r/test/comments/abc/carport/'),
    ('facebook', 'https://www.facebook.com/owner/posts/123'), ('instagram', 'https://www.instagram.com/p/abc123/')])
def test_social_sources_are_independently_discovered_and_saved(monkeypatch, platform, url):
    import app.category_sources as sources
    seen_queries = []
    def discover(_, query, *_args):
        seen_queries.append(query)
        return ([{'url': url, 'title': 'Carport owner experience'}, {'url': 'https://forum.example/carport', 'title': 'Carport forum'}], 'test')
    monkeypatch.setattr(sources, 'discover', discover)
    class Reader:
        def page(self, target):
            assert target == url
            return {'url': target, 'title': 'Carport owner', 'text': 'The carport assembly was difficult.',
                    'published_at': '', 'kind': 'post_excerpt'}
    rows, result = collect_web(Reader(), {'seed_urls': [], 'keywords': ['carport'], 'days': 365, 'page_limit': 1}, platform)
    assert len(rows) == 1 and rows[0]['source'] == platform and rows[0]['kind'] == 'post_excerpt'
    assert result['succeeded'] == 1 and seen_queries[0].startswith('site:')
    assert seen_queries[0] == f'site:{platform}.com carport'
    assert result['strategy'] == 'external-search-then-read'


@pytest.mark.parametrize('platform', ['reddit', 'facebook', 'instagram'])
def test_social_external_discovery_continues_after_unreadable_post(monkeypatch, platform):
    import app.category_sources as sources
    paths = {'reddit': '/r/test/comments/', 'facebook': '/owner/posts/', 'instagram': '/p/'}
    prefix = f'https://www.{platform}.com' + paths[platform]
    links = [{'url': prefix + slug, 'title': 'Carport discussion'} for slug in ('blocked', 'readable')]
    monkeypatch.setattr(sources, 'discover', lambda *_: (links, 'test-search'))
    class Reader:
        def page(self, url):
            if url.endswith('blocked'):
                raise SourceError('来源返回 HTTP 403，未重试。')
            return {'url': url, 'title': 'Carport owner', 'text': 'The carport roof leaks in rain.',
                    'published_at': '', 'kind': 'post'}
    rows, info = collect_web(Reader(), {'seed_urls': [], 'keywords': ['carport'], 'days': 365, 'page_limit': 1}, platform)
    assert len(rows) == 1 and rows[0]['url'].endswith('readable')
    assert [x['status'] for x in info['pages']] == ['skipped', 'succeeded']


def test_empty_external_search_is_not_reported_as_platform_read_failure(monkeypatch):
    import app.category_sources as sources
    monkeypatch.setattr(sources, 'discover', lambda *_: ([], 'test-search'))
    monkeypatch.setattr(sources, 'alternative_discover', lambda *_: [])
    class Reader:
        def page(self, _):
            pytest.fail('No post URL discovered; no platform request should occur')
    rows, info = collect_web(Reader(), {'seed_urls': [], 'keywords': ['carport'], 'days': 365, 'page_limit': 1}, 'reddit')
    assert not rows and info['attempted'] == 0
    assert any('链接发现失败' in text for text in info['warnings'])


@pytest.mark.parametrize('url', ['https://www.facebook.com/owner/posts/123', 'https://www.instagram.com/p/abc123/',
                                'https://www.reddit.com/r/test/comments/abc/carport/'])
def test_social_reader_reads_real_public_structured_post(monkeypatch, url):
    body = 'I own this carport and the roof leaks after heavy rain. Assembly instructions were unclear.'
    html = '<html><title>Carport owner</title><script type="application/ld+json">' + json.dumps({
        '@type': 'SocialMediaPosting', 'articleBody': body, 'datePublished': '2026-12-01'}) + '</script></html>'
    reader = PublicReader()
    def get(target, **_):
        return (b'User-agent: *\nAllow: /', 'text/plain', target) if target.endswith('/robots.txt') else (html.encode(), 'text/html', target)
    monkeypatch.setattr(reader, 'get', get)
    try:
        page = reader.page(url)
        assert page['text'] == body and page['kind'] == 'post' and page['published_at'] == '2026-12-01'
    finally:
        reader.close()


def test_social_login_page_and_profiles_are_not_evidence(monkeypatch):
    from app.category_sources import candidate
    assert candidate({'url': 'https://www.instagram.com/someowner/'}, ['carport'], 'instagram')[0] is None
    reader = PublicReader()
    def get(url, **_):
        if url.endswith('/robots.txt'):
            return b'User-agent: *\nAllow: /', 'text/plain', url
        return b'<meta property="og:description" content="Log in to Facebook to see photos and videos from friends and other people you know.">', 'text/html', url
    monkeypatch.setattr(reader, 'get', get)
    try:
        with pytest.raises(SourceError, match='登录'):
            reader.page('https://www.facebook.com/owner/posts/123')
    finally:
        reader.close()


def test_free_official_forum_api_saves_bodies_not_search_snippets():
    from app.category_sources import collect_public_forums
    calls = []
    class Reader:
        def json(self, url):
            calls.append(url)
            return {'items': [
                {'link': 'https://diy.stackexchange.com/questions/123/carport', 'title': 'Carport roofing leaks',
                 'body': '<p>' + 'The metal carport roof leaks whenever it rains. ' * 7 + '</p>',
                 'creation_date': int(datetime.now(timezone.utc).timestamp())},
                {'link': 'https://attacker.example/carport', 'title': 'Carport', 'body': 'noise' * 80,
                 'creation_date': int(datetime.now(timezone.utc).timestamp())}], 'backoff': 10}
    rows, searches, warnings = collect_public_forums(Reader(), {'keywords': ['metal carport'], 'days': 365, 'page_limit': 3})
    assert len(rows) == 1 and len(calls) == 1
    assert rows[0]['acquisition'] == 'official_public_api' and '<p>' not in rows[0]['text']
    assert rows[0]['url'].startswith('https://diy.stackexchange.com/')
    assert searches[0]['provider'] == 'stackexchange-diy' and warnings


def test_free_forum_api_does_not_ignore_date_or_relevance():
    from app.category_sources import collect_public_forums
    class Reader:
        def json(self, _):
            return {'items': [{'link': 'https://diy.stackexchange.com/questions/123/carport', 'title': 'Carport',
                              'body': 'The metal carport has a leaking roof. ' * 9, 'creation_date': 1000},
                             {'link': 'https://diy.stackexchange.com/questions/124/flowers', 'title': 'Flowers',
                              'body': 'My garden has many flowers. ' * 10,
                              'creation_date': int(datetime.now(timezone.utc).timestamp())}]}
    rows, _, _ = collect_public_forums(Reader(), {'keywords': ['carport'], 'days': 365, 'page_limit': 3})
    assert not rows


def imported_payload():
    return {'source': 'reddit', 'url': 'https://www.reddit.com/r/test/comments/abc/carport/',
            'title': 'Carport assembly experience',
            'text': 'Assembly is very difficult. This carport needs clearer instructions and numbered parts for safe assembly.'}


def test_imported_evidence_can_be_analyzed_and_is_clearly_attributed(research):
    client, _, store, _ = research
    study = client.post(PREFIX + '/studies', json={**SETTINGS, 'sources': ['reddit']}).json()
    path = PREFIX + '/studies/' + study['id']
    body = imported_payload()
    result = client.post(path + '/evidence', json=body)
    assert result.status_code == 201 and result.json()['saved']
    assert client.post(path + '/evidence', json=body).json()['duplicate']
    detail = client.get(path).json()
    assert detail['active_evidence_count'] == detail['evidence_count'] == 1
    item = detail['data']['evidence'][0]
    assert item['acquisition'] == 'user_import' and item['verification'] == 'not_independently_verified'
    assert not detail['data']['source_results']  # Import never masquerades as automatic capture.
    assert client.post(path + '/actions', json={'action': 'analyze'}).status_code == 202
    process_category_one(store, analyzer=lambda *_: report(item))
    detail = client.get(path).json()
    assert detail['has_report'] and any('用户补录' in x for x in detail['data']['report']['limitations'])
    changed = {**body, 'text': body['text'] + ' The roof also leaks when rain comes.'}
    assert client.post(path + '/evidence', json=changed).json()['saved']
    assert client.get(path).json()['data']['report_stale']


def test_import_rejects_wrong_source_empty_content_and_private_url(research):
    client, _, _, _ = research
    study = client.post(PREFIX + '/studies', json={**SETTINGS, 'sources': ['web', 'reddit']}).json()
    path = PREFIX + '/studies/' + study['id'] + '/evidence'
    body = imported_payload()
    for changes in ({'url': 'https://www.facebook.com/owner/posts/123'}, {'text': ' ' * 100},
                    {'source': 'web', 'url': 'https://127.0.0.1/private'}, {'source': 'facebook'}):
        assert client.post(path, json={**body, **changes}).status_code == 422


def test_other_account_cannot_import_and_busy_study_cannot_be_modified(research):
    client, _, store, app = research
    study = client.post(PREFIX + '/studies', json={**SETTINGS, 'sources': ['reddit']}).json()
    path = PREFIX + '/studies/' + study['id']
    issued = client.post('/api/admin/users', json={'username': 'import-other'}).json()
    with TestClient(app) as other:
        other.post('/api/auth/login', json={'username': 'import-other', 'password': issued['temporary_password']})
        other.post('/api/auth/password', json={'current_password': issued['temporary_password'], 'new_password': 'changed-other'})
        assert other.post(path + '/evidence', json=imported_payload()).status_code == 404
    client.post(path + '/actions', json={'action': 'collect'})
    assert client.post(path + '/evidence', json=imported_payload()).status_code == 409
    process_category_one(store, collectors={'reddit': lambda _: ([], {'status': 'empty'})})


def test_inactive_historical_evidence_does_not_make_collection_look_successful(research):
    client, _, store, _ = research
    identifier, _ = collected(research)
    path = PREFIX + '/studies/' + identifier
    old = client.get(path).json()['settings']
    settings = {key: old[key] for key in ('asins','seed_urls','video_limit','comments_per_video','page_limit')}
    client.put(path + '/collection', json={**settings, 'sources': ['reddit']})
    client.post(path + '/actions', json={'action': 'collect'})
    process_category_one(store, collectors={'reddit': lambda _: ([], {'status': 'empty'})})
    detail = client.get(path).json()
    assert detail['status'] == 'failed' and detail['evidence_count'] == 1 and detail['active_evidence_count'] == 0
