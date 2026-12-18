import hashlib
import io
import json
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy.orm import Session

from app.database import ImageJob, CreationProject, CreationMaterial, CreationDocument
from app.image_jobs import artifact
from app.image_provider import GenerationError
from app.standard_image_worker import process_standard_one
from test_creation_skills import workflow, submit
from test_standard_images import standard, fake_executor
from test_image_jobs import png


PLAN = {'status': 'ready', 'user_issue': '按要求拉高立柱并更换背景',
    'requested_changes': ['调整比例和背景'], 'preserve': ['无关内容'],
    'observed_issues': ['用户希望立柱更高'], 'correction_steps': ['调整立柱及连接、背景'],
    'uncertainties': ['不推断厘米数'],
    'prompt': 'Edit the upright to look taller and replace the background as requested. Adapt connections and shadows. Output: PNG.'}


def revised(workflow, enabled=False, use_skill=False):
    first, _ = submit(workflow, reference=png())
    assert process_standard_one(workflow[1], fake_executor)
    options = {} if use_skill is None else {'use_revision_skill': str(use_skill).lower()}
    images, values = submit(workflow, prompt='立柱拉高一些，换成庭院背景', source_job_id=first[0]['id'],
        read_uploaded_materials=str(enabled).lower(), **options)
    return first[0], images[0], values


def planners(monkeypatch, events, response=None, failure=False):
    def vision(url, key, model, image, question, **kwargs):
        events.append('inspect')
        if failure:
            from app.agent_runtime import AgentError
            raise AgentError('视觉接口返回403', diagnostic={'http_status': 403})
        assert image.startswith(b'\xff\xd8')
        if kwargs.get('reference') is not None:
            assert kwargs['reference'].startswith(b'\xff\xd8')
            assert '同时对照两张图片' in question
        with Image.open(io.BytesIO(image)) as preview:
            assert max(preview.size) <= 1600
        return '根据用户要求增加可见高度，不推断实际厘米数。'
    def chat(url, key, model, messages, tools=None, **kwargs):
        events.append('plan')
        payload = next(json.loads(item['content']) for item in messages if item['role'] == 'user' and item['content'].startswith('{'))
        assert payload['user_instruction'] == '立柱拉高一些，换成庭院背景'
        assert 'source_prompt' not in payload and 'confirmed_documents' not in payload
        return {'content': json.dumps(PLAN) if response is None else response}
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    monkeypatch.setattr('app.agent_runtime._vision', vision)


def test_disabled_skill_only_reads_card_and_current_artwork_then_edits(workflow, monkeypatch):
    client, store, engine, directory, *_ = workflow
    source, target, _ = revised(workflow)
    events = []; planners(monkeypatch, events)
    monkeypatch.setattr('app.revision_materials.revision_materials', lambda *args: pytest.fail('uploads disabled'))
    monkeypatch.setattr('app.skill_agent.plan_with_skills', lambda *args, **kwargs: pytest.fail('no skill reads'))
    def execute(folder, profile, key, prompt, reference):
        events.append('edit')
        assert reference == artifact(directory, source['id'], 'result.png').read_bytes()
        assert prompt == PLAN['prompt'] and profile['revision_prepared']
        return fake_executor(folder, profile, key, prompt, reference)
    assert process_standard_one(store, execute)
    value = client.get('/api/image-jobs/' + target['id']).json()
    assert value['status'] == 'succeeded', value['message']
    assert events[:3] == ['inspect', 'plan', 'edit']
    record = value['execution_result']['revision_analysis']
    assert record['use_revision_skill'] is False and not record['used_skills']
    assert record['read_uploaded_materials'] is False and not record['material_reads']
    assert artifact(directory, source['id'], 'result.png').is_file()
    assert artifact(directory, target['id'], 'prompt.txt').read_text(encoding='utf-8') == PLAN['prompt']


