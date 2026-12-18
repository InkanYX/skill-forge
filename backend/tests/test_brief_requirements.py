import copy
import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.brief_requirements import validate_cards
from app.creation_projects import process_creation_one
from app.creation_skills import planning_snapshot, snapshot_for
from app.database import CreationExecution
from app.skill_agent import plan_with_skills
from test_creation_projects import project_setup, confirmed_project, edit, confirm
from test_standard_images import standard


def complete_brief(content):
    value=copy.deepcopy(content)
    value.update(production_version=1,art_direction='自然庭院光线、品牌绿与白色字体，构图随购买问题变化。')
    value['planning_summary']=value.get('planning_summary') or '从完整商品认知到结构证据组织阅读顺序，不对照其他图需。'
    for shot in value['shots']:
        shot['visual_concept']={'buyer_feeling':'买家感受自然庭院中清楚可用的遮蔽空间。',
            'focal_point':'先看产品入口，再顺着地面线条进入内部空间。',
            'environment':'采用浅灰石材庭院与低矮绿植，陈设不遮挡立柱。',
            'reference_policy':'产品原件锁定结构，不继承摄影棚和实拍机位。',
            'avoid':'避免顶面占满画面，选择能看清活动空间的机位。'}
        shot['design']={'style':'immersive','composition':'主体偏右，占画幅约六成，左侧自然留白。',
            'camera':'胸口高度侧前广景，保持产品真实比例。','depth':'前景花叶、中景产品、远景树篱三层空间。',
            'lighting':'左前方自然柔光，保留真实材质颜色。','typography':'商品主图无新增文案图形，其他图使用左侧文字区。',
            'rationale':'本张以完整产品展示为主，后续切换结构证据视图。'}
        shot['production']={
            'product_identity':'保持已确认四根立柱与顶棚连接关系，不增减结构。',
            'evidence':'依据已确认产品分析及本方案原始资料，不使用未知尺寸。',
            'visual_proof':'完整产品作为主证据，不需要额外细节窗以免分散识别。',
            'scene_and_props':'自然庭院下午环境，人物和家具仅为布景不暗示包含。',
            'layout_and_mobile':'左右保留安全边距，手机独立改为上下排版而非裁切横图。',
            'acceptance':'P0检查立柱数量与真实颜色；P1检查文案可读，优先修复结构漂移。',
            'reference_roles':[{'material_id':item,'role':'product','usage':'仅用于核对本图产品真实身份与结构。'} for item in shot.get('reference_ids',[])],
            'reference_coverage':[{'feature':'完整产品轮廓与实际结构','kind':'identity','handling':'depict','sources':[{'material_id':ref} for ref in shot.get('reference_ids',[])],
                                   'note':'依据产品原件核对完整轮廓与部件位置。'}] if shot.get('reference_ids') else []}
    return value


def test_required_cards_reject_missing_fields_and_wrong_reference_roles():
    brief=complete_brief({'shots':[{'id':'s','name':'产品展示','reference_ids':['photo']}]})
    validate_cards(brief)
    missing=copy.deepcopy(brief);del missing['shots'][0]['production']['evidence']
    with pytest.raises(ValueError):validate_cards(missing)
    wrong=copy.deepcopy(brief);wrong['shots'][0]['production']['reference_roles'][0]['material_id']='other'
    with pytest.raises(ValueError,match='逐一对应'):validate_cards(wrong)


@pytest.mark.parametrize('image_type',['listing','a_plus'])
def test_required_skills_and_documents_are_actually_in_context(project_setup,tmp_path,image_type):
    _,store,engine,storage,_=project_setup
    original=snapshot_for(engine,storage,None,'产品图片')
    snap=planning_snapshot(engine,storage,None,original,image_type)
    assert snap['primary']['name']=='premium-product-image-workflow'
    wanted=['premium-product-image-workflow']+(['amazon-a-plus'] if image_type=='a_plus' else [])
    captured=[]
    def provider(messages,tools):
        captured.append(json.dumps(messages,ensure_ascii=False))
        return {'content':'{"status":"ok"}'}
    _,trace=plan_with_skills(engine,storage,tmp_path/'skills',snap,'按已加载规范工作。',{},provider)
    assert set(wanted)<={item['name'] for item in trace['used_skills']}
    assert all(name in captured[0] for name in wanted)
    paths=[item['path'] for item in trace['files']]
    assert any(path.endswith('campaign-style.md') for path in paths)
    assert any(path.endswith('layout-design.md') for path in paths)
    assert any(path.endswith('aplus-scene-editorial.md' if image_type=='a_plus' else 'listing-image-requirements.md') for path in paths)
    assert planning_snapshot(engine,storage,None,snap,image_type)['primary']['version_id']==snap['primary']['version_id']


def test_new_brief_round_trip_and_card_cannot_be_removed_on_save(project_setup,monkeypatch):
    client,store,engine,_,_=project_setup
    project=confirmed_project(project_setup)
    body=complete_brief(project['documents']['brief']['content'])
    calls=[]
    def planner(_engine,_storage,_directory,snapshot,instructions,brief,provider,**options):
        assert snapshot['primary']['skill_id'] in snapshot['pinned']
        assert [item['document_id'] for item in brief['content_planning']['history']] == [project['documents']['brief']['id']]
        assert options['response_check'](json.dumps({'shots':body['shots']}))
        assert options['response_check'](json.dumps(body)) is None
        calls.append(brief)
        return json.dumps(body),{}
    monkeypatch.setattr('app.skill_agent.plan_with_skills',planner)
    execution=str(uuid4())
    response=client.post('/api/creation-projects/'+project['id']+'/stages/brief',json={'revision':project['revision'],'request_id':execution,'brief_mode':'replan'})
    assert response.status_code==202,response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        row=session.get(CreationExecution,execution)
        assert row.status=='succeeded',row.error
    saved=client.get('/api/creation-projects/'+project['id']).json()
    assert saved['documents']['brief']['content']['production_version']==1
    saved=confirm(client,saved,'brief')
    downgraded=copy.deepcopy(saved['documents']['brief']['content'])
    downgraded.pop('production_version');downgraded['shots'][0].pop('production')
    response=client.put('/api/creation-projects/'+saved['id']+'/documents/brief',json={'revision':saved['revision'],'content':downgraded})
    assert response.status_code==422
    assert len(calls)==1
