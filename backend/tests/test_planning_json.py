import copy
import json
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.creation_projects import process_creation_one
from app.database import CreationExecution, ImageJob
from app.planning_json import BriefResponseRepair, normalize_json
from test_brief_requirements import complete_brief
from test_creation_projects import project_setup, confirmed_project
from test_standard_images import standard


def broken_objects(value):
    """Reproduce the provider's surplus } after every complete shot."""
    prefix = json.dumps({k: v for k, v in value.items() if k != 'shots'}, ensure_ascii=False)[:-1]
    return prefix + ',"shots":[' + ','.join(json.dumps(s, ensure_ascii=False) + '}' for s in value['shots']) + ']}'


def test_surplus_closers_are_removed_without_changing_any_values():
    value = {'facts': '原始尺寸 10×20; } ] , { \\ "quoted"', 'shots': [
        {'id': 'S01', 'production': {'evidence': '逐字保留 } , "quoted"'}},
        {'id': 'S02', 'design': {'camera': '原始机位'}}]}
    normalized, edits = normalize_json('```json\n' + broken_objects(value) + '\n```')
    assert json.loads(normalized) == value
    assert len(edits) == 2 and all(edit['removed'] == '}' for edit in edits)
    assert normalize_json(normalized) == (normalized, [])


@pytest.mark.parametrize('text', ['{"a":"unescaped "quote""}', '{"shots":[{"id":"s"}',
    '{"shots":[{"id":"a"} {"id":"b"}]}', '{"a":1,"a":2,}',
    '{"shots":[{"id":"s"}}],"truncated":'])
def test_uncertain_or_partial_repairs_are_never_committed(text):
    assert normalize_json(text) == (text, [])


def test_patch_cannot_change_facts_other_shots_or_references(tmp_path):
    repair = BriefResponseRepair(tmp_path)
    doc = {'facts': 'known', 'shots': [{'id': 'a', 'content': 'keep', 'reference_ids': ['original'],
        'design': {'camera': 'old'}}, {'id': 'b', 'content': 'accepted'}]}
    repair.request_updates(doc, {'a': 'camera'}, {})
    result = json.loads(repair.normalize('{"shot_updates":[{"id":"a","design":{"camera":"new"}}]}'))
    assert result['shots'][0] == {**doc['shots'][0], 'design': {'camera': 'new'}}
    assert result['shots'][1] == doc['shots'][1]
    assert doc['shots'][0]['design']['camera'] == 'old'
    for update in [{'id': 'b', 'design': {}}, {'id': 'a', 'content': 'changed'},
                   {'id': 'a', 'reference_ids': ['replacement']}]:
        repair.normalize(json.dumps({'shot_updates': [update]}))
        assert repair.merge_error
    repair.normalize('{"shot_updates":[{"id":"a"},{"id":"a"}]}')
    assert repair.merge_error
    full = copy.deepcopy(doc)
    full['facts'] = 'model rewrote the facts'
    full['shots'][0].update(content='changed', reference_ids=['replacement'], design={'camera': 'new'})
    full['shots'][1]['content'] = 'rewrote accepted shot'
    result = json.loads(repair.normalize(json.dumps(full)))
    assert result['facts'] == 'known'
    assert result['shots'][0]['content'] == 'keep'
    assert result['shots'][0]['reference_ids'] == ['original']
    assert result['shots'][1] == doc['shots'][1]


def run_brief(project_setup, monkeypatch, provider):
    client, store, engine, directory, _ = project_setup
    project = confirmed_project(project_setup)
    body = complete_brief(project['documents']['brief']['content'])
    monkeypatch.setattr('app.agent_runtime._chat', provider(body))
    identifier = str(uuid4())
    response = client.post('/api/creation-projects/' + project['id'] + '/stages/brief', json={
        'revision': project['revision'], 'request_id': identifier, 'brief_mode': 'replan'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        execution = session.get(CreationExecution, identifier)
        assert execution.status == 'succeeded', execution.error
        assert not list(session.scalars(select(ImageJob)))
    updated = client.get('/api/creation-projects/' + project['id']).json()
    assert updated['documents']['analysis'] == project['documents']['analysis']
    assert updated['documents']['brief']['confirmed_at'] is None
    return body, updated, directory / 'creation-projects' / project['id'] / 'executions' / identifier


def test_real_agent_accepts_fixed_json_in_one_call_and_preserves_original(project_setup, monkeypatch):
    calls = []
    def provider(body):
        def chat(*args, **kwargs):
            calls.append(args)
            return {'content': broken_objects(body)}
        return chat
    body, updated, directory = run_brief(project_setup, monkeypatch, provider)
    assert len(calls) == 1
    saved = updated['documents']['brief']['content']
    assert [s['content'] for s in saved['shots']] == [s['content'] for s in body['shots']]
    audit = json.loads(next(directory.glob('planning-json-repair-*.json')).read_text(encoding='utf-8'))
    assert audit['original'] == broken_objects(body)
    assert json.loads(audit['normalized']) == body


def test_real_agent_only_completes_broken_shot_and_program_merges(project_setup, monkeypatch):
    calls = []
    def provider(body):
        incomplete = copy.deepcopy(body)
        del incomplete['shots'][1]['production']['evidence']
        def chat(_base, _key, _model, messages, tools, **kwargs):
            calls.append(messages)
            if len(calls) == 1:
                return {'content': broken_objects(incomplete)}
            return {'content': json.dumps({'shot_updates': [{'id': 'detail',
                'production': body['shots'][1]['production']}]}, ensure_ascii=False)}
        return chat
    body, updated, directory = run_brief(project_setup, monkeypatch, provider)
    assert len(calls) == 2
    instruction = json.dumps(calls[-1], ensure_ascii=False)
    assert 'shot_updates' in instruction and 'detail' in instruction
    assert '已通过检查的图片不要重写' in instruction
    saved = updated['documents']['brief']['content']
    for original, actual in zip(body['shots'], saved['shots']):
        for key, value in original.items():
            assert actual[key] == value
    assert list(directory.glob('planning-merged-*.json'))


def test_invalid_json_gets_format_only_feedback_and_bounded_attempts(project_setup, monkeypatch):
    client, store, engine, _, _ = project_setup
    project = confirmed_project(project_setup)
    calls = []
    def chat(_base, _key, _model, messages, tools, **kwargs):
        calls.append(messages)
        return {'content': '{"shots":[{"id":"scene","content":"broken "quote""}]}'}
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    identifier = str(uuid4())
    response = client.post('/api/creation-projects/' + project['id'] + '/stages/brief', json={
        'revision': project['revision'], 'request_id': identifier, 'brief_mode': 'replan'})
    assert response.status_code == 202
    assert process_creation_one(store)
    assert len(calls) == 3
    instruction = json.dumps(calls[-1], ensure_ascii=False)
    assert 'JSON 语法错误' in instruction
    assert '尚未进行制作卡内容检查' in instruction
    assert '补全或纠正逐张' not in instruction
    with Session(engine) as session:
        row = session.get(CreationExecution, identifier)
        assert row.status == 'failed' and 'JSON 连续修复' in row.error
    saved = client.get('/api/creation-projects/' + project['id']).json()
    assert saved['documents']['brief'] == project['documents']['brief']
