import io
import json
import pytest
from uuid import uuid4
from zipfile import ZipFile

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.creation_projects import process_creation_one
from app.database import ImageJob, CreationExecution, CreationProject, CreationDocument, WorkflowCase
from app.image_jobs import artifact
from app.image_provider import GenerationError
from app.standard_image_worker import process_standard_one
from test_creation_projects import project_setup, confirmed_project, edit, confirm
from test_standard_images import standard, KEY
from test_image_jobs import png
from test_product_planning import product
from test_image_final_versions import revision


def executor(directory,profile,key,prompt,reference):
    directory.mkdir(parents=True,exist_ok=True)
    (directory/'result.png').write_bytes(png())
    (directory/'preview.jpg').write_bytes(png())
    return {'native_pixels':[12,8],'review':{'status':'pending'}}


def submitted(setup, size='1464x600'):
    client,store,engine,directory,_=setup
    project=confirmed_project(setup)
    shots=project['documents']['brief']['content']['shots']
    for shot in shots:
        shot['size']=size
        shot['copy']='Headline: Backyard living\nNote: Furniture not included.'
    prompts=project['documents']['prompts']['content']
    # These are A+ desktop modules, not the first product-only Listing image.
    updated=client.put('/api/creation-projects/'+project['id'],json={
        **project['settings'],'title':project['title'],'revision':project['revision'],
        'learning':{**project['settings']['learning'],'image_type':'a_plus',
            'device':'desktop' if size=='1464x600' else 'mobile'},'skill':project['skill']})
    assert updated.status_code==200,updated.text
    project=updated.json()
    project=confirm(client,edit(client,project,'brief',{'shots':shots}),'brief')
    project=confirm(client,edit(client,project,'prompts',prompts),'prompts')
    result=client.post('/api/creation-projects/'+project['id']+'/generate',json={
        'revision':project['revision'],'request_id':str(uuid4()),'shot_ids':['scene','detail'],'image_model':'image-editor'})
    assert result.status_code==202,result.text
    assert process_creation_one(store)
    return client.get('/api/creation-projects/'+project['id']).json()


def finished(setup, size='1464x600'):
    project=submitted(setup, size)
    client,store,*_=setup
    for _ in range(2): assert process_standard_one(store,executor)
    return client.get('/api/creation-projects/'+project['id']).json()


@pytest.mark.parametrize('size,direction', [('1464x600','mobile'),('1200x900','desktop')])
def test_adaptation_uses_latest_successful_edit_bytes_and_keeps_original_documents(project_setup,size,direction):
    client,store,engine,directory,_=project_setup
    source=finished(project_setup,size)
    batch=source['batches'][-1]
    with Session(engine) as session, session.begin():
        root=session.get(ImageJob,batch['job_ids'][0])
        first=revision(session,root,10)
        final=revision(session,first,11)
        revision(session,final,12,status='failed')
        final_id=final.id
        # A historical edit can lack the frozen planning profile. Use the batch's docs.
        final.execution_profile=json.dumps({'base_url':json.loads(root.execution_profile)['base_url']})
        raw=png()+b'final-edited-artwork'
        artifact(directory,final.id,'result.png').parent.mkdir(parents=True,exist_ok=True)
        artifact(directory,final.id,'result.png').write_bytes(raw)
    response=client.post('/api/creation-projects/'+source['id']+'/'+direction,json={
        'revision':source['revision'],'request_id':str(uuid4()),'batch_id':batch['execution_id'],'image_model':'image-editor'})
    assert response.status_code==202,response.text
    target=response.json()
    assert target[direction+'_source']['job_ids']==[final_id,batch['job_ids'][1]]
    from app.creation_materials import material_path
    ref=target['documents']['brief']['content']['shots'][0]['reference_ids'][0]
    assert material_path(directory,target['id'],ref).read_bytes()==raw
    original=client.get('/api/creation-projects/'+source['id']).json()
    assert original['batches']==source['batches']


