import copy
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.creation_projects import process_creation_one
from app.creation_skills import planning_snapshot, snapshot_for, run_snapshot
from app.database import CreationExecution, ImageJob
from app.image_purpose import main_shot_ids, project_image_type, resolved_shot_size
from app.image_workflows import NAMES, EXPERIMENTAL, definitions, instructions, normalize, review_rules
from app.skill_agent import plan_with_skills
from test_creation_projects import project_setup, confirmed_project, edit, confirm
from test_standard_images import standard
from test_brief_requirements import complete_brief


def choice(name=NAMES[0], **options):
    return normalize({'mode': 'isolated', 'workflow': name, 'options': options})


def make_plan(setup, selection):
    client, _, _, _, _ = setup
    source = confirmed_project(setup)
    response = client.post('/api/creation-projects', json={'title': '独立制作测试', 'kind': 'plan',
        'source_product_id': source['id'], 'goal': '产品信息图', 'skill': selection, 'image_count': 2,
        'planning_model': 'planner', 'image_model': 'image-editor',
        'visual_style': {'preset': 'immersive', 'variation': 'rich', 'density': 'high', 'palette': '旧配色'}})
    assert response.status_code == 201, response.text
    return response.json()


def test_upstream_catalog_and_template_specific_variants():
    baoyu, ecom, experimental = definitions()
    assert len(baoyu['layouts']) == 21 and len(baoyu['styles']) == 22
    assert len(ecom['templates']) == 25
    lifestyle = next(t for t in ecom['templates'] if t['id'] == '02-lifestyle-scene')
    assert {v['id'] for v in lifestyle['variants']} == {'morning', 'cozy', 'outdoor', 'luxury'}
    assert experimental['id'] == EXPERIMENTAL and experimental['defaults']['output'] == 'listing'


@pytest.mark.parametrize('value', [
    {'mode': 'isolated', 'workflow': 'premium-product-image-workflow'},
    {'mode': 'isolated', 'workflow': NAMES[0], 'allow_auto': True},
    {'mode': 'isolated', 'workflow': NAMES[0], 'skills': [{'skill_id': 'other'}]},
    {'mode': 'isolated', 'workflow': NAMES[0], 'options': {'layout': '../../SKILL'}},
    {'mode': 'isolated', 'workflow': NAMES[0], 'options': {'template': 'foreign'}},
    {'mode': 'isolated', 'workflow': NAMES[1], 'options': {'template': '02-lifestyle-scene', 'variant': 'fake'}},
    {'mode': 'isolated', 'workflow': EXPERIMENTAL, 'options': {'output': 'a_plus'}},
])
def test_invalid_selections_are_rejected(value):
    with pytest.raises(HTTPException): normalize(value)


@pytest.mark.parametrize('name', NAMES)
def test_snapshot_mounts_only_selected_skill_and_real_resources(project_setup, tmp_path, name):
    _, _, engine, storage, _ = project_setup
    selected = choice(name)
    snap = snapshot_for(engine, storage, None, 'A+商品图', selected)
    snap = planning_snapshot(engine, storage, None, snap, 'a_plus')
    assert [x['name'] for x in snap['catalog']] == [name]
    assert snap['companions'] == [] and snap['pinned'] == [snap['primary']['skill_id']]
    seen = []
    def provider(messages, tools):
        seen.append(json.dumps(messages, ensure_ascii=False))
        return {'content': '{"status":"ok"}'}
    _, trace = plan_with_skills(engine, storage, tmp_path / 'mount', snap, instructions(selected), {}, provider)
    assert {x['name'] for x in trace['used_skills']} == {name}
    paths = [x['path'] for x in trace['files']]
    for path in snap['required_resources'][snap['primary']['skill_id']]:
        assert any(x.endswith(path) for x in paths)
    assert '旧主图' not in seen[0]
    if name == NAMES[0]:
        assert '## Structure' in seen[0] and '## Color Palette' in seen[0]
    elif name == NAMES[1]:
        assert 'prompt_template' in seen[0]
    else:
        assert '最终提示词约定' in seen[0] and '逐张设计：统一质感' in seen[0]
        assert '十段式英文成品模板' not in seen[0]
    legacy = snapshot_for(engine, storage, None, '旧流程')
    assert not set(NAMES) & {x['name'] for x in legacy['catalog']}
    assert planning_snapshot(engine, storage, None, legacy, 'a_plus')['primary']['name'] == 'premium-product-image-workflow'


