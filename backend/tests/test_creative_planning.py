import copy
import json
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.creation_projects import process_creation_one
from app.database import CreationExecution, ImageJob
from test_creation_projects import project_setup, confirmed_project, edit
from test_standard_images import standard
from test_brief_requirements import complete_brief


def directions():
    return {'directions': [dict(id=f'd{i}', name=f'方向{i}', concept=f'以{i}种购买问题建立视觉叙事',
        scene=f'真实场景{i}', composition=f'空间组织方案{i}', typography=f'文字层级方案{i}',
        representative=f'方向{i}的代表画面文字提案，保留真实SKU', rhythm=f'全套节奏{i}', tradeoff=f'取舍{i}')
        for i in range(1, 4)]}


def queue(client, project, **options):
    request_id = str(uuid4())
    body = {'revision': project['revision'], 'request_id': request_id, 'brief_mode': 'replan', **options}
    return client.post('/api/creation-projects/'+project['id']+'/stages/brief', json=body), body


def confirm_direction(client, project, direction_id='d2', **extra):
    return client.post('/api/creation-projects/'+project['id']+'/creative-directions/confirm', json={
        'revision': project['revision'], 'execution_id': project['creative_directions']['execution_id'],
        'direction_id': direction_id, **extra})


@pytest.mark.parametrize('mode', ['precise', 'balanced'])
def test_creativity_changes_actual_model_context_and_records_contract(project_setup, monkeypatch, mode):
    client, store, engine, _, _ = project_setup
    project = confirmed_project(project_setup)
    body = complete_brief(project['documents']['brief']['content'])
    seen = []
    def planner(*args, **kwargs):
        brief = args[5]
        creative = brief['creative_planning']
        assert creative['mode'] == mode
        assert creative['locked'] == '保持品牌蓝'
        assert creative['flexible'] == '机位与文字组织可自主设计'
        assert 'Listing主图' in creative['hard_rules']
        assert '可选方法' in args[4] and '确认后' in args[4]
        assert brief['content_planning']['history'][0]['document_id'] == project['documents']['brief']['id']
        assert set(brief['content_planning']['history'][0]['shots'][0]) == {'id','name','objective','selling_point'}
        assert kwargs['response_check'](json.dumps(body)) is None
        seen.append(creative)
        return json.dumps(body), {'used_skills': []}
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    response, request = queue(client, project, creative_mode=mode, creative_locked='保持品牌蓝',
        creative_flexible='机位与文字组织可自主设计')
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    saved = client.get('/api/creation-projects/'+project['id']).json()
    assert saved['executions'][-1]['status'] == 'succeeded', saved['executions'][-1]
    contract = saved['documents']['brief']['content']['creative_contract']
    assert contract['mode'] == mode and contract['locked'] == '保持品牌蓝'
    assert len(seen) == 1 and not saved['documents']['brief']['confirmed_at']
    changed = client.post('/api/creation-projects/'+project['id']+'/stages/brief', json={
        **request, 'creative_mode': 'exploratory'})
    assert changed.status_code == 409


def explore(project_setup, monkeypatch):
    client, store, engine, _, _ = project_setup
    project = confirmed_project(project_setup)
    proposal = directions()
    def planner(*args, **kwargs):
        assert args[5]['creative_planning']['explore']
        assert 'shots' not in args[5]['output_schema']['properties']
        assert kwargs['response_check'](json.dumps(proposal)) is None
        bad = copy.deepcopy(proposal)
        bad['directions'][1]['composition'] = bad['directions'][0]['composition']
        assert kwargs['response_check'](json.dumps(bad))
        return json.dumps(proposal), {'used_skills': []}
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    response, _ = queue(client, project, creative_mode='exploratory', explore_directions=True,
        creative_locked='保留真实颜色', instruction='面向家庭庭院')
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    saved = client.get('/api/creation-projects/'+project['id']).json()
    assert saved['executions'][-1]['status'] == 'succeeded', saved['executions'][-1]
    assert saved['creative_directions']['directions'] == proposal['directions']
    assert saved['documents'] == project['documents']
    assert saved['stage'] == project['stage']
    with Session(engine) as session:
        assert not list(session.scalars(select(ImageJob)))
    return saved