@pytest.mark.parametrize('size,direction', [('1464x600','mobile'),('1200x900','desktop')])
def test_selected_adaptation_preserves_shot_mapping_and_only_queues_chosen_image(project_setup,size,direction):
    client,store,engine,directory,_=project_setup
    source=finished(project_setup,size)
    batch=source['batches'][-1]
    selected=batch['job_ids'][1]
    path='/api/creation-projects/'+source['id']+'/'+direction
    body={'revision':source['revision'],'request_id':str(uuid4()),'batch_id':batch['execution_id'],
          'image_model':'image-editor','job_ids':[selected]}
    response=client.post(path,json=body)
    assert response.status_code==202,response.text
    target=response.json()
    assert target[direction+'_source']['job_ids']==[selected]
    assert [s['id'] for s in target['documents']['brief']['content']['shots']]==['detail']
    assert [p['shot_id'] for p in target['documents']['prompts']['content']['prompts']]==['detail']
    assert client.post(path,json=body).json()['id']==target['id']
    assert client.post(path,json={**body,'job_ids':[batch['job_ids'][0]]}).status_code==409
    assert process_creation_one(store)
    target=client.get('/api/creation-projects/'+target['id']).json()
    assert len(target['images'])==1
    assert target['images'][0]['mode']=='edit'


@pytest.mark.parametrize('selection', ['empty','duplicate','foreign'])
def test_adaptation_rejects_invalid_selection_without_queueing(project_setup,selection):
    client,store,engine,directory,_=project_setup
    source=finished(project_setup)
    batch=source['batches'][-1]
    ids=[] if selection=='empty' else [str(uuid4())] if selection=='foreign' else [batch['job_ids'][0]]*2
    response=client.post('/api/creation-projects/'+source['id']+'/mobile',json={
        'revision':source['revision'],'request_id':str(uuid4()),'batch_id':batch['execution_id'],'job_ids':ids})
    assert response.status_code==422,response.text
    with Session(engine) as session:
        assert len(list(session.scalars(select(CreationExecution))))==1


def test_mobile_is_idempotent_edit_batch_with_real_references_and_separate_history(project_setup):
    client,store,engine,directory,_=project_setup
    source=finished(project_setup)
    batch=source['batches'][-1]
    body={'revision':source['revision'],'request_id':str(uuid4()),'batch_id':batch['execution_id'],'image_model':'image-editor'}
    path='/api/creation-projects/'+source['id']+'/mobile'
    response=client.post(path,json=body)
    assert response.status_code==202,response.text
    target=response.json()
    assert target['id']!=source['id'] and target['mobile_source']['job_ids']==batch['job_ids']
    assert client.post(path,json=body).json()['id']==target['id']
    assert len(target['materials'])==len(source['materials'])+2
    assert {s['size'] for s in target['documents']['brief']['content']['shots']}=={'1200x900'}
    assert 'Furniture not included' in target['documents']['prompts']['content']['prompts'][0]['prompt']
    assert 'CONFIRMED SCENE EXACT PROMPT' not in target['documents']['prompts']['content']['prompts'][0]['prompt']
    assert process_creation_one(store)
    target=client.get('/api/creation-projects/'+target['id']).json()
    assert len(target['images'])==2
    assert {i['mode'] for i in target['images']}=={'edit'}
    for image in target['images']:
        refs=image['execution_profile']['reference_manifest']
        assert len(refs)==3 and refs[0]['role']=='排版参考'
        assert (artifact(directory,image['id'],'reference-2.png')).is_file()
    original=client.get('/api/creation-projects/'+source['id']).json()
    assert original['batches']==source['batches'] and len(original['images'])==2
    assert not any(i['size']=='1200x900' for i in original['images'])
    for _ in range(2): assert process_standard_one(store,executor)
    archived=client.post('/api/creation-projects/'+source['id']+'/cases',json={
        'revision':original['revision'],'request_id':str(uuid4()),'title':'桌面与手机版完整案例'})
    assert archived.status_code==201,archived.text
    assert archived.json()['image_count']==4
    detail=client.get('/api/workflow-cases/'+archived.json()['id']).json()['snapshot']
    assert len(detail['related_projects'])==1
    assert {i['size'] for i in detail['images']}=={'1464x600','1200x900'}