def test_image_type_and_canvas_do_not_inherit_listing_defaults():
    settings = {'skill': choice(), 'goal': '商品套图主图 A+'}
    assert project_image_type(settings) == 'detail'
    assert main_shot_ids(settings, {'shots': [{'id': 'one', 'name': '主图'}]}) == set()
    assert resolved_shot_size(settings) == '2400x1350'
    for output, size in [('detail', '1600x2400'), ('listing', '2000x2000'), ('a_plus', '1464x600')]:
        settings['skill'] = choice(NAMES[1], output=output)
        assert project_image_type(settings) == output
        assert resolved_shot_size(settings) == size
    assert resolved_shot_size(settings, '1200x900') == '1200x900'


@pytest.mark.parametrize('name', NAMES)
def test_plan_to_prompt_to_images_preserves_independent_workflow(project_setup, monkeypatch, name):
    client, store, engine, directory, _ = project_setup
    plan = make_plan(project_setup, choice(name))
    assert plan['settings']['visual_style'] is None and not plan['settings']['learning']['enabled']
    content = complete_brief({'shots': [{'id': 'one', 'name': '信息图一', 'content': '已确认产品说明',
        'copy': 'Accurate Product Features', 'reference_ids': [plan['materials'][0]['id']]},
        {'id': 'two', 'name': '信息图二', 'content': '结构关系', 'reference_ids': [plan['materials'][1]['id']]}]})
    if name == EXPERIMENTAL:
        content['shots'][0]['copy'] = ''
    def planner(_engine, _storage, _directory, snapshot, policy, brief, provider, **options):
        assert snapshot['workflow_selection']['workflow'] == name
        assert [x['name'] for x in snapshot['catalog']] == [name]
        assert brief['settings']['visual_style'] is None and brief['template'] is None
        assert '商业摄影质感' not in policy and '套图与A+画册制作' not in policy
        assert 'creative_planning' not in brief
        if brief['stage'] == 'brief':
            value = content
        else:
            value = {'prompts': [{'shot_id': shot['id'], 'prompt': ('Show the complete product in its approved scene, without text or people.'
                                 if name == EXPERIMENTAL and shot['id'] == 'one' else 'Use the approved layout. Exact labels: "Accurate Product Features".'),
                                 'reference_ids': shot['reference_ids']} for shot in content['shots']]}
        assert options['response_check'](json.dumps(value)) is None
        return json.dumps(value), {'used_skills': [{'name': name}]}
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    for stage in ('brief', 'prompts'):
        response = client.post(f"/api/creation-projects/{plan['id']}/stages/{stage}",
            json={'revision': plan['revision'], 'request_id': str(uuid4()), **({'brief_mode': 'replan'} if stage == 'brief' else {})})
        assert response.status_code == 202, response.text
        assert process_creation_one(store)
        plan = client.get('/api/creation-projects/' + plan['id']).json()
        assert plan['executions'][-1]['status'] == 'succeeded', plan['executions'][-1]
        plan = confirm(client, plan, stage)
    assert plan['documents']['brief']['content']['shots'][0]['size'] == resolved_shot_size({'skill': plan['skill']})
    changed = copy.deepcopy(plan['skill']); changed['workflow'] = NAMES[1] if name == NAMES[0] else NAMES[0]
    response = client.put('/api/creation-projects/' + plan['id'], json={**plan['settings'], 'title': plan['title'],
        'revision': plan['revision'], 'skill': changed})
    assert response.status_code == 409 and '固定' in response.text
    response = client.post(f"/api/creation-projects/{plan['id']}/generate", json={'revision': plan['revision'],
        'request_id': str(uuid4()), 'shot_ids': ['one', 'two'], 'image_model': 'image-editor'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        jobs = session.query(ImageJob).filter(ImageJob.task_id == plan['id']).all()
        assert len(jobs) == 2
        for job in jobs:
            profile = json.loads(job.execution_profile)
            assert profile['skill_workflow']['workflow_selection']['workflow'] == name
            assert profile['preserve_prompt'] and profile['prepared_by_agent']
            assert profile['parameters']['size'] == resolved_shot_size({'skill': plan['skill']})
            assert '[Approved visual design' not in job.prompt
        source = jobs[0]
        follow = run_snapshot(engine, directory, SimpleNamespace(source_job_id=source.id, owner_id=source.owner_id,
            goal='改图', instruction='改光线'))
        assert follow['workflow_selection'] == choice(name)
        assert [x['name'] for x in follow['catalog']] == [name]


def test_diagram_review_has_independent_acceptance(project_setup, monkeypatch, tmp_path):
    from app.skill_image_workflow import review
    from test_image_jobs import png
    _, store, _, _, _ = project_setup
    (tmp_path / 'result.png').write_bytes(png())
    captured = []
    def vision(*args, **kwargs):
        captured.append(args[4])
        checks = [{'item': key, 'status': 'passed', 'detail': '符合确认要求'} for key in
            ('structure', 'quantity', 'proportion', 'material', 'color', 'text', 'lighting', 'requirements')]
        return json.dumps({'status': 'passed', 'summary': '符合信息图要求', 'checks': checks})
    monkeypatch.setattr('app.agent_runtime._vision', vision)
    store.resolve_vision = lambda owner: ('https://provider.example', 'not-a-key', 'vision')
    store.parameters = lambda owner, kind: {}
    result = review(store, None, tmp_path, '信息图', 'Approved diagram', None,
        {'skill_workflow': {'workflow_selection': choice()}})
    assert result['status'] == 'passed'
    assert '商业摄影质感' not in captured[0]
    assert '平面信息图无需真实摄影' in captured[0]


def test_experimental_listing_boundaries_and_legacy_aplus(project_setup):
    _, _, engine, storage, _ = project_setup
    selected = choice(EXPERIMENTAL, campaign='每张不同排版，冷调建筑摄影')
    settings = {'skill': selected, 'goal': 'A+手机端'}
    assert project_image_type(settings) == 'listing'
    assert resolved_shot_size(settings) == '2000x2000'
    assert main_shot_ids(settings, {'shots': [{'id': 'first', 'name': '场景'}, {'id': 'second', 'name': '结构'}]}) == {'first'}
    legacy = snapshot_for(engine, storage, None, 'A+')
    snap = planning_snapshot(engine, storage, None, legacy, 'a_plus')
    assert snap['primary']['name'] == 'premium-product-image-workflow'
    assert [item['name'] for item in snap['companions']] == ['amazon-a-plus']
    assert EXPERIMENTAL not in {item['name'] for item in snap['catalog']}


@pytest.mark.parametrize('direction', ['auto', 'immersive', 'editorial', 'cinematic', 'technical', 'minimal', 'informative'])
def test_experimental_direction_is_loaded_as_actual_context(project_setup, tmp_path, direction):
    _, _, engine, storage, _ = project_setup
    selected = choice(EXPERIMENTAL, direction=direction)
    snapshot = snapshot_for(engine, storage, None, '商品套图', selected)
    captured = []
    def provider(messages, tools):
        captured.append(json.dumps(messages, ensure_ascii=False))
        return {'content': '{"status":"ok"}'}
    _, trace = plan_with_skills(engine, storage, tmp_path / direction, snapshot, instructions(selected), {}, provider)
    assert any(entry['path'].endswith(f'directions/{direction}.md') for entry in trace['files'])
    assert '每条最终提示词' in captured[0] if direction == 'immersive' else '最终提示词' in captured[0]
    assert {item['name'] for item in trace['used_skills']} == {EXPERIMENTAL}
