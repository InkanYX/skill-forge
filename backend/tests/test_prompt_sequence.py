import json
from uuid import uuid4

import pytest

from app.creation_projects import process_creation_one
from app.image_provider import GenerationError
from test_creation_projects import project_setup, confirmed_project
from test_standard_images import standard


@pytest.mark.parametrize('change_instruction', [False, True])
def test_prompts_run_one_at_a_time_and_resume_only_matching_input(project_setup, monkeypatch, change_instruction):
    client, store, engine, directory, _ = project_setup
    project = confirmed_project(project_setup)
    root = '/api/creation-projects/' + project['id']
    original = project['documents']['prompts']['id']
    calls, timeouts = [], []
    fail = True

    def chat(*args, **kwargs):
        timeouts.append(kwargs['timeout'])
        assert kwargs['timeout'] == 600
        return {'content': 'mock'}

    def planner(*args, **kwargs):
        brief = args[5]
        target = brief['prompt_generation']['current_shot_id']
        assert [shot['id'] for shot in brief['previous']['brief']['shots']] == [target]
        assert brief['output_schema']['properties']['prompts']['maxItems'] == 1
        assert len(brief['prompt_generation']['sequence']) == 2
        assert all(entry['shot_id'] == target for entry in brief['current_draft']['prompts'])
        calls.append(target)
        args[6]([], None)
        progress = client.get(root).json()['executions'][-1]['output']['prompt_progress']
        assert progress['current'] == target and progress['total'] == 2
        if target == 'detail' and fail:
            raise GenerationError('模拟文字模型超时')
        raw = {'prompts': [{'shot_id': target, 'prompt': 'Show the original product faithfully.'}]}
        assert kwargs['response_check'](json.dumps(raw)) is None
        assert kwargs['response_check'](json.dumps({'prompts': [
            *raw['prompts'], {'shot_id': 'extra', 'prompt': 'Unrequested extra picture.'}]}))
        return json.dumps(raw), {'used_skills': [{'name': 'test-skill'}], 'files': []}

    monkeypatch.setattr('app.agent_runtime._chat', chat)
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    response = client.post(root + '/stages/prompts', json={
        'revision': project['revision'], 'request_id': str(uuid4())})
    assert response.status_code == 202
    assert process_creation_one(store)
    failed = client.get(root).json()
    execution = failed['executions'][-1]
    assert execution['status'] == 'failed'
    assert execution['output']['prompt_progress']['completed'] == 1
    assert '第 2/2 张' in execution['error']
    assert failed['documents']['prompts']['id'] == original
    assert calls == ['scene', 'detail']

    fail = False
    response = client.post(root + '/stages/prompts', json={
        'revision': failed['revision'], 'request_id': str(uuid4()),
        'instruction': 'Use a different composition.' if change_instruction else ''})
    assert response.status_code == 202
    assert process_creation_one(store)
    saved = client.get(root).json()
    execution = saved['executions'][-1]
    assert execution['status'] == 'succeeded', execution
    assert calls == (['scene', 'detail', 'scene', 'detail'] if change_instruction else ['scene', 'detail', 'detail'])
    progress = execution['output']['prompt_progress']
    assert progress['completed'] == 2 and progress['status'] == 'completed'
    assert progress['reused'] == (0 if change_instruction else 1)
    assert len(timeouts) == len(calls)
    prompts = saved['documents']['prompts']['content']['prompts']
    assert [item['shot_id'] for item in prompts] == ['scene', 'detail']
    assert [item['reference_ids'] for item in prompts] == [
        shot['reference_ids'] for shot in project['documents']['brief']['content']['shots']]
    assert not saved['documents']['prompts']['confirmed_at']
    trace = execution['output']['trace']
    assert trace['planning_method'] == 'sequential' and len(trace['shots']) == 2
    assert trace['used_skills'] == [{'name': 'test-skill'}]

    # A deliberate new run after success must start fresh, not revive an old failed run.
    response = client.post(root + '/stages/prompts', json={
        'revision': saved['revision'], 'request_id': str(uuid4()),
        'instruction': 'Use a different composition.' if change_instruction else ''})
    assert response.status_code == 202
    assert process_creation_one(store)
    fresh = client.get(root).json()['executions'][-1]
    assert fresh['status'] == 'succeeded'
    assert fresh['output']['prompt_progress']['reused'] == 0
    assert calls[-2:] == ['scene', 'detail']