def test_mobile_rejects_incomplete_batch_without_placing_orders(project_setup):
    client,store,engine,directory,_=project_setup
    source=submitted(project_setup)
    result=client.post('/api/creation-projects/'+source['id']+'/mobile',json={
        'revision':source['revision'],'request_id':str(uuid4()),'batch_id':source['batches'][0]['execution_id']})
    assert result.status_code==409
    with Session(engine) as s:
        assert len(list(s.scalars(select(CreationExecution))))==1


@pytest.mark.parametrize('size', ['600x450','900x675','1200x900'])
def test_native_mobile_to_desktop_uses_actual_artwork_and_preserves_source(project_setup, size):
    client, store, engine, directory, _ = project_setup
    source = finished(project_setup, size)
    batch = source['batches'][-1]
    path = '/api/creation-projects/'+source['id']+'/desktop'
    body = {'revision':source['revision'],'request_id':str(uuid4()),'batch_id':batch['execution_id'],'image_model':'image-editor'}
    response = client.post(path,json=body)
    assert response.status_code == 202, response.text
    target = response.json()
    assert target['desktop_source'] == {'project_id':source['id'],'batch_id':batch['execution_id'],'job_ids':batch['job_ids']}
    assert target['mobile_source'] is None
    assert target['settings']['learning']['device'] == 'desktop'
    assert target['settings']['learning']['image_type'] == 'a_plus'
    assert {shot['size'] for shot in target['documents']['brief']['content']['shots']} == {'1464x600'}
    assert client.post(path,json=body).json()['id'] == target['id']
    collision = client.post('/api/creation-projects/'+source['id']+'/mobile',json=body)
    assert collision.status_code == 409
    for item in target['documents']['prompts']['content']['prompts']:
        assert '1464x600' in item['prompt'] and 'Furniture not included' in item['prompt']
        assert 'newly composed Premium A+ desktop' in item['prompt']
        assert 'CONFIRMED SCENE EXACT PROMPT' not in item['prompt']
        assert 'Target layout 4:3' not in item['prompt']
    assert process_creation_one(store)
    target = client.get('/api/creation-projects/'+target['id']).json()
    assert len(target['images']) == 2
    for image in target['images']:
        assert image['mode'] == 'edit' and image['size'] == '1464x600'
        assert (artifact(directory,image['id'],'reference-2.png')).is_file()
        assert image['execution_profile']['reference_manifest'][0]['name'].endswith('手机原图')
    original = client.get('/api/creation-projects/'+source['id']).json()
    assert original['batches'] == source['batches'] and original['documents'] == source['documents']
    with Session(engine) as session:
        assert len(list(session.scalars(select(CreationExecution).where(CreationExecution.project_id==target['id'])))) == 1


def test_mobile_desktop_roundtrip_is_separate_and_archive_includes_whole_family(project_setup):
    client, store, _, _, _ = project_setup
    source = finished(project_setup)
    mobile = client.post('/api/creation-projects/'+source['id']+'/mobile',json={
        'revision':source['revision'],'request_id':str(uuid4()),'batch_id':source['batches'][-1]['execution_id']}).json()
    assert process_creation_one(store)
    for _ in range(2): assert process_standard_one(store,executor)
    mobile = client.get('/api/creation-projects/'+mobile['id']).json()
    response = client.post('/api/creation-projects/'+mobile['id']+'/desktop',json={
        'revision':mobile['revision'],'request_id':str(uuid4()),'batch_id':mobile['batches'][-1]['execution_id']})
    assert response.status_code == 202, response.text
    desktop = response.json()
    assert desktop['desktop_source']['project_id'] == mobile['id'] and not desktop['mobile_source']
    assert process_creation_one(store)
    for _ in range(2): assert process_standard_one(store,executor)
    desktop = client.get('/api/creation-projects/'+desktop['id']).json()
    archived = client.post('/api/creation-projects/'+desktop['id']+'/cases',json={
        'revision':desktop['revision'],'request_id':str(uuid4()),'title':'双向适配完整案例'})
    assert archived.status_code == 201, archived.text
    assert archived.json()['image_count'] == 6
    snapshot = client.get('/api/workflow-cases/'+archived.json()['id']).json()['snapshot']
    assert {item['id'] for item in snapshot['related_projects']} == {source['id'],mobile['id']}


