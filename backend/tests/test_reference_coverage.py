import copy
import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.reference_coverage import resolve_coverage, validate_coverage
from app.planning_json import BriefResponseRepair
from app.creation_projects import process_creation_one
from app.database import CreationExecution
from test_creation_projects import project_setup, confirmed_project, edit, confirm
from test_brief_requirements import complete_brief
from test_standard_images import standard
from test_project_delivery import executor
from app.standard_image_worker import process_standard_one


def catalog():
    return [{'id': f'p{i}', 'media_type': 'image/jpeg', 'kind': '产品图', 'pages': 1} for i in range(10)] + [
        {'id': 'manual', 'media_type': 'application/pdf', 'kind': '说明书', 'pages': 35}]


def coverage(feature='整体外观', kind='identity', sources=None):
    return {'feature': feature, 'kind': kind, 'handling': 'depict',
            'sources': sources if sources is not None else [{'material_id': 'p0'}],
            'note': '依据实际查看的原件核对本张画面中的连接及轮廓。'}


def shot():
    return {'id': 's', 'reference_ids': ['p0'], 'evidence_pages': [], 'production': {
        'reference_roles': [{'material_id': 'p0', 'role': 'product', 'usage': '核对产品整体形状。'}],
        'reference_coverage': [coverage(), coverage('屋顶连接与支撑', 'structure', [{'material_id': 'p1'}, {'material_id': 'manual', 'page': 33}])]}}


def test_explicit_structure_sources_are_really_added_and_input_is_untouched():
    original = shot()
    saved = copy.deepcopy(original)
    result = resolve_coverage(original, catalog())
    assert original == saved
    assert result['reference_ids'] == ['p0', 'p1']
    assert result['evidence_pages'][0]['page'] == 33
    assert result['production']['reference_roles'][1]['role'] == 'structure'
    validate_coverage(result, required=True)


def test_essential_structure_replaces_optional_style_within_eight():
    original = shot()
    original['reference_ids'] = [f'p{i}' for i in range(8)]
    original['production']['reference_roles'] += [{'material_id': f'p{i}', 'role': 'style', 'usage': '只参考视觉排版。'} for i in range(2, 8)]
    result = resolve_coverage(original, catalog())
    assert len(result['reference_ids']) + len(result['evidence_pages']) == 8
    assert result['reference_ids'][:2] == ['p0', 'p1']
    assert 'p7' not in result['reference_ids']


@pytest.mark.parametrize('source', [
    {'material_id': 'foreign'}, {'material_id': 'manual'},
    {'material_id': 'manual', 'page': 36}, {'material_id': 'p1', 'page': 2},
])
def test_invalid_or_foreign_sources_go_back_to_planner(source):
    value = shot();value['production']['reference_coverage'][1]['sources'] = [source]
    with pytest.raises(ValueError): resolve_coverage(value, catalog())


def test_image_viewer_page_one_is_normalized_while_pdf_pages_are_preserved():
    value = shot()
    value['production']['reference_coverage'][0]['sources'][0]['page'] = 1
    value['production']['reference_coverage'][1]['sources'][0]['page'] = 1
    saved = copy.deepcopy(value)
    result = resolve_coverage(value, catalog())
    assert value == saved
    assert result['reference_ids'] == ['p0', 'p1']
    assert result['production']['reference_coverage'][0]['sources'] == [{'material_id': 'p0'}]
    assert result['production']['reference_coverage'][1]['sources'] == [
        {'material_id': 'p1'}, {'material_id': 'manual', 'page': 33}]
    assert [(p['material_id'], p['page']) for p in result['evidence_pages']] == [('manual', 33)]
    validate_coverage(result, required=True)
    assert resolve_coverage(result, catalog()) == result


def test_image_page_one_does_not_bypass_style_reference_rejection():
    value = shot()
    value['production']['reference_coverage'][1]['sources'] = [{'material_id': 'p1', 'page': 1}]
    value['production']['reference_roles'].append({'material_id': 'p1', 'role': 'style', 'usage': '只参考风格。'})
    with pytest.raises(ValueError, match='风格'):
        resolve_coverage(value, catalog())


def test_invalid_pdf_page_error_identifies_the_material_and_valid_range():
    value = shot()
    value['production']['reference_coverage'][1]['sources'] = [{'material_id': 'manual', 'page': 36}]
    with pytest.raises(ValueError, match='manual.*第36页.*35页'):
        resolve_coverage(value, catalog())


