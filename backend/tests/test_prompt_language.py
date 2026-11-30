import copy
import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.creation_projects import process_creation_one
from app.database import CreationDocument, CreationProject
from app.visual_styles import (DESIGN_START, DESIGN_END, bind_design_prompts,
    snapshot_style, has_untranslated_instructions, validate_english_visual_design)
from test_creation_projects import project_setup, confirmed_project, confirm
from test_standard_images import standard
from test_visual_design_v2 import shot


def english_design(style='cinematic'):
    return {'signature': 'Narrative camera, directional lighting and clear focal depth.',
        'design': {'style': style, 'composition': 'Product on the right, occupying sixty percent of the frame.',
            'camera': 'Low angle wide establishing shot.',
            'depth': 'Foreground leaves, midground product and distant garden.',
            'lighting': 'Soft backlight from the upper left; preserve the real product color.',
            'typography': 'No added text or graphics; preserve existing product markings.',
            'rationale': 'Use a low viewpoint and three spatial layers for a cinematic scene.'},
        'layout': 'Product on the right; natural negative space on the left.',
        'campaign_rules': 'Preserve the confirmed SKU, facts and brand palette. Vary compositions between images. '
            'Use complete immersive scenes with real scale and clear evidence. '
            'Listing main images show only the product; A+ modules may carry approved copy.'}


def test_english_contract_survives_save_and_keeps_actual_copy_language():
    chosen = snapshot_style({'preset': 'cinematic', 'palette': '品牌蓝'})
    original = shot()
    original['copy'] = '清凉空间\n轻松搭建'
    before = copy.deepcopy(original)
    draft = {'prompts': [{'shot_id': 'scene',
        'prompt': 'Create a complete garden scene. Exact copy: "清凉空间", "轻松搭建".',
        'visual_design': english_design()}]}
    result = bind_design_prompts(draft, {'shots': [original]}, chosen, {'scene'})
    prompt = result['prompts'][0]['prompt']
    assert not has_untranslated_instructions(prompt, original['copy'])
    assert 'Low angle wide establishing shot.' in prompt
    assert 'Product-only main image: no added text, icons' in prompt
    assert '低机位' not in prompt and chosen['rules'] not in prompt
    assert 'visual_design' not in result['prompts'][0]
    # Saving/confirming must reuse the translated block, not append Chinese again.
    assert bind_design_prompts(result, {'shots': [original]}, chosen, {'scene'}) == result
    assert prompt.count(DESIGN_START) == 1 and original == before
    edited = copy.deepcopy(result)
    edited['prompts'][0]['prompt'] = '产品放在左侧。\n' + prompt
    with pytest.raises(ValueError, match='正文仍含中文'):
        bind_design_prompts(edited, {'shots': [original]}, chosen, {'scene'})
    changed = copy.deepcopy(chosen)
    changed['rules'] += '新的已确认要求'
    with pytest.raises(ValueError, match='重新编写'):
        bind_design_prompts(result, {'shots': [original]}, changed)


def test_untranslated_instructions_cannot_hide_outside_approved_copy():
    assert not has_untranslated_instructions('Render "清凉空间" and "轻松搭建".', '清凉空间\n轻松搭建')
    assert has_untranslated_instructions('Render "清凉空间". 产品放在左侧。', '清凉空间')
    translated = english_design()
    translated['design']['camera'] = '低机位广角全景'
    with pytest.raises(ValueError, match='中文作图指令'):
        validate_english_visual_design(translated, shot())
    with pytest.raises(ValueError, match='不能改变'):
        validate_english_visual_design(english_design('minimal'), shot())


def test_generated_english_contract_is_confirmed_and_inherits_references(project_setup, monkeypatch):
    client, store, engine, _, _ = project_setup
    project = confirmed_project(project_setup)
    root = '/api/creation-projects/' + project['id']
    chosen = snapshot_style({'preset': 'cinematic'})
    # Seed a confirmed v2 brief without making any real text or image calls.
    with Session(engine) as session, session.begin():
        row = session.get(CreationProject, project['id'])
        data = json.loads(row.content)
        data['visual_style_snapshot'] = chosen
        data['visual_style'] = chosen['selection']
        row.content = json.dumps(data)
        doc = session.get(CreationDocument, data['active']['brief'])
        brief = json.loads(doc.content)
        for item in brief['shots']:
            item['design'] = shot()['design']
            item['layout'] = shot()['layout']
        doc.content = json.dumps(brief)
    seen = []
    def planner(*args, **kwargs):
        model_input = args[5]
        schema = model_input['output_schema']
        assert 'visual_design' in schema['$defs']['PromptText']['required']
        assert model_input['settings']['visual_style'] == chosen
        assert '全部使用英文' in args[4]
        raw = {'prompts': [{'shot_id': item['id'], 'prompt': 'Show the complete original product in the garden.',
            'visual_design': english_design()} for item in model_input['previous']['brief']['shots']]}
        checker = kwargs['response_check']
        assert checker(json.dumps(raw)) is None
        bad = copy.deepcopy(raw)
        bad['prompts'][0]['prompt'] += ' 产品居右。'
        assert checker(json.dumps(bad))
        bad = copy.deepcopy(raw)
        del bad['prompts'][0]['visual_design']
        assert checker(json.dumps(bad))
        seen.append(raw)
        return json.dumps(raw), {'used_skills': [], 'files': []}
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    queued = client.post(root + '/stages/prompts', json={
        'revision': project['revision'], 'request_id': str(uuid4())})
    assert queued.status_code == 202, queued.text
    assert process_creation_one(store)
    saved = client.get(root).json()
    assert saved['executions'][-1]['status'] == 'succeeded', saved['executions'][-1]
    assert len(seen) == len(brief['shots'])
    for entry, source in zip(saved['documents']['prompts']['content']['prompts'], brief['shots']):
        assert not has_untranslated_instructions(entry['prompt'])
        assert entry['reference_ids'] == source['reference_ids']
        assert entry['prompt'].count(DESIGN_START) == 1
        assert DESIGN_END in entry['prompt']
    content = saved['documents']['prompts']['content']
    saved = confirm(client, saved, 'prompts')
    assert saved['documents']['prompts']['content'] == content