@pytest.mark.parametrize('issue', ['incomplete','deleted','listing','desktop','provider','capability','missing-file'])
def test_desktop_guard_rejects_invalid_sources_without_queueing_orders(project_setup, issue):
    client, store, engine, directory, _ = project_setup
    source = submitted(project_setup, '1200x900') if issue=='incomplete' else finished(project_setup, '1200x900')
    with Session(engine) as session, session.begin():
        row = session.get(CreationProject,source['id'])
        data = json.loads(row.content)
        jobs = [session.get(ImageJob,i) for i in source['batches'][-1]['job_ids']]
        if issue=='deleted': jobs[0].deleted_at = '2026-12-07T00:00:00Z'
        if issue=='listing':
            data['learning']['image_type']='listing'
            data['goal']='商品套图'
            row.content=json.dumps(data)
        if issue=='desktop': jobs[0].size='1464x600'
        if issue=='provider':
            profile=json.loads(jobs[0].execution_profile)
            profile['base_url']='https://different.example/v1'
            jobs[0].execution_profile=json.dumps(profile)
        if issue=='capability':
            from app.database import ImageConfiguration
            config=session.scalar(select(ImageConfiguration))
            saved=json.loads(config.model_settings)
            saved['image-editor']['capabilities']={'edit':{'state':'unsupported'}}
            config.model_settings=json.dumps(saved)
    if issue=='missing-file': artifact(directory,source['images'][0]['id'],'result.png').unlink()
    response=client.post('/api/creation-projects/'+source['id']+'/desktop',json={
        'revision':source['revision'],'request_id':str(uuid4()),'batch_id':source['batches'][-1]['execution_id']})
    assert response.status_code in (409,422), response.text
    with Session(engine) as session:
        assert len(list(session.scalars(select(CreationExecution)))) == 1
        assert len(list(session.scalars(select(ImageJob)))) == 2


def test_archive_freezes_full_workflow_and_reuse_reads_target_product_facts(project_setup):
    client,store,engine,directory,_=project_setup
    source=finished(project_setup)
    body={'revision':source['revision'],'request_id':str(uuid4()),'title':'场景图案例','summary':'适用于庭院类：使用有景深的场景，固定四根立柱。'}
    path='/api/creation-projects/'+source['id']+'/cases'
    response=client.post(path,json=body)
    assert response.status_code==201,response.text
    case=response.json()
    assert client.post(path,json=body).json()['id']==case['id']
    detail=client.get('/api/workflow-cases/'+case['id']).json()
    assert detail['snapshot']['history'] and len(detail['snapshot']['materials'])==2
    assert KEY not in json.dumps(detail)
    bundle=client.get('/api/workflow-cases/'+case['id']+'/download')
    assert bundle.status_code==200,bundle.text[:100] if bundle.status_code!=200 else ''
    with ZipFile(io.BytesIO(bundle.content)) as archive:
        assert archive.testzip() is None
        names=archive.namelist()
        assert 'snapshot.json' in names and any(n.startswith('materials/') for n in names)
        assert any(n.startswith('skills/') for n in names)
        assert any(n.endswith('original.png') for n in names)
        assert KEY.encode() not in archive.read('snapshot.json')
    image=source['images'][0]
    assert client.delete('/api/image-jobs/'+image['id']).status_code==200
    assert client.get('/api/workflow-cases/'+case['id']+'/images/'+image['id']).status_code==200
    assert len(client.get('/api/workflow-cases/'+case['id']).json()['snapshot']['images'])==2
    target_product=product(project_setup)
    reuse={'request_id':str(uuid4()),'title':'案例参考新方案','product_id':target_product['id']}
    response=client.post('/api/workflow-cases/'+case['id']+'/reuse',json=reuse)
    assert response.status_code==201,response.text
    target=response.json()
    assert target['case_reference']['id']==case['id']
    assert target['documents']['analysis']['content']==target_product['documents']['analysis']['content']
    assert not target['images'] and not target['documents']['prompts']
    assert len([m for m in target['materials'] if m['kind']=='风格参考'])==2
    assert client.post('/api/workflow-cases/'+case['id']+'/reuse',json=reuse).json()['id']==target['id']
    queued=client.post('/api/creation-projects/'+target['id']+'/stages/brief',json={
        'revision':target['revision'],'request_id':str(uuid4())})
    assert queued.status_code==202,queued.text
    with Session(engine) as s:
        run=s.scalar(select(CreationExecution).where(CreationExecution.project_id==target['id']))
        assert json.loads(run.input)['template']['case_reference']['guidance']==body['summary']