@pytest.mark.parametrize('failure', ['vision', 'needs_input', 'malformed', 'missing_vision'])
def test_analysis_failure_never_calls_image_model(workflow, monkeypatch, failure):
    client, store, engine, directory, *_ = workflow
    _, target, _ = revised(workflow)
    reply = json.dumps({'status': 'needs_input', 'explanation': '无法确定修改对象'}) if failure == 'needs_input' else 'invalid JSON'
    planners(monkeypatch, [], response=reply, failure=failure == 'vision')
    if failure == 'missing_vision':
        from fastapi import HTTPException
        def missing(*args, **kwargs): raise HTTPException(422, '请配置视觉模型')
        monkeypatch.setattr(store, 'resolve_vision', missing)
    assert process_standard_one(store, lambda *args: pytest.fail('must not spend on images'))
    value = client.get('/api/image-jobs/' + target['id']).json()
    assert value['status'] == 'failed'
    assert value['execution_result']['revision_analysis']['stage'] == 'failed'
    assert not artifact(directory, target['id'], 'result.png').exists()


def attach_materials(workflow, source_id):
    from app.creation_materials import material_path
    _, _, engine, directory, *_ = workflow
    pid, mid, docid = str(uuid4()), str(uuid4()), str(uuid4())
    content = png()
    path = material_path(directory, pid, mid); path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(content)
    with Session(engine) as session, session.begin():
        source = session.get(ImageJob, source_id)
        session.add(CreationProject(id=pid, title='产品资料', kind='plan', owner_id=source.owner_id,
            content='{}', created_at='now', updated_at='now'))
        session.add(CreationMaterial(id=mid, project_id=pid, name='photo.png', kind='产品实拍', media_type='image/png',
            digest=hashlib.sha256(content).hexdigest(), size=len(content), pages=1, created_at='now'))
        session.add(CreationDocument(id=docid, project_id=pid, stage='analysis', version=1,
            content=json.dumps({'facts': '四柱凉棚', 'selling_points': '高度可调', 'research': '不要传给改图'}),
            confirmed_at='now', created_at='now'))
        profile = json.loads(source.execution_profile)
        profile.update(creation_project_id=pid, source_documents={'analysis': docid})
        source.execution_profile = json.dumps(profile)
    return pid, mid


@pytest.mark.parametrize('method', ['read_material', 'view_material', None])
def test_opt_in_can_read_relevant_uploads_without_mandatory_coverage(workflow, monkeypatch, method):
    client, store, engine, directory, *_ = workflow
    source, queued, _ = revised(workflow, enabled=True)
    _, mid = attach_materials(workflow, source['id'])
    events = []; planners(monkeypatch, events)
    if method == 'read_material':
        # Exercise actual PDF text extraction in addition to the image tool adapter.
        import pypdfium2 as pdfium
        from app.creation_materials import material_path
        with pdfium.PdfDocument.new() as doc:
            doc.new_page(200, 100)
            stream = io.BytesIO(); doc.save(stream)
        raw = stream.getvalue()
        with Session(engine) as session, session.begin():
            row = session.get(CreationMaterial, mid)
            material_path(directory, row.project_id, mid).write_bytes(raw)
            row.name, row.media_type, row.digest, row.size = 'manual.pdf', 'application/pdf', hashlib.sha256(raw).hexdigest(), len(raw)
    def chat(url, key, model, messages, tools=None, **kwargs):
        assert {tool['function']['name'] for tool in tools} == {'read_material', 'view_material', 'view_edit_image'}
        assert json.loads(messages[1]['content'])['materials'][0]['id'] == mid
        if method and not any(item['role'] == 'tool' for item in messages):
            return {'tool_calls': [{'id': 'selected', 'type': 'function', 'function': {'name': method,
                'arguments': json.dumps({'material_id': mid, 'page': 1})}}]}
        return {'content': json.dumps(PLAN)}
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    assert process_standard_one(store, fake_executor)
    value = client.get('/api/image-jobs/' + queued['id']).json()
    assert value['status'] == 'succeeded', value['message']
    record = value['execution_result']['revision_analysis']
    assert record['read_uploaded_materials'] is True
    assert len(record['material_reads']) == (1 if method else 0)


