import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.analysis_questions import split_questions
from app.creation_projects import process_creation_one
from app.database import CreationExecution
from app.product_research import RankedSellingPoint
from test_creation_projects import project_setup
from test_standard_images import standard
from test_auth import accounts, member


@pytest.fixture
def questions(project_setup):
    client, store, engine, _, _ = project_setup
    project = client.post('/api/creation-projects', json={'title': '凉亭', 'kind': 'product', 'goal': '有侧帘和棚顶'}).json()
    url = '/api/creation-projects/' + project['id']
    content = {'facts': '产品有棚顶，侧帘颜色待确认', 'selling_points': '遮阳空间',
        'questions': '1. 本轮侧帘是什么颜色？\n\n2. 是否可以宣传抗风雪？',
        'ranked_selling_points': [RankedSellingPoint(id='curtain', title='侧帘颜色待确认', priority='VERIFY',
            uses_product_description=True, product_evidence='有侧帘').model_dump(),
            RankedSellingPoint(id='shade', title='遮阳空间', priority='P1', uses_product_description=True,
                product_evidence='用户说明有棚顶').model_dump()]}
    response = client.put(url + '/documents/analysis', json={'revision': project['revision'], 'content': content})
    assert response.status_code == 200, response.text
    return client, store, engine, url, response.json()


def save(client, url, project, answer='本轮侧帘为灰色。'):
    view = project['analysis_questions']
    return client.put(url + '/analysis-answers', json={'revision': project['revision'],
        'document_id': view['document_id'], 'answers': [{'question_id': view['items'][0]['id'], 'answer': answer}]})


def test_numbered_multiline_questions_keep_sources_and_stable_ids():
    first = split_questions('1. 颜色？\n资料一\n2、尺寸？\n资料二')
    assert len(first) == 2 and first[0]['question'] == '颜色？\n资料一'
    assert split_questions('9. 颜色？\n资料一')[0]['id'] == first[0]['id']
    assert split_questions('暂无待确认问题') == []


def test_answers_persist_without_model_or_changing_analysis_version(questions):
    client, _, _, url, project = questions
    original = project['documents']['analysis']
    response = save(client, url, project)
    assert response.status_code == 200, response.text
    saved = client.get(url).json()
    assert saved['documents']['analysis'] == original
    assert saved['analysis_questions']['items'][0]['answer'] == '本轮侧帘为灰色。'
    assert saved['analysis_questions']['items'][0]['status'] == 'draft'
    assert saved['executions'] == []
    assert save(client, url, project).status_code == 409


def test_answers_reject_stale_documents_unknown_ids_duplicates_and_cross_account(questions, accounts):
    client, _, _, url, project = questions
    payload = {'revision': project['revision'], 'document_id': str(uuid4()), 'answers': []}
    assert client.put(url + '/analysis-answers', json=payload).status_code == 409
    payload['document_id'] = project['documents']['analysis']['id']
    payload['answers'] = [{'question_id': 'foreign-question', 'answer': '灰色'}]
    assert client.put(url + '/analysis-answers', json=payload).status_code == 409
    identifier = project['analysis_questions']['items'][0]['id']
    payload['answers'] = [{'question_id': identifier, 'answer': '灰色'}] * 2
    assert client.put(url + '/analysis-answers', json=payload).status_code == 422
    alice, _ = member(accounts, 'answer-alice')
    bob, _ = member(accounts, 'answer-bob')
    private = alice.post('/api/creation-projects', json={'title': '私人资料', 'kind': 'product'}).json()
    assert bob.put('/api/creation-projects/' + private['id'] + '/analysis-answers', json=payload).status_code == 404