def test_ordinary_failure_retries_once_and_records_both_attempts(project_setup):
    client,store,*_=project_setup
    source=submitted(project_setup)
    calls=[]
    def flaky(*args):
        calls.append(1)
        if len(calls)==1: raise GenerationError('限流',diagnostic={'http_status':429})
        return executor(*args)
    assert process_standard_one(store,flaky)
    job=client.get('/api/image-jobs/'+source['images'][0]['id']).json()
    assert job['status']=='succeeded' and len(calls)==2
    assert [a['status'] for a in job['execution_result']['attempts']]==['failed','succeeded']


def test_repeat_failure_is_bounded_to_three_calls_and_next_image_runs(project_setup):
    client,store,*_=project_setup
    source=submitted(project_setup); calls=[]
    def fail(*args):
        calls.append(1);raise GenerationError('普通失败')
    assert process_standard_one(store,fail)
    job=client.get('/api/image-jobs/'+source['images'][0]['id']).json()
    assert job['status']=='failed' and len(calls)==3
    assert len(job['execution_result']['attempts'])==3
    assert process_standard_one(store,executor)
    jobs=client.get('/api/creation-projects/'+source['id']).json()['images']
    assert {item['status'] for item in jobs}=={'failed','succeeded'}


def test_permission_denial_is_not_retried_and_leaves_remaining_batch_queued(project_setup):
    client,store,*_=project_setup
    source=submitted(project_setup);calls=[]
    def denied(*args):
        calls.append(1);raise GenerationError('权限拒绝',diagnostic={'http_status':403})
    assert process_standard_one(store,denied)
    jobs=client.get('/api/creation-projects/'+source['id']).json()['images']
    assert len(calls)==1 and {i['status'] for i in jobs}=={'failed','queued'}
    assert process_standard_one(store,executor)
    assert {i['status'] for i in client.get('/api/creation-projects/'+source['id']).json()['images']}=={'failed','succeeded'}


def test_uncertain_timeout_never_retries_paid_call(project_setup):
    client,store,*_=project_setup
    source=submitted(project_setup);calls=[]
    def uncertain(*args):
        calls.append(1);raise GenerationError('响应超时',True,{'error_type':'ReadTimeout'})
    assert process_standard_one(store,uncertain)
    job=client.get('/api/image-jobs/'+source['images'][0]['id']).json()
    assert len(calls)==1 and job['status']=='unknown'


def test_existing_output_prevents_retry(project_setup):
    client,store,*_=project_setup
    source=submitted(project_setup);calls=[]
    def saved(directory,*args):
        calls.append(1);(directory/'result.png').write_bytes(png());raise GenerationError('已有输出')
    assert process_standard_one(store,saved)
    job=client.get('/api/image-jobs/'+source['images'][0]['id']).json()
    assert len(calls)==1 and len(job['execution_result']['attempts'])==1
