import json
from uuid import uuid4

import pytest

from app.creation_projects import process_creation_one
from app.image_provider import GenerationError
from test_creation_projects import project_setup, confirmed_project
from test_standard_images import standard


@pytest.mark.parametrize('fail', [False, True])
def test_full_prompt_set_uses_one_planning_session_and_600_second_calls(project_setup, monkeypatch, fail):
    client, store, engine, directory, _ = project_setup
    project = confirmed_project(project_setup)
    root = '/api/creation-projects/' + project['id']
    original = project['documents']['prompts']['id']
    calls = []

    def chat(*args, **kwargs):
        assert kwargs['timeout'] == 600
        calls.append('provider')
        if fail:
            raise GenerationError('模拟整套提示词请求超时')
        return {'content': 'mock'}

    def planner(*args, **kwargs):
        brief = args[5]
        assert 'prompt_generation' not in brief
        assert len(brief['previous']['brief']['shots']) == 2
        args[6]([], None)
        raw = {'prompts': [{'shot_id': shot['id'], 'prompt': 'Show the original product faithfully.'}
                           for shot in brief['previous']['brief']['shots']]}
        assert kwargs['response_check'](json.dumps(raw)) is None
        assert kwargs['response_check'](json.dumps({'prompts': raw['prompts'][:1]}))
        return json.dumps(raw), {'used_skills': [], 'files': []}

    monkeypatch.setattr('app.agent_runtime._chat', chat)
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    response = client.post(root + '/stages/prompts', json={
        'revision': project['revision'], 'request_id': str(uuid4())})
    assert response.status_code == 202
    assert process_creation_one(store)
    saved = client.get(root).json()
    execution = saved['executions'][-1]
    assert calls == ['provider']
    assert 'prompt_progress' not in execution['output']
    assert execution['status'] == ('failed' if fail else 'succeeded'), execution
    if fail:
        assert saved['documents']['prompts']['id'] == original
    else:
        prompts = saved['documents']['prompts']['content']['prompts']
        assert [item['shot_id'] for item in prompts] == ['scene', 'detail']
        assert [item['reference_ids'] for item in prompts] == [
            shot['reference_ids'] for shot in project['documents']['brief']['content']['shots']]
        assert not saved['documents']['prompts']['confirmed_at']