@pytest.mark.parametrize('use_skill', [False, True])
def test_planner_can_reinspect_actual_edit_image_without_upload_permission(workflow, monkeypatch, use_skill):
    client, store, _, directory, *_ = workflow
    _, target, _ = revised(workflow, use_skill=use_skill)
    inspected = []
    artwork = artifact(directory, target['id'], 'reference.png').read_bytes()

    def vision(url, key, model, image, question, **kwargs):
        inspected.append(image)
        assert kwargs.get('reference') is None
        return '实际底图前排有四根立柱，需要删除多余立柱。'

    def chat(url, key, model, messages, tools=None, **kwargs):
        names = {item['function']['name'] for item in tools}
        assert 'view_edit_image' in names and 'view_material' not in names
        if not any(item['role'] == 'tool' for item in messages):
            return {'tool_calls': [{'id': 'base', 'type': 'function', 'function': {
                'name': 'view_edit_image', 'arguments': json.dumps({'question': '确认前排支柱位置'})}}]}
        evidence = json.loads(next(item['content'] for item in messages if item['role'] == 'tool'))
        assert evidence['edit_reference']['sha256'] == hashlib.sha256(artwork).hexdigest()
        assert evidence['edit_reference']['role'] == 'actual_edit_input'
        return {'content': json.dumps(PLAN)}

    monkeypatch.setattr('app.agent_runtime._vision', vision)
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    monkeypatch.setattr('app.revision_materials.revision_materials', lambda *args: pytest.fail('uploads disabled'))
    assert process_standard_one(store, fake_executor,
        reviewer=lambda *args, **kwargs: {'status': 'uncertain', 'summary': '待审核', 'checks': []})
    value = client.get('/api/image-jobs/' + target['id']).json()
    assert value['status'] == 'succeeded', value['message']
    record = value['execution_result']['revision_analysis']
    assert [r['method'] for r in record['edit_reference_reads']] == ['initial_vision', 'view_edit_image']
    assert len(inspected) == 2 and inspected[0] == inspected[1]
    assert not record['material_reads']


def test_material_inspection_compares_reference_against_actual_edit_canvas(workflow, monkeypatch):
    client, store, _, directory, *_ = workflow
    source, target, _ = revised(workflow, enabled=True)
    _, mid = attach_materials(workflow, source['id'])
    comparisons = []

    def vision(url, key, model, image, question, **kwargs):
        if kwargs.get('reference') is not None:
            comparisons.append((image, kwargs['reference']))
            assert '待分析图片是本轮实际编辑底图' in question
        return '已查看实际底图，并对照结构参考；修正顶部梁网。'

    def chat(url, key, model, messages, tools=None, **kwargs):
        payload = json.loads(messages[1]['content'])
        assert payload['edit_reference']['source_job_id'] == source['id']
        assert payload['edit_reference']['available'] is True
        if not any(item['role'] == 'tool' for item in messages):
            return {'tool_calls': [{'id': 'structure', 'type': 'function', 'function': {
                'name': 'view_material', 'arguments': json.dumps({'material_id': mid, 'page': 1})}}]}
        return {'content': json.dumps(PLAN)}

    monkeypatch.setattr('app.agent_runtime._vision', vision)
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    assert process_standard_one(store, fake_executor,
        reviewer=lambda *args, **kwargs: {'status': 'uncertain', 'summary': '待审核', 'checks': []})
    value = client.get('/api/image-jobs/' + target['id']).json()
    assert value['status'] == 'succeeded', value['message']
    assert len(comparisons) == 1
    from app.creation_materials import preview_bytes
    expected = preview_bytes(io.BytesIO(artifact(directory, target['id'], 'reference.png').read_bytes()), False)
    assert comparisons[0][0] == expected
    assert value['execution_result']['revision_analysis']['material_reads'][0]['material_id'] == mid


def test_opt_in_is_not_inherited_and_fingerprint_captures_choice(workflow):
    client, store, engine, directory, *_ = workflow
    source, target, values = revised(workflow, enabled=True)
    changed = {**values, 'read_uploaded_materials': 'false'}
    response = client.post('/api/image-jobs/batch', files={key: (None, str(value)) for key, value in changed.items()})
    assert response.status_code == 409
    assert process_standard_one(store, fake_executor)
    newer, _ = submit(workflow, source_job_id=target['id'])
    assert newer[0]['execution_profile']['revision_context']['read_uploaded_materials'] is False
    assert newer[0]['execution_profile']['revision_context']['use_revision_skill'] is True