def test_style_cannot_claim_structure_and_essential_overflow_is_not_silently_cut():
    value = shot();value['production']['reference_roles'].append({'material_id': 'p1', 'role': 'style', 'usage': '视觉风格参考。'})
    with pytest.raises(ValueError, match='风格'): resolve_coverage(value, catalog())
    value = shot();value['production']['reference_coverage'][1]['sources'] = [{'material_id': f'p{i}'} for i in range(1,9)]
    with pytest.raises(ValueError, match='超过8'): resolve_coverage(value, catalog())


def test_missing_evidence_and_forged_coverage_are_rejected_but_legacy_is_readable():
    validate_coverage({'reference_ids': ['p0']})
    with pytest.raises(ValueError, match='缺少逐图'): validate_coverage({}, required=True)
    with pytest.raises(ValueError, match='实际参考'): validate_coverage(shot(), required=True)
    value = resolve_coverage(shot(), catalog())
    value['production']['reference_coverage'][1]['sources'] = []
    with pytest.raises(ValueError, match='缺少实际'): validate_coverage(value)


def test_bounded_repair_can_fix_only_failed_shot_reference_selection(tmp_path):
    repair = BriefResponseRepair(tmp_path, allow_reference_updates=True)
    body = {'shots': [shot(), {**shot(), 'id': 'keep'}]}
    repair.request_updates(body, {'s': '补选连接件依据'}, {})
    result = json.loads(repair.normalize(json.dumps({'shot_updates': [{'id':'s', 'reference_ids':['p0','p1']}]})))
    assert result['shots'][0]['reference_ids'] == ['p0','p1']
    assert result['shots'][1] == body['shots'][1]


def test_planning_checks_missing_coverage_and_saves_explicit_supplement(project_setup, monkeypatch):
    client, store, engine, _, _ = project_setup
    project = confirmed_project(project_setup)
    body = complete_brief(project['documents']['brief']['content'])
    # Simulate a planner citing an existing product image that was not selected.
    refs = body['shots'][0]['reference_ids']
    assert refs
    body['shots'][0]['reference_ids'] = []
    body['shots'][0]['production']['reference_roles'] = []
    def planner(_engine, _storage, _directory, _snapshot, instructions, brief, provider, **options):
        assert 'reference_coverage' in instructions
        invalid = copy.deepcopy(body);invalid['shots'][0]['production'].pop('reference_coverage')
        assert 'reference_coverage' in options['response_check'](json.dumps(invalid))
        assert options['response_check'](json.dumps(body)) is None
        return json.dumps(body), {}
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    execution = str(uuid4())
    response = client.post('/api/creation-projects/'+project['id']+'/stages/brief', json={
        'revision':project['revision'], 'request_id':execution, 'brief_mode':'replan'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        row = session.get(CreationExecution, execution)
        assert row.status == 'succeeded', row.error
    saved = client.get('/api/creation-projects/'+project['id']).json()['documents']['brief']['content']['shots'][0]
    assert saved['reference_ids'] == refs
    assert saved['production']['reference_roles']
    prompt_content = project['documents']['prompts']['content']
    updated = client.get('/api/creation-projects/'+project['id']).json()
    updated = confirm(client, updated, 'brief')
    updated = confirm(client, edit(client, updated, 'prompts', prompt_content), 'prompts')
    response = client.post('/api/creation-projects/'+project['id']+'/generate', json={
        'revision':updated['revision'], 'request_id':str(uuid4()), 'shot_ids':[saved['id']]})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    generated, reviewed = [], []
    def capture(folder, profile, key, prompt, references):
        assert [entry['material_id'] for entry in profile['reference_manifest']] == refs
        assert profile['shot_production']['reference_coverage']
        assert prompt == prompt_content['prompts'][0]['prompt']
        generated.extend(references)
        return executor(folder, profile, key, prompt, references)
    def reviewer(*args, **kwargs):
        reviewed.extend(args[-1] if isinstance(args[-1], list) else [args[-1]])
        return {'status':'uncertain', 'summary':'Needs manual review', 'checks':[], 'compared_reference':True}
    assert process_standard_one(store, capture, reviewer=reviewer)
    assert len(generated) == len(refs) and reviewed == generated
