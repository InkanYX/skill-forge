import hashlib
import io
import json

import pytest
from PIL import Image

from app.image_jobs import artifact
from app.image_provider import GenerationError
from app.image_revision import RevisionPlan
from app.revision_assets import compose_assets, prepare_assets
from app.standard_image_worker import process_standard_one
from test_creation_skills import workflow
from test_standard_images import standard, fake_executor
from test_image_revision_analysis import PLAN, revised, attach_materials


@pytest.mark.parametrize('mode', ['edit', 'composite'])
def test_selected_material_reaches_execution_and_retry_unchanged(workflow, monkeypatch, mode):
    client, store, _, directory, *_ = workflow
    source, target, _ = revised(workflow, enabled=True)
    _, mid = attach_materials(workflow, source['id'])
    plan = {**PLAN, 'image_mode': mode, 'selected_assets': [
        {'material_id': mid, 'usage': 'Use this actual modeling image for the roof structure.', 'box': [0, 0, .5, 1]}]}

    def chat(url, key, model, messages, tools=None, **kwargs):
        if not any(item['role'] == 'tool' for item in messages):
            return {'tool_calls': [{'id': 'asset', 'type': 'function', 'function': {
                'name': 'view_material', 'arguments': json.dumps({'material_id': mid})}}]}
        return {'content': json.dumps(plan)}

    monkeypatch.setattr('app.agent_runtime._chat', chat)
    monkeypatch.setattr('app.agent_runtime._vision', lambda *args, **kwargs: '已对照底图和建模原图。')
    calls = []

    def execute(folder, profile, key, prompt, reference):
        calls.append(reference)
        assert isinstance(reference, list) and len(reference) == 2
        assert reference[0] == artifact(directory, target['id'], 'reference.png').read_bytes()
        assert hashlib.sha256(reference[1]).hexdigest() == profile['revision_assets'][0]['sha256']
        assert profile['reference_manifest'][0]['role'] == 'edit_target'
        assert profile['reference_manifest'][1]['material_id'] == mid
        assert 'Actual image inputs' in prompt and 'Image 2:' in prompt
        raise GenerationError('temporary', diagnostic={'http_status': 500})

    def no_quota(*args):
        if mode == 'composite':
            pytest.fail('local composition must not reserve a paid image attempt')

    monkeypatch.setattr('app.standard_image_worker.reserve_attempt', no_quota)
    if mode == 'composite':
        monkeypatch.setattr('app.model_capabilities.save_evidence',
            lambda *args, **kwargs: pytest.fail('local composition cannot prove provider edit capability'))
    reviewer = lambda *args, **kwargs: {'status': 'uncertain', 'summary': '待审核', 'checks': []}
    assert process_standard_one(store, execute, reviewer=reviewer)
    value = client.get('/api/image-jobs/' + target['id']).json()
    assert value['execution_profile']['revision_assets'][0]['material_id'] == mid
    if mode == 'composite':
        assert value['status'] == 'succeeded', value['message']
        assert not calls
        assert value['execution_result']['method'] == 'local_composite'
        assert value['execution_result']['image_api_called'] is False
        assert artifact(directory, source['id'], 'result.png').is_file()
        return
    assert value['status'] == 'failed' and len(calls) == 3
    from uuid import uuid4
    response = client.post('/api/image-jobs/' + target['id'] + '/retry', files={'request_id': (None, str(uuid4()))})
    assert response.status_code == 202, response.text
    retried = response.json()
    assert artifact(directory, retried['id'], 'reference-2.png').read_bytes() == calls[0][1]
    assert artifact(directory, retried['id'], 'revision-assets.json').is_file()
    monkeypatch.setattr('app.agent_runtime._chat', lambda *args, **kwargs: pytest.fail('do not replan ready revision'))

    def succeed(folder, profile, key, prompt, reference):
        assert reference == calls[0]
        return fake_executor(folder, profile, key, prompt, reference)

    assert process_standard_one(store, succeed, reviewer=reviewer)
    assert client.get('/api/image-jobs/' + retried['id']).json()['status'] == 'succeeded'


def image_bytes(color, size):
    stream = io.BytesIO()
    Image.new('RGBA', size, color).save(stream, 'PNG')
    return stream.getvalue()


def test_composition_preserves_original_pixels_aspect_ratio_and_alpha(tmp_path):
    base = image_bytes('blue', (100, 100))
    asset = image_bytes('red', (20, 10))
    profile = {'revision_assets': [{'material_id': 'asset', 'box': [.2, .2, .6, .6],
        'sha256': hashlib.sha256(asset).hexdigest()}], 'reference_manifest': []}
    result = compose_assets(tmp_path, profile, 'Paste original.', [base, asset])
    assert result['placements'][0]['pixels'] == [20, 30, 40, 20]
    with Image.open(tmp_path / 'result.png') as out:
        assert out.size == (100, 100)
        assert out.getpixel((25, 35)) == (255, 0, 0, 255)
        assert out.getpixel((25, 25)) == (0, 0, 255, 255)
        assert out.getpixel((0, 0)) == (0, 0, 255, 255)
    with pytest.raises(GenerationError, match='未覆盖'):
        compose_assets(tmp_path, profile, 'Paste original.', [base, asset])
    (tmp_path / 'result.png').unlink()
    transparent = image_bytes((255, 0, 0, 0), (20, 10))
    profile['revision_assets'][0]['sha256'] = hashlib.sha256(transparent).hexdigest()
    compose_assets(tmp_path, profile, 'Paste original.', [base, transparent])
    with Image.open(tmp_path / 'result.png') as out:
        assert out.getpixel((25, 35)) == (0, 0, 255, 255)


@pytest.mark.parametrize('case', ['disabled', 'foreign', 'unviewed', 'pdf', 'box'])
def test_selection_rejects_unauthorized_or_unusable_assets(tmp_path, case):
    plan = RevisionPlan.model_validate({**PLAN, 'image_mode': 'composite', 'selected_assets': [
        {'material_id': 'asset', 'usage': 'paste', 'box': [0, 0, 1, 1] if case != 'box' else None}]})
    materials = [] if case == 'foreign' else [{'id': 'asset', 'media_type': 'application/pdf' if case == 'pdf' else 'image/png'}]
    reads = [] if case == 'unviewed' else [{'material_id': 'asset', 'method': 'image'}]
    with pytest.raises(GenerationError):
        prepare_assets(tmp_path, tmp_path, {'revision_context': {'read_uploaded_materials': case != 'disabled'}},
            plan, None, materials, reads, b'base')
    assert not list(tmp_path.glob('reference-*.png'))