def test_exploration_preserves_documents_and_selected_direction_reaches_complete_brief(project_setup, monkeypatch):
    client, store, _, _, _ = project_setup
    project = explore(project_setup, monkeypatch)
    before = project['documents']
    response = confirm_direction(client, project)
    assert response.status_code == 200, response.text
    project = client.get('/api/creation-projects/'+project['id']).json()
    assert project['creative_directions']['selected_direction_id'] == 'd2'
    assert project['creative_directions']['confirmed_at']
    assert not project['creative_directions']['context_changed']
    assert project['documents'] == before
    result = complete_brief(project['documents']['brief']['content'])
    def planner(*args, **kwargs):
        creative = args[5]['creative_planning']
        assert not creative['explore']
        assert creative['selected_direction'] == directions()['directions'][1]
        assert 'shots' in args[5]['output_schema']['properties']
        return json.dumps(result), {}
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    response, _ = queue(client, project, creative_mode='exploratory', creative_direction_id='d2',
        creative_locked='保留真实颜色', instruction='面向家庭庭院')
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    saved = client.get('/api/creation-projects/'+project['id']).json()
    assert saved['executions'][-1]['status'] == 'succeeded', saved['executions'][-1]
    assert saved['documents']['brief']['content']['creative_contract']['selected_direction']['id'] == 'd2'
    assert len(saved['documents']['brief']['content']['shots']) == 2
    # A new draft and different per-round instructions must not invalidate the
    # selected concept. Reuse it in a second, different planning operation.
    response, _ = queue(client, saved, creative_mode='exploratory', creative_direction_id='d2',
        creative_locked='保留品牌蓝', instruction='调整镜头，丰富环境', brief_mode='optimize')
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    saved = client.get('/api/creation-projects/'+project['id']).json()
    assert saved['executions'][-1]['status'] == 'succeeded'
    assert saved['creative_directions']['selected_direction_id'] == 'd2'
    assert saved['documents']['brief']['content']['creative_contract']['locked'] == '保留品牌蓝'


@pytest.mark.parametrize('change', ['instruction', 'locked', 'flexible', 'planning_mode', 'invalid_id'])
def test_round_requirements_preserve_confirmed_direction_but_invalid_id_is_rejected(project_setup, monkeypatch, change):
    client, store, _, _, _ = project_setup
    project = explore(project_setup, monkeypatch)
    project = confirm_direction(client, project, 'd1').json()
    options = dict(creative_mode='exploratory', creative_direction_id='d1',
        creative_locked='保留真实颜色', instruction='面向家庭庭院')
    if change == 'instruction': options['instruction'] = '工程证据优先'
    if change == 'locked': options['creative_locked'] = '标题放右边'
    if change == 'invalid_id': options['creative_direction_id'] = 'missing'
    if change == 'flexible': options['creative_flexible'] = '场景和机位可调整'
    if change == 'planning_mode': options.update(brief_mode='directed', planning_direction='家庭生活')
    response, _ = queue(client, project, **options)
    assert response.status_code == (422 if change == 'invalid_id' else 202), response.text
    with Session(store.engine) as session:
        executions = list(session.scalars(select(CreationExecution)))
        assert len(executions) == (1 if change == 'invalid_id' else 2)
        if change != 'invalid_id':
            payload = json.loads(next(row for row in executions if row.status == 'queued').input)
            assert payload['creative_planning']['selected_direction']['id'] == 'd1'
            assert payload['instruction'] == options['instruction']


def test_changed_product_or_style_requires_review_but_never_forced_reexploration(project_setup, monkeypatch):
    client, store, _, _, _ = project_setup
    project = confirm_direction(client, explore(project_setup, monkeypatch)).json()
    root = '/api/creation-projects/'+project['id']
    project = client.put(root, json={**project['settings'], 'title': project['title'],
        'style': '冷色纪实', 'revision': project['revision']}).json()
    assert project['creative_directions']['context_changed']
    response, _ = queue(client, project, creative_mode='exploratory', creative_direction_id='d2')
    assert response.status_code == 409 and '确认沿用' in response.text
    assert confirm_direction(client, project).status_code == 409
    response = confirm_direction(client, project, reuse_changed_context=True)
    assert response.status_code == 200, response.text
    project = response.json()
    assert not project['creative_directions']['context_changed']
    # Directions themselves remain exactly the original proposal.
    assert project['creative_directions']['directions'] == directions()['directions']
    response, _ = queue(client, project, creative_mode='exploratory', instruction='按最新资料重写')
    assert response.status_code == 202, response.text


