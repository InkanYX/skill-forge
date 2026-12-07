import copy
import json
import pytest
from fastapi import HTTPException
from uuid import uuid4

from sqlalchemy.orm import Session

from app.brief_planning import prepare_context, review_plan, require_priority_coverage
from app.creation_projects import process_creation_one
from app.database import CreationExecution, CreationProject, CreationDocument, ImageJob
from app.product_research import RankedSellingPoint, validate_ranked_points
from test_creation_projects import project_setup, edit, confirm
from test_product_planning import product, plan
from test_standard_images import standard


def point(identifier='benefit', **kwargs):
    return RankedSellingPoint(id=identifier, title=kwargs.pop('title', identifier), **kwargs).model_dump()


def test_user_confirmation_needs_no_material_and_does_not_invent_evidence():
    confirmed = point(priority='P1', user_confirmed=True)
    parsed = validate_ranked_points({'ranked_selling_points':[confirmed]}, [], '', None)
    assert parsed['ranked_selling_points'][0]['priority'] == 'P1'
    assert not confirmed['material_ids'] and not confirmed['product_evidence']
    model = copy.deepcopy(parsed)
    validate_ranked_points(model, [], '', None, auto_rank=True)
    assert model['ranked_selling_points'][0]['priority'] == 'VERIFY'
    assert not model['ranked_selling_points'][0]['user_confirmed']


def test_sync_latest_order_preserves_old_brief_materials_and_history(project_setup):
    client, _, engine, _, _ = project_setup
    source = product(project_setup)
    first = plan(client,source).json()
    first = edit(client,first,'brief',{'shots':[{'id':'main','name':'产品展示','content':'完整展示'}]})
    first = confirm(client,first,'brief')
    first = edit(client,first,'prompts',{'prompts':[{'shot_id':'main','prompt':'Whole product, no text.'}]})
    first = confirm(client,first,'prompts')
    old_brief = first['documents']['brief']
    old_analysis = first['documents']['analysis']['id']
    points = [point('second',priority='P2',user_confirmed=True),point('first',priority='P1',user_confirmed=True)]
    source = edit(client,source,'analysis',{'facts':'四根立柱','selling_points':'用户确认的卖点','ranked_selling_points':points})
    source = confirm(client,source,'analysis')
    root = '/api/creation-projects/'+first['id']
    response = client.post(root+'/stages/brief',json={'revision':first['revision'],'request_id':str(uuid4()),'brief_mode':'replan'})
    assert response.status_code == 409 and '同步最新卖点' in response.text
    response = client.post(root+'/sync-analysis',json={'revision':first['revision']})
    assert response.status_code == 200, response.text
    updated = response.json()
    assert not updated['source_updated']
    assert updated['documents']['analysis']['id'] != old_analysis
    assert updated['documents']['analysis']['content']['ranked_selling_points'] == source['documents']['analysis']['content']['ranked_selling_points']
    assert updated['documents']['analysis']['confirmed_at']
    assert updated['documents']['brief']['content'] == old_brief['content']
    assert not updated['documents']['brief']['confirmed_at'] and updated['documents']['prompts'] is None
    assert {m['id'] for m in updated['materials']} == {m['id'] for m in first['materials']}
    assert any(d['id']==old_brief['id'] and d['confirmed_at'] for d in updated['history'])
    repeated = client.post(root+'/sync-analysis',json={'revision':updated['revision']}).json()
    assert repeated['revision'] == updated['revision']
    request_id = str(uuid4())
    response = client.post(root+'/stages/brief',json={'revision':updated['revision'],'request_id':request_id,'brief_mode':'replan'})
    assert response.status_code == 202, response.text
    with Session(engine) as session:
        payload = json.loads(session.get(CreationExecution,request_id).input)
        assert [p['id'] for p in payload['content_planning']['selling_point_order']] == ['first','second']
        assert not list(session.query(ImageJob))


def test_priority_review_reports_missing_p1_and_unmapped_slots():
    context = {'mode':'replan','label':'重新策划','direction':'','history':[],
        'selling_point_order':[{'id':'core','title':'核心空间','priority':'P1'},{'id':'easy','title':'便捷搭建','priority':'P2'}]}
    payload = {'settings':{'goal':'商品套图'},'content_planning':context}
    report = review_plan(payload,{'shots':[{'id':'main','name':'主图'},{'id':'detail','name':'细节','selling_point':'[easy] 便捷搭建'},{'id':'other','name':'其他','selling_point':'未关联'}]})
    assert report['priority_coverage'][0]['covered'] is False
    assert report['priority_coverage'][1]['covered'] is True
    assert len(report['warnings']) == 2


def test_priority_context_preserves_manual_order_within_each_level(monkeypatch):
    monkeypatch.setattr('app.brief_planning.history_for',lambda *_:[])
    payload = {'current_draft':None,'previous':{'analysis':{'ranked_selling_points':[
        point('support',priority='P2'),point('core-b',priority='P1'),point('pending',priority='VERIFY'),point('core-a',priority='P1')]}}}
    context = prepare_context(None,None,payload,'replan','')
    assert [p['id'] for p in context['selling_point_order']] == ['core-b','core-a','support']


