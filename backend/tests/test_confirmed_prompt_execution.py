import json

import pytest
from sqlalchemy.orm import Session

from app.agent_tools import lint_prompt, unfilled_prompt_variables
from app.database import ImageJob
from app.image_provider import GenerationError
from app.skill_image_workflow import accept_final_prompt, prepare
from app.standard_image_worker import process_standard_one
from test_creation_skills import workflow, submit
from test_standard_images import standard, fake_executor
from test_image_jobs import png


def test_system_design_delimiters_are_not_variables_but_contents_are_checked():
    text = '\n[Approved visual design v2]\nUse [PRODUCT_NAME] with color [255, 255, 255].\n[/Approved visual design v2]'
    assert unfilled_prompt_variables(text) == ['[PRODUCT_NAME]']
    assert unfilled_prompt_variables(text.replace('[PRODUCT_NAME]', 'carport')) == []
    assert not [item for item in lint_prompt(text.replace('[PRODUCT_NAME]', 'carport')) if item['severity'] == 'error']
    assert unfilled_prompt_variables('[Approved visual design v3]') == ['[Approved visual design v3]']


@pytest.mark.parametrize('prompt,reference,reason', [
    ('   ', None, '为空'),
    ('Show [PRODUCT_NAME]', None, '未填写'),
    ('Product scene', [b''], '参考图'),
])
def test_confirmed_prompt_rejects_only_missing_inputs(tmp_path, prompt, reference, reason):
    with pytest.raises(GenerationError, match=reason):
        accept_final_prompt({}, tmp_path, prompt, reference)
    assert not (tmp_path / 'final-prompt-execution.json').exists()


def test_direct_prepare_of_confirmed_prompt_does_not_resolve_models(tmp_path):
    text = '  Final silver frame prompt.\n[Approved visual design v2]\nscene\n[/Approved visual design v2]\n'
    assert prepare(None, None, {'prepared_by_agent': True}, tmp_path, text, [png()]) == text


def test_missing_reference_fails_before_provider_and_next_image_still_runs(workflow):
    client, store, engine, directory, config, captured = workflow
    images, _ = submit(workflow, count=2, reference=png())
    with Session(engine) as session, session.begin():
        for item in images:
            row = session.get(ImageJob, item['id'])
            profile = json.loads(row.execution_profile)
            profile.update(prepared_by_agent=True, skill_refresh_required=True)
            row.execution_profile = json.dumps(profile)
    (directory / 'image-jobs' / images[0]['id'] / 'reference.png').unlink()
    assert process_standard_one(store, lambda *args: pytest.fail('Missing reference must not call provider'))
    assert client.get('/api/image-jobs/' + images[0]['id']).json()['status'] == 'failed'
    assert process_standard_one(store, fake_executor)
    assert client.get('/api/image-jobs/' + images[1]['id']).json()['status'] == 'succeeded'