def test_card_uses_confirmed_facts_without_research_or_brief(workflow):
    client, store, engine, directory, *_ = workflow
    source, queued, _ = revised(workflow)
    attach_materials(workflow, source['id'])
    from app.revision_materials import revision_product_card
    with Session(engine) as session:
        card = revision_product_card(session, session.get(ImageJob, source['id']))
    assert card == {'facts': '四柱凉棚', 'selling_points': '高度可调'}


def test_optional_materials_reject_other_owner(workflow):
    from app.revision_materials import revision_materials
    _, _, engine, _, *_ = workflow
    source, _, _ = revised(workflow)
    pid, _ = attach_materials(workflow, source['id'])
    with Session(engine) as session, session.begin():
        session.get(CreationProject, pid).owner_id = 'another-account'
    with pytest.raises(GenerationError, match='归属'):
        revision_materials(engine, source['id'])


def test_failed_image_retry_reuses_finished_analysis_and_exact_prompt(workflow, monkeypatch):
    client, store, engine, directory, *_ = workflow
    _, target, _ = revised(workflow)
    events = []; planners(monkeypatch, events)
    def fail(*args): raise GenerationError('temporary failure', diagnostic={'http_status': 500})
    assert process_standard_one(store, fail)
    original = client.get('/api/image-jobs/' + target['id']).json()
    response = client.post('/api/image-jobs/' + target['id'] + '/retry', files={'request_id': (None, str(uuid4()))})
    assert response.status_code == 202, response.text
    assert events == ['inspect', 'plan']
    assert process_standard_one(store, fake_executor, reviewer=lambda *args, **kwargs: {'status': 'uncertain', 'summary': '待审核', 'checks': []})
    current = client.get('/api/image-jobs/' + response.json()['id']).json()
    assert current['status'] == 'succeeded' and current['prompt'] == original['prompt']
    assert events == ['inspect', 'plan']


def test_prepared_flag_cannot_bypass_new_revision_analysis(workflow, monkeypatch):
    client, store, engine, directory, *_ = workflow
    _, target, _ = revised(workflow)
    with Session(engine) as session, session.begin():
        row = session.get(ImageJob, target['id']); profile = json.loads(row.execution_profile)
        profile['prepared_by_agent'] = True; row.execution_profile = json.dumps(profile)
    events = []; planners(monkeypatch, events)
    assert process_standard_one(store, fake_executor, reviewer=lambda *args, **kwargs: {'status': 'uncertain', 'summary': '待审核', 'checks': []})
    assert events == ['inspect', 'plan']


def test_default_loads_real_skill_and_required_style_without_uploads(workflow, monkeypatch):
    client, store, engine, directory, *_ = workflow
    source, target, values = revised(workflow, use_skill=None)
    assert 'use_revision_skill' not in values
    assert target['execution_profile']['revision_context']['use_revision_skill'] is True
    events = []; planners(monkeypatch, events)
    monkeypatch.setattr('app.revision_materials.revision_materials', lambda *args: pytest.fail('uploads disabled'))
    assert process_standard_one(store, fake_executor)
    value = client.get('/api/image-jobs/' + target['id']).json()
    assert value['status'] == 'succeeded', value['message']
    record = value['execution_result']['revision_analysis']
    assert record['use_revision_skill'] and record['used_skills'][0]['name'] == 'premium-product-image-workflow'
    assert not record['material_reads']
    assert any(row['method'] == 'pinned' for row in record['skill_reads'])
    assert any(row['path'].endswith('campaign-style.md') for row in record['skill_reads'])
    assert artifact(directory, target['id'], 'skill-context.md').is_file()


def test_skill_setting_participates_in_idempotency(workflow):
    client, store, engine, directory, *_ = workflow
    _, target, values = revised(workflow, use_skill=None)
    replay = client.post('/api/image-jobs/batch', files={key: (None, str(value)) for key, value in values.items()})
    assert replay.status_code == 202 and replay.json()[0]['id'] == target['id']
    changed = {**values, 'use_revision_skill': 'false'}
    response = client.post('/api/image-jobs/batch', files={key: (None, str(value)) for key, value in changed.items()})
    assert response.status_code == 409