def test_manual_priority_save_overrides_legacy_pending_status_and_preserves_audit(project_setup):
    client, _, _, _, project = project_setup
    pending = point('fabric', priority='P1', expression_limits='补证前不得作为已确认优势，不使用100%防雨。')
    pending['title'] = '待核实：篷布防雨与UV性能'
    project = edit(client, project, 'analysis', {'facts':'车棚', 'selling_points':'旧结论：不可使用篷布卖点',
        'ranked_selling_points':[pending, point('wind', priority='VERIFY')]})
    content = project['documents']['analysis']['content']
    active, disabled = content['ranked_selling_points']
    assert active['user_confirmed'] and active['priority'] == 'P1'
    assert active['title'] == '篷布防雨与UV性能'
    assert active['confirmation_previous_title'] == pending['title']
    assert active['confirmation_previous_limits'] == pending['expression_limits']
    assert '不得编造' in active['expression_limits'] and '100%' in active['expression_limits']
    assert not active['material_ids'] and not active['product_evidence']
    assert disabled['priority'] == 'VERIFY' and not disabled['user_confirmed']
    assert '旧结论' not in content['selling_points'] and '待核实' not in content['selling_points']
    project = confirm(client, project, 'analysis')
    assert project['documents']['analysis']['content'] == content


def test_confirm_legacy_analysis_versions_normalization_instead_of_rewriting_history(project_setup):
    client, _, engine, _, project = project_setup
    project = edit(client, project, 'analysis', {'facts':'事实','selling_points':'卖点',
        'ranked_selling_points':[point('wind', priority='P1', user_confirmed=True)]})
    old_id = project['documents']['analysis']['id']
    with Session(engine) as session, session.begin():
        old = session.get(CreationDocument, old_id)
        legacy = json.loads(old.content)
        legacy['ranked_selling_points'][0].update(user_confirmed=False, title='待核实：抗风能力', expression_limits='补证前不采用。')
        old.content = json.dumps(legacy)
    project = confirm(client, project, 'analysis')
    assert project['documents']['analysis']['id'] != old_id
    assert project['documents']['analysis']['content']['ranked_selling_points'][0]['user_confirmed']
    with Session(engine) as session:
        old = session.get(CreationDocument, old_id)
        assert json.loads(old.content) == legacy and old.confirmed_at is None


def test_p1_coverage_requires_actual_slot_mapping_and_allows_combining_points():
    payload = {'content_planning':{'selling_point_order':[point('fabric', priority='P1'),point('wind', priority='P1')]}}
    with pytest.raises(HTTPException) as error:
        require_priority_coverage(payload, {'planning_summary':'fabric、wind 已提及', 'shots':[{'selling_point':'fabric'}]})
    assert 'wind' in error.value.detail
    require_priority_coverage(payload, {'shots':[{'selling_point':'[fabric] 篷布与 [wind] 抗风结构同图展示'}]})


def test_missing_p1_cannot_be_confirmed_or_saved_as_successful_model_plan(project_setup):
    client, store, engine, _, project = project_setup
    source = product(project_setup)
    source = edit(client, source, 'analysis', {'facts':'事实', 'selling_points':'核心卖点',
        'ranked_selling_points':[point('fabric', priority='P1')]})
    source = confirm(client, source, 'analysis')
    project = plan(client, source).json()
    project = edit(client, project, 'brief', {'shots':[{'id':'main','name':'主图','content':'产品'}]})
    old_id = project['documents']['brief']['id']
    response = client.post(f"/api/creation-projects/{project['id']}/documents/brief/confirm", json={'revision':project['revision']})
    assert response.status_code == 422 and 'fabric' in response.text
    identifier = str(uuid4())
    response = client.post(f"/api/creation-projects/{project['id']}/stages/brief", json={
        'revision':project['revision'], 'request_id':identifier, 'brief_mode':'replan'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store, lambda *_: ({'shots':[{'id':'main','name':'主图','content':'产品'}]}, {}))
    with Session(engine) as session:
        execution = session.get(CreationExecution, identifier)
        assert execution.status == 'failed' and 'fabric' in execution.error
        assert not list(session.query(ImageJob))
    current = client.get('/api/creation-projects/'+project['id']).json()
    assert current['documents']['brief']['id'] == old_id


def test_real_planner_repairs_omitted_p1_and_receives_coherent_confirmation(project_setup, monkeypatch):
    from test_brief_requirements import complete_brief
    client, store, engine, _, _ = project_setup
    source = product(project_setup)
    source = edit(client, source, 'analysis', {'facts':'事实', 'selling_points':'旧待验证结论',
        'ranked_selling_points':[point('fabric', title='待核实：篷布性能', priority='P1',
            expression_limits='补证前禁止采用，AUDIT-ONLY-SENTINEL')]})
    source = confirm(client, source, 'analysis')
    project = plan(client, source).json()
    checked = []
    def planner(_engine, _data, _dir, _snapshot, _instructions, brief, _chat, **kwargs):
        text = json.dumps(brief, ensure_ascii=False)
        assert 'AUDIT-ONLY-SENTINEL' not in text and '旧待验证结论' not in text
        assert brief['content_planning']['selling_point_order'][0]['user_confirmed']
        candidate = complete_brief({'planning_summary':'篷布性能作为核心主题', 'shots':[
            {'id':'main','name':'产品展示','content':'庭院场景','selling_point':'完整产品'}]})
        check = kwargs['response_check']
        feedback = check(json.dumps(candidate))
        assert 'fabric' in feedback and '核心卖点' in feedback
        candidate['shots'][0]['selling_point'] = '[fabric] 篷布性能展示'
        assert check(json.dumps(candidate)) is None
        checked.append(True)
        return json.dumps(candidate), {}
    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    identifier = str(uuid4())
    response = client.post(f"/api/creation-projects/{project['id']}/stages/brief", json={
        'revision':project['revision'], 'request_id':identifier, 'brief_mode':'replan'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        execution = session.get(CreationExecution, identifier)
        assert execution.status == 'succeeded', execution.error
        assert json.loads(execution.output)['trace']['brief_planning']['priority_coverage'][0]['covered']
    assert checked == [True]