def test_apply_answers_updates_only_matching_claims_keeps_unanswered_and_audit(questions, monkeypatch):
    client, store, engine, url, project = questions
    project = save(client, url, project).json()
    question_id = project['analysis_questions']['items'][0]['id']
    def model(store, payload, instructions, body, schema):
        assert 'user_answers' in body and 'materials' not in body
        assert 'research_snapshot' not in body['product_analysis']
        return {'content': json.dumps({'facts': '产品有棚顶；用户确认本轮侧帘为灰色。', 'selling_points': '灰色侧帘与遮阳空间',
            'points': [{'id': 'curtain', 'title': '灰色侧帘', 'priority': 'P2', 'product_evidence': '用户确认本轮侧帘为灰色',
                        'expression_limits': '', 'reason': '用户已确认', 'confirmed_by_answer': True},
                       {'id': 'shade', 'title': '不允许擅改的标题', 'priority': 'VERIFY', 'product_evidence': '',
                        'expression_limits': '不应新增', 'reason': '', 'confirmed_by_answer': False}],
            'resolutions': [{'question_id': question_id, 'resolved': True, 'explanation': '本轮使用灰色。'}]})}
    monkeypatch.setattr('app.analysis_pipeline.request_json', model)
    monkeypatch.setattr('app.creation_projects.run_planning', lambda *args: pytest.fail('Must not reread files'))
    monkeypatch.setattr('app.analysis_pipeline.collect_research', lambda *args: pytest.fail('Must not query MCP'))
    identifier = str(uuid4())
    body = {'revision': project['revision'], 'request_id': identifier, 'apply_answers': True}
    response = client.post(url + '/stages/analysis', json=body)
    assert response.status_code == 202, response.text
    assert save(client, url, response.json()).status_code == 409
    assert process_creation_one(store)
    updated = client.get(url).json()
    assert updated['executions'][-1]['status'] == 'succeeded', updated['executions'][-1]['error']
    doc = updated['documents']['analysis']
    assert doc['version'] == 2 and doc['confirmed_at'] is None
    assert '灰色' in doc['content']['facts']
    assert '颜色' not in doc['content']['questions'] and '抗风雪' in doc['content']['questions']
    points = doc['content']['ranked_selling_points']
    assert points[0]['user_confirmed'] and points[0]['title'] == '灰色侧帘'
    assert points[1]['title'] == '遮阳空间' and points[1]['priority'] == 'P1'
    assert len(updated['history']) == 2
    archived = next(item for item in updated['analysis_questions']['items'] if item['id'] == question_id)
    assert archived['status'] == 'resolved' and not archived['active']
    assert doc['content']['question_answers'][0]['answer'] == '本轮侧帘为灰色。'
    # Manual edits cannot forge or erase the server's answer audit.
    altered = {**doc['content'], 'question_answers': [{'answer': 'forged'}]}
    saved = client.put(url + '/documents/analysis', json={'revision': updated['revision'], 'content': altered})
    assert saved.status_code == 200, saved.text
    assert saved.json()['documents']['analysis']['content']['question_answers'] == doc['content']['question_answers']
    # A repeated HTTP submission is idempotent; it cannot become a research retry.
    assert client.post(url + '/stages/analysis', json=body).status_code == 202
    assert client.post(url + '/stages/analysis', json={**body, 'apply_answers': False, 'retry_research': True}).status_code == 409


def test_failed_answer_processing_preserves_saved_answers_and_old_document(questions, monkeypatch):
    client, store, _, url, project = questions
    project = save(client, url, project, '还不知道，稍后确认。').json()
    original = project['documents']['analysis']['id']
    monkeypatch.setattr('app.analysis_pipeline.request_json', lambda *args: {'content': '{}'})
    response = client.post(url + '/stages/analysis', json={'revision': project['revision'], 'request_id': str(uuid4()), 'apply_answers': True})
    assert response.status_code == 202
    assert process_creation_one(store)
    updated = client.get(url).json()
    assert updated['executions'][-1]['status'] == 'failed'
    assert updated['documents']['analysis']['id'] == original
    assert updated['analysis_questions']['items'][0]['answer'] == '还不知道，稍后确认。'
    assert updated['analysis_questions']['items'][0]['status'] == 'draft'