def test_selection_must_be_confirmed_and_confirmation_is_revision_and_run_scoped(project_setup, monkeypatch):
    client, _, _, _, _ = project_setup
    project = explore(project_setup, monkeypatch)
    response, _ = queue(client, project, creative_mode='exploratory', creative_direction_id='d1')
    assert response.status_code == 409 and '确认此方向' in response.text
    assert confirm_direction(client, project, 'missing').status_code == 422
    assert confirm_direction(client, project, execution_id=str(uuid4())).status_code == 409
    assert confirm_direction(client, project, revision=project['revision']-1).status_code == 409
    confirmed = confirm_direction(client, project, 'd1')
    assert confirmed.status_code == 200
    saved = confirmed.json()
    assert saved['creative_preferences']['creative_direction_id'] == 'd1'
    # Selecting another card locally is not confirmation of that card.
    response, _ = queue(client, saved, creative_mode='exploratory', creative_direction_id='d2')
    assert response.status_code == 409


def test_failed_reexploration_keeps_confirmed_direction(project_setup, monkeypatch):
    client, store, _, _, _ = project_setup
    project = confirm_direction(client, explore(project_setup, monkeypatch)).json()
    saved = copy.deepcopy(project['creative_directions'])
    monkeypatch.setattr('app.skill_agent.plan_with_skills', lambda *args, **kwargs: ('{}', {}))
    response, _ = queue(client, project, creative_mode='exploratory', explore_directions=True)
    assert response.status_code == 202
    assert process_creation_one(store)
    project = client.get('/api/creation-projects/'+project['id']).json()
    assert project['executions'][-1]['status'] == 'failed'
    assert project['creative_directions'] == saved


def test_successful_reexploration_needs_new_confirmation_even_when_ids_repeat(project_setup, monkeypatch):
    client, store, _, _, _ = project_setup
    project = confirm_direction(client, explore(project_setup, monkeypatch)).json()
    old_run = project['creative_directions']['execution_id']
    response, _ = queue(client, project, creative_mode='exploratory', explore_directions=True)
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    project = client.get('/api/creation-projects/'+project['id']).json()
    assert project['executions'][-1]['status'] == 'succeeded'
    assert project['creative_directions']['execution_id'] != old_run
    assert project['creative_directions']['selected_direction_id'] == ''
    assert project['creative_directions']['confirmed_at'] is None
    assert confirm_direction(client, project, execution_id=old_run).status_code == 409
    response, _ = queue(client, project, creative_mode='exploratory', creative_direction_id='d2')
    assert response.status_code == 409


def test_exploration_requires_correct_stage_mode_and_explicit_selection(project_setup):
    client, _, _, _, _ = project_setup
    project = confirmed_project(project_setup)
    for options, status in [({'creative_mode':'exploratory'},409),
            ({'explore_directions':True},422), ({'creative_direction_id':'d1'},422)]:
        response, _ = queue(client, project, **options)
        assert response.status_code == status, response.text
    response = client.post('/api/creation-projects/'+project['id']+'/stages/prompts', json={
        'revision':project['revision'], 'request_id':str(uuid4()), 'creative_mode':'exploratory'})
    assert response.status_code == 422


def test_invalid_proposals_fail_without_replacing_previous_brief(project_setup, monkeypatch):
    client, store, _, _, _ = project_setup
    project = confirmed_project(project_setup)
    invalid = directions()
    invalid['directions'][0]['name'] = '   '
    monkeypatch.setattr('app.skill_agent.plan_with_skills', lambda *args, **kwargs: (json.dumps(invalid), {}))
    response, _ = queue(client, project, creative_mode='exploratory', explore_directions=True)
    assert response.status_code == 202
    assert process_creation_one(store)
    saved = client.get('/api/creation-projects/'+project['id']).json()
    assert saved['executions'][-1]['status'] == 'failed'
    assert not saved['creative_directions']
    assert saved['documents'] == project['documents']
