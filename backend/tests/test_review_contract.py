import json
from uuid import uuid4

import httpx
import pytest

from app.product_research import collect_research, ResearchSettings, snapshot_path, fingerprint
from app.sellersprite import SellerSpriteClient, ResearchError, REVIEW_CONTRACT
from test_analysis_pipeline import pipeline
from test_creation_projects import project_setup
from test_standard_images import standard


def test_strict_live_review_schema_and_async_snapshots_resume_without_requerying_success(project_setup):
    _, store, _, directory, project = project_setup
    calls = []
    rounds = {'critical': 0}
    def handler(request):
        body = json.loads(request.content)
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        if body['method'] == 'initialize':
            return httpx.Response(200, json={'id': 0, 'result': {'protocolVersion': '2025-03-26'}})
        params = body['params']; args = params['arguments']; tool = params['name']
        calls.append((tool, args))
        if tool == 'asin_review_list':
            assert set(args) == {'marketplace', 'asin', 'star', 'page', 'size', 'sortField', 'sortOrder'}
            assert args['size'] == 10 and args['sortField'] == 'LIKES' and args['sortOrder'] == 'DESC'
            critical = 1 in args['star']
            if critical: rounds['critical'] += 1
            done = not critical or rounds['critical'] >= 3
            data = {'allStarsDone': done, 'reviews': [{'reviewId': 'c' if critical else 'p',
                'content': 'Hard to install' if critical else 'Great shade', 'star': 2 if critical else 5}],
                'billing': {'chargedUnits': 1}}
        else: data = {'data': []}
        return httpx.Response(200, json={'id': body['id'], 'result': {'structuredContent': data}})
    factory = lambda: SellerSpriteClient('unit-test-only', transport=httpx.MockTransport(handler))
    config = ResearchSettings(enabled=True, own_asin='B000000001', reviews_per_asin=20)
    first = collect_research(store, str(uuid4()), project['id'], config.model_dump(), client_factory=factory)
    assert first['reviews_pending'] and first['retryable'] and first['status'] == 'partial'
    assert first['review_count'] == 2  # partial samples remain usable, never presented as complete
    second = collect_research(store, str(uuid4()), project['id'], config.model_dump(), client_factory=factory)
    assert second['reviews_pending'] and second['review_count'] == 2
    third = collect_research(store, str(uuid4()), project['id'], config.model_dump(), client_factory=factory)
    assert third['status'] == 'ready' and not third['reviews_pending'] and third['review_count'] == 2
    assert len(calls) == 6  # 4 original + only the pending star group per explicit continuation
    path = snapshot_path(directory, project['id'], fingerprint(config))
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['steps']['B000000001:critical']['attempts'] == 3


def test_old_rejected_arguments_can_retry_but_uncertain_calls_are_never_repeated(project_setup):
    _, store, _, directory, project = project_setup
    config = ResearchSettings(enabled=True, own_asin='B000000001')
    path = snapshot_path(directory, project['id'], fingerprint(config))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'id': str(uuid4()), 'settings': config.model_dump(), 'created_at': '2026-12-11',
        'steps': {'details': {'name': 'asin.detail', 'status': 'succeeded', 'arguments': {}, 'attempts': 1},
            'B000000001:content': {'name': 'asin.content.list', 'status': 'succeeded', 'arguments': {}, 'attempts': 1},
            'B000000001:critical': {'name': 'asin.review.list', 'status': 'failed', 'arguments': {'limit': 20}, 'attempts': 2},
            'B000000001:positive': {'name': 'asin.review.list', 'status': 'unknown', 'arguments': {'limit': 20}, 'attempts': 1}},
        'warnings': []}), encoding='utf-8')
    calls = []
    class Client:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def call(self, name, arguments):
            calls.append(arguments)
            return {'reviews': [], 'allStarsDone': True}
    report = collect_research(store, str(uuid4()), project['id'], config.model_dump(), client_factory=Client)
    assert len(calls) == 1 and calls[0]['star'] == [1, 2, 3] and 'limit' not in calls[0]
    assert report['status'] == 'partial' and not report['retryable']
    assert next(s for s in report['sources'] if s['id'].endswith('positive'))['status'] == 'unknown'
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['steps']['B000000001:critical']['contract_version'] == REVIEW_CONTRACT


@pytest.mark.parametrize(('reason', 'kind'), [('Unrecognized keys limit, sort', 'arguments'),
    ('Quota exhausted', 'quota'), ('Forbidden tool permission', 'permission')])
def test_tool_business_errors_retain_safe_reason_without_provider_secrets(reason, kind):
    def handler(request):
        body = json.loads(request.content)
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        result = {'protocolVersion': '2025-03-26'} if body['method'] == 'initialize' else {
            'isError': True, 'content': [{'type': 'text', 'text': reason + ' secret-key=do-not-save'}]}
        return httpx.Response(200, json={'id': body.get('id'), 'result': result})
    with SellerSpriteClient('secret', transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ResearchError) as caught: client.call('asin.review.list', {})
    assert caught.value.diagnostic['error_type'] == kind
    assert 'do-not-save' not in str(caught.value) + json.dumps(caught.value.diagnostic)


def test_async_research_does_not_report_full_analysis_success_and_continues_saved_materials(pipeline, monkeypatch):
    _, _, _, _, calls, _, run = pipeline
    original = __import__('app.analysis_pipeline', fromlist=['collect_research']).collect_research
    count = 0
    def research(*args, **kwargs):
        nonlocal count
        count += 1
        report = original(*args, **kwargs)
        if count == 1: report.update(status='partial', reviews_pending=True, retryable=True)
        return report
    monkeypatch.setattr('app.analysis_pipeline.collect_research', research)
    _, first = run()
    assert first['executions'][-1]['status'] == 'failed'
    assert '采集中' in first['executions'][-1]['error']
    assert first['documents']['analysis'] is not None and first['market_research']['reviews_pending']
    assert calls['base'] == 1 and calls['ranking'] == 0
    _, completed = run(resume=True)
    assert completed['executions'][-1]['status'] == 'succeeded'
    assert calls['base'] == 1 and calls['research'] == 2


def test_retry_comments_reuses_existing_analysis_even_after_completed_legacy_run(pipeline):
    _, _, _, _, calls, _, run = pipeline
    _, initial = run()
    assert initial['executions'][-1]['status'] == 'succeeded'
    response, updated = run(retry_research=True)
    assert response.status_code == 202, response.text
    assert updated['executions'][-1]['status'] == 'succeeded', updated['executions'][-1]['error']
    assert calls['base'] == 1 and calls['research'] == 2
