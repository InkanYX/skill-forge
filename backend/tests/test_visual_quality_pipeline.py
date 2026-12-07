import copy
import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.creation_materials import material_path
from app.database import ImageJob
from app.image_jobs import artifact
from app.image_quality_defaults import image_parameters
from app.standard_image_executor import execute_compatible
from app.visual_styles import bind_design_prompts, snapshot_style
from app.visual_quality import product_review_reference
from app.agent_review import CHECKS, VISUAL_CHECKS, parse_review
from test_creation_projects import project_setup, edit, confirm
from test_standard_images import standard
from test_project_delivery import finished, submitted
from test_prompt_language import english_design
from test_visual_design_v2 import shot
from test_image_jobs import png
from test_brief_requirements import complete_brief
from app.creation_projects import process_creation_one
from app.standard_image_worker import process_standard_one


def test_actual_request_keeps_reference_prompt_and_explicit_quality(tmp_path, monkeypatch):
    seen = []
    def generate(url, key, model, prompt, size, reference, **options):
        seen.append((model, prompt, reference, options))
        return png()
    monkeypatch.setattr('app.image_provider.generate_image', generate)
    profile = {'model': 'gpt-image-2.5-sunburst', 'base_url': 'https://provider.example/v1',
        'parameters': {'size': '2000x2000'}, 'edit_path': '/images/edits'}
    before = copy.deepcopy(profile)
    refs = [png(), png()]
    manifest = execute_compatible(tmp_path, profile, 'test-only', 'Exact approved scene.', refs)
    assert seen[0][:3] == (profile['model'], 'Exact approved scene.', refs)
    assert seen[0][3]['request_parameters'] == {'size': '2000x2000', 'quality': 'high', 'output_format': 'png'}
    assert seen[0][3]['endpoint_path'] == '/images/edits'
    assert manifest['parameters'] == seen[0][3]['request_parameters']
    assert (tmp_path / 'prompt.txt').read_text(encoding='utf-8') == 'Exact approved scene.'
    assert profile == before
    assert image_parameters('other-model', {'size': 'auto'}) == {'size': 'auto'}
    assert image_parameters(profile['model'], {'quality': 'medium', 'output_format': 'webp'}) == {
        'quality': 'medium', 'output_format': 'webp'}


def test_compact_design_is_actionable_and_not_a_second_campaign_brief():
    visual = snapshot_style({'preset': 'cinematic'})
    original = shot()
    content = {'prompts': [{'shot_id': 'scene', 'prompt': 'A specific usable garden environment.',
        'visual_design': english_design()}]}
    result = bind_design_prompts(content, {'shots': [original]}, visual)
    prompt = result['prompts'][0]['prompt']
    assert 'Composition: ' in prompt and 'Light and materials: ' in prompt
    assert prompt.count(english_design()['design']['camera']) == 1
    assert '"campaign_rules"' not in prompt and '"rationale"' not in prompt
    assert visual['rules'] not in prompt
    assert bind_design_prompts(result, {'shots': [original]}, visual) == result
    changed = copy.deepcopy(original)
    changed['design']['camera'] = 'High angle establishing shot.'
    with pytest.raises(ValueError, match='重新编写'):
        bind_design_prompts(result, {'shots': [changed]}, visual)


def test_style_reference_is_never_used_as_product_identity_for_review():
    assert product_review_reference([b'style', b'product'], [{'role': 'style'}, {'role': 'product'}]) == b'product'
    assert product_review_reference(b'style', [{'role': 'style'}]) is None
    assert product_review_reference([b'legacy', b'other'], []) == b'legacy'


def test_visual_review_cannot_pass_by_checking_only_technical_requirements():
    report = {'status': 'passed', 'summary': 'Product is intact.',
        'checks': [{'item': item, 'status': 'passed', 'detail': 'Observed in actual preview.'} for item in CHECKS]}
    assert parse_review(json.dumps(report))['status'] == 'passed'
    assert parse_review(json.dumps(report), require_visual=True)['status'] == 'uncertain'
    report['visual_checks'] = [{'item': item, 'status': 'passed', 'detail': 'Concrete observed scene decision.'} for item in VISUAL_CHECKS]
    assert parse_review(json.dumps(report), require_visual=True)['status'] == 'passed'
    report['visual_checks'][1].update(status='rework', detail='Side wall fills the frame; shift viewpoint toward the usable entrance.')
    checked = parse_review(json.dumps(report), require_visual=True)
    assert checked['status'] == 'rework'
    assert any(item['item'] == 'visual_composition' for item in checked['checks'])