def test_custom_skill_replaces_source_scope_and_pins_actual_version(workflow, monkeypatch):
    from app.database import SkillPackage
    client, store, engine, directory, *_ = workflow
    first, _ = submit(workflow, reference=png())
    assert process_standard_one(store, fake_executor)
    with Session(engine) as session:
        package = session.query(SkillPackage).filter_by(name='amazon-a-plus', source='builtin').one()
        selection = {'mode': 'manual', 'skills': [{'skill_id': package.id, 'version_id': package.current_version_id}], 'allow_auto': False}
    images, _ = submit(workflow, prompt='立柱拉高一些，换成庭院背景', source_job_id=first[0]['id'], skill=json.dumps(selection))
    events = []; planners(monkeypatch, events)
    assert process_standard_one(store, fake_executor)
    value = client.get('/api/image-jobs/' + images[0]['id']).json()
    assert value['status'] == 'succeeded', value['message']
    record = value['execution_result']['revision_analysis']
    assert record['skill_mode'] == 'manual'
    assert [skill['name'] for skill in record['used_skills']] == ['amazon-a-plus']
    assert not record['material_reads']


def test_disabled_skill_cannot_be_combined_with_custom_selection(workflow):
    client, store, engine, directory, *_ = workflow
    _, _, values = revised(workflow)
    values.update(request_id=str(uuid4()), skill=json.dumps({'mode': 'auto', 'skills': [], 'allow_auto': True}))
    response = client.post('/api/image-jobs/batch', files={key: (None, str(value)) for key, value in values.items()})
    assert response.status_code == 422


def test_skill_and_uploaded_materials_can_be_enabled_independently_together(workflow, monkeypatch):
    client, store, engine, directory, *_ = workflow
    source, target, _ = revised(workflow, enabled=True, use_skill=None)
    _, mid = attach_materials(workflow, source['id'])
    planners(monkeypatch, [])
    def chat(url, key, model, messages, tools=None, **kwargs):
        if not any(item['role'] == 'tool' for item in messages):
            assert 'view_material' in {item['function']['name'] for item in tools}
            return {'tool_calls': [{'id': 'photo', 'type': 'function', 'function': {'name': 'view_material',
                'arguments': json.dumps({'material_id': mid, 'page': 1})}}]}
        return {'content': json.dumps(PLAN)}
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    assert process_standard_one(store, fake_executor)
    value = client.get('/api/image-jobs/' + target['id']).json()
    assert value['status'] == 'succeeded', value['message']
    record = value['execution_result']['revision_analysis']
    assert record['use_revision_skill'] and record['read_uploaded_materials']
    assert record['used_skills'] and len(record['material_reads']) == 1


def test_retry_after_prepared_but_before_image_call_does_not_reload_disabled_skill(workflow, monkeypatch):
    from app.admin_policy import QuotaExceeded
    client, store, engine, directory, *_ = workflow
    _, target, _ = revised(workflow, use_skill=False)
    events = []; planners(monkeypatch, events)
    def exhausted(*args): raise QuotaExceeded('额度不足')
    monkeypatch.setattr('app.standard_image_worker.reserve_attempt', exhausted)
    assert process_standard_one(store, lambda *args: pytest.fail('quota must prevent image call'))
    original = client.get('/api/image-jobs/' + target['id']).json()
    assert original['status'] == 'failed' and original['execution_profile']['revision_prepared']
    response = client.post('/api/image-jobs/' + target['id'] + '/retry', files={'request_id': (None, str(uuid4()))})
    assert response.status_code == 202, response.text
    monkeypatch.setattr('app.standard_image_worker.reserve_attempt', lambda *args: None)
    monkeypatch.setattr('app.standard_image_worker.prepare', lambda *args: pytest.fail('do not re-enter initial generation skill workflow'))
    assert process_standard_one(store, fake_executor, reviewer=lambda *args, **kwargs: {'status': 'uncertain', 'summary': '待审核', 'checks': []})
    current = client.get('/api/image-jobs/' + response.json()['id']).json()
    assert current['status'] == 'succeeded' and current['prompt'] == original['prompt']
    assert events == ['inspect', 'plan']