def test_approval_saves_real_native_anchor_preserves_history_and_is_idempotent(project_setup):
    client, _, engine, directory, _ = project_setup
    source = finished(project_setup)
    job_id = source['images'][0]['id']
    url = f"/api/creation-projects/{source['id']}/style-anchor/{job_id}"
    before_prompts = source['documents']['prompts']['content']
    result = client.post(url, json={'revision': source['revision']})
    assert result.status_code == 200, result.text
    saved = result.json()
    anchor = saved['style_anchor']
    assert anchor['job_id'] == job_id and anchor['approved_at']
    assert material_path(directory, source['id'], anchor['material_id']).read_bytes() == artifact(directory, job_id, 'result.png').read_bytes()
    assert saved['documents']['analysis']['id'] == source['documents']['analysis']['id']
    assert saved['documents']['brief']['content'] == source['documents']['brief']['content']
    assert saved['documents']['brief']['confirmed_at'] is None and saved['documents']['prompts'] is None
    assert saved['documents']['brief']['id'] != source['documents']['brief']['id']
    assert anchor['needs_refinement'] and anchor['source_shot_id'] == 'scene'
    assert any(entry['stage'] == 'prompts' and entry['content'] == before_prompts for entry in saved['history'])
    assert len(saved['images']) == len(source['images'])
    again = client.post(url, json={'revision': source['revision']})
    assert again.status_code == 200 and again.json()['revision'] == saved['revision']
    deleted = client.delete(f"/api/creation-projects/{saved['id']}/materials/{anchor['material_id']}?revision={saved['revision']}")
    assert deleted.status_code == 200 and deleted.json()['style_anchor'] is None
    assert artifact(directory, job_id, 'result.png').is_file()


def test_anchor_cannot_use_queued_or_other_projects_images(project_setup):
    client, _, engine, _, _ = project_setup
    source = submitted(project_setup)
    job_id = source['images'][0]['id']
    url = f"/api/creation-projects/{source['id']}/style-anchor/{job_id}"
    assert client.post(url, json={'revision': source['revision']}).status_code == 409
    with Session(engine) as session, session.begin():
        job = session.get(ImageJob, job_id)
        job.owner_id = 'another-account'
    assert client.post(url, json={'revision': source['revision']}).status_code == 404


def test_approved_anchor_and_product_references_reach_actual_execution_together(project_setup):
    client, store, _, _, _ = project_setup
    source = finished(project_setup)
    brief = complete_brief(source['documents']['brief']['content'])
    prompts = source['documents']['prompts']['content']
    saved = client.post(f"/api/creation-projects/{source['id']}/style-anchor/{source['images'][0]['id']}",
        json={'revision': source['revision']}).json()
    anchor = saved['style_anchor']['material_id']
    for shot in brief['shots']:
        shot['reference_ids'].append(anchor)
        shot['production']['reference_roles'].append({'material_id': anchor, 'role': 'style',
            'usage': 'Use accepted light and composition, never as product geometry evidence.'})
    saved = confirm(client, edit(client, saved, 'brief', brief), 'brief')
    saved = confirm(client, edit(client, saved, 'prompts', prompts), 'prompts')
    response = client.post(f"/api/creation-projects/{saved['id']}/generate", json={
        'revision': saved['revision'], 'request_id': str(uuid4()), 'shot_ids': ['detail']})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    calls = []
    from test_project_delivery import executor
    def capture(directory, profile, key, prompt, reference):
        calls.append((profile, prompt, reference))
        return executor(directory, profile, key, prompt, reference)
    assert process_standard_one(store, capture)
    profile, prompt, reference = calls[0]
    assert len(reference) == 3
    assert [entry['role'] for entry in profile['reference_manifest']] == ['product', 'product', 'style']
    assert profile['reference_manifest'][-1]['material_id'] == anchor
    assert profile['visual_concept'] == brief['shots'][1]['visual_concept']
    assert prompt == prompts['prompts'][1]['prompt']


def test_anchor_continuation_keeps_slots_and_passes_actual_anchor_to_prompt_stage(project_setup):
    from app.database import CreationExecution
    client, store, engine, _, _ = project_setup
    source = finished(project_setup)
    source = confirm(client, edit(client, source, 'brief', complete_brief(source['documents']['brief']['content'])), 'brief')
    anchor_id = source['images'][0]['id']
    saved = client.post(f"/api/creation-projects/{source['id']}/style-anchor/{anchor_id}", json={'revision': source['revision']}).json()
    before = copy.deepcopy(saved['documents']['brief']['content'])
    identifier = str(uuid4())
    response = client.post(f"/api/creation-projects/{saved['id']}/stages/brief", json={
        'revision': saved['revision'], 'request_id': identifier, 'brief_mode': 'optimize', 'continue_from_anchor': True})
    assert response.status_code == 202, response.text
    def planner(_store, _execution, _project, payload, stage):
        assert payload['continue_from_anchor'] and payload['current_draft'] == before
        result = copy.deepcopy(before)
        result['shots'][0]['content'] = 'MODEL MUST NOT REDESIGN THE APPROVED SHOT'
        result['shots'][1].update(copy='MODEL CHANGED COPY', reference_ids=[])
        return result, {}
    assert process_creation_one(store, planner)
    updated = client.get('/api/creation-projects/' + saved['id']).json()
    with Session(engine) as session:
        task = session.get(CreationExecution, identifier)
        assert task.status == 'succeeded', task.error
    assert updated['style_anchor']['needs_refinement'] is False
    result = updated['documents']['brief']['content']
    assert result['shots'][0] == before['shots'][0]
    assert result['shots'][1]['copy'] == before['shots'][1]['copy']
    assert result['shots'][1]['reference_ids'] == [*before['shots'][1]['reference_ids'], saved['style_anchor']['material_id']]
    assert result['shots'][1]['production']['reference_roles'][-1]['role'] == 'style'
    assert updated['documents']['prompts'] is None
    assert updated['images'] == saved['images']
