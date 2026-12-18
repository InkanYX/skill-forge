import json
import io
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from PIL import Image

from app.creation_materials import material_path
from app.creation_projects import process_creation_one
from app.database import CreationDocument, CreationExecution, CreationProject, ImageConfiguration, ImageJob
from app.image_final_versions import final_project_set
from app.image_jobs import artifact
from app.image_provider import normalize_image
from test_creation_projects import project_setup
from test_image_final_versions import revision
from test_image_jobs import png
from test_project_delivery import finished, submitted
from test_standard_images import standard


def enable_edit(engine):
    with Session(engine) as session, session.begin():
        config=session.scalar(select(ImageConfiguration))
        options=json.loads(config.model_settings)
        options['image-editor']['capabilities']={'edit':{'state':'supported'}}
        config.model_settings=json.dumps(options)


def body(project):
    return {'revision':str(project['revision']),'request_id':str(uuid4()),
        'batch_id':project['batches'][-1]['execution_id'],'title':'炭灰换色套图',
        'color_name':'炭灰','change_parts':'仅顶篷布，包括细节窗中的顶布',
        'preserve_parts':'框架、文字和场景','image_model':'image-editor'}


def post(client, project, value, raw=None):
    return client.post('/api/creation-projects/'+project['id']+'/recolor',data=value,
        files={'file':('目标颜色.png',raw or png()+b'target-color','image/png')})


def test_recolor_uses_final_successful_artwork_and_actual_color_photo_idempotently(project_setup):
    client,store,engine,directory,_=project_setup
    source=finished(project_setup)
    enable_edit(engine)
    with Session(engine) as session,session.begin():
        root=session.get(ImageJob,source['batches'][-1]['job_ids'][0])
        final=revision(session,root,10)
        revision(session,final,11,status='failed')
        final_id=final.id
        buffer=io.BytesIO();Image.new('RGB',(12,8),'red').save(buffer,format='PNG');final_bytes=buffer.getvalue()
        path=artifact(directory,final.id,'result.png');path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(final_bytes)
    preview=client.get('/api/creation-projects/'+source['id']+'/recolor-source',params={'batch_id':source['batches'][-1]['execution_id']})
    assert preview.status_code==200,preview.text
    assert preview.json()['items'][0]['id']==final_id
    value=body(source);result=post(client,source,value)
    assert result.status_code==202,result.text
    target=result.json()
    assert target['id']!=source['id']
    assert target['recolor_source']['job_ids']==[final_id,source['images'][1]['id']]
    assert target['recolor_source']['color_name']=='炭灰'
    assert post(client,source,value).json()['id']==target['id']
    assert post(client,source,{**value,'change_parts':'框架'}).status_code==409
    shot=target['documents']['brief']['content']['shots'][0]
    assert shot['size']=='1464x600'
    assert shot['copy']==source['documents']['brief']['content']['shots'][0]['copy']
    assert material_path(directory,target['id'],shot['reference_ids'][0]).read_bytes()==final_bytes
    assert material_path(directory,target['id'],shot['reference_ids'][1]).read_bytes()==png()+b'target-color'
    prompt=target['documents']['prompts']['content']['prompts'][0]['prompt']
    assert prompt.startswith('Edit only') and 'Image 2' in prompt and 'CONFIRMED SCENE EXACT PROMPT' not in prompt
    assert process_creation_one(store)
    updated=client.get('/api/creation-projects/'+target['id']).json()
    assert len(updated['images'])==2
    assert all(i['mode']=='edit' for i in updated['images'])
    image=updated['images'][0]
    roles=image['execution_profile']['reference_manifest']
    assert roles[0]['role']=='style' and roles[1]['role']=='material'
    assert '目标颜色' in roles[1]['usage']
    assert artifact(directory,image['id'],'reference.png').read_bytes()==normalize_image(final_bytes)
    assert artifact(directory,image['id'],'reference-2.png').read_bytes()==normalize_image(png()+b'target-color')
    assert client.get('/api/creation-projects/'+source['id']).json()['batches']==source['batches']


@pytest.mark.parametrize('issue',['unfinished','capability','provider','missing','blank','bad-file','foreign'])
def test_recolor_rejects_invalid_inputs_without_queuing_paid_jobs(project_setup,issue):
    client,store,engine,directory,_=project_setup
    source=submitted(project_setup) if issue=='unfinished' else finished(project_setup)
    enable_edit(engine)
    value=body(source)
    with Session(engine) as session, session.begin():
        if issue=='capability':
            config=session.scalar(select(ImageConfiguration));options=json.loads(config.model_settings)
            options['image-editor']['capabilities']={'edit':{'state':'unsupported'}};config.model_settings=json.dumps(options)
        if issue=='provider':
            job=session.get(ImageJob,source['images'][0]['id']);profile=json.loads(job.execution_profile)
            profile['base_url']='https://other.example/v1';job.execution_profile=json.dumps(profile)
        if issue=='foreign': session.get(CreationProject,source['id']).owner_id='another-account'
    if issue=='missing': artifact(directory,source['images'][0]['id'],'result.png').unlink()
    if issue=='blank': value['change_parts']=' '
    result=post(client,source,value,b'not-an-image' if issue=='bad-file' else None)
    assert result.status_code in (404,409,422),result.text
    with Session(engine) as session:
        assert len(list(session.scalars(select(CreationExecution))))==1
        assert len(list(session.scalars(select(ImageJob))))==2


def test_split_set_preview_and_recolor_include_every_slot_in_plan_order(project_setup):
    client,store,engine,_,_=project_setup
    source=finished(project_setup);enable_edit(engine)
    with Session(engine) as session,session.begin():
        row=session.get(CreationProject,source['id']);data=json.loads(row.content)
        batch=data['batches'][0]
        # Detail was submitted first, followed by the hero; a full variant still
        # uses the confirmed plan order rather than submission order.
        first={**batch,'execution_id':str(uuid4()),'shot_ids':['detail'],'job_ids':[batch['job_ids'][1]]}
        last={**batch,'execution_id':str(uuid4()),'shot_ids':['scene'],'job_ids':[batch['job_ids'][0]]}
        data['batches']=[first,last];row.content=json.dumps(data)
        assert final_project_set(session,row,data)==batch['job_ids']
    source=client.get('/api/creation-projects/'+source['id']).json()
    result=post(client,source,body(source));assert result.status_code==202,result.text
    assert result.json()['recolor_source']['job_ids']==batch['job_ids']
    assert [s['id'] for s in result.json()['documents']['brief']['content']['shots']]==['scene','detail']


def test_team_keeps_previous_complete_set_while_new_plan_incomplete(project_setup):
    _,_,engine,_,_=project_setup
    source=finished(project_setup)
    with Session(engine) as session,session.begin():
        row=session.get(CreationProject,source['id']);data=json.loads(row.content)
        original=data['batches'][0]
        old_brief=session.get(CreationDocument,data['active']['brief'])
        new_id=str(uuid4())
        session.add(CreationDocument(id=new_id,project_id=row.id,stage='brief',version=99,content=old_brief.content,created_at=old_brief.created_at))
        root=session.get(ImageJob,original['job_ids'][0])
        new=revision(session,root,10,parent_job_id=None,task_id=row.id)
        profile=json.loads(new.execution_profile);profile['source_documents']['brief']=new_id;new.execution_profile=json.dumps(profile)
        data['batches'].append({'execution_id':str(uuid4()),'shot_ids':['scene'],'job_ids':[new.id]})
        assert final_project_set(session,row,data)==original['job_ids']


def upload_recolor(client, value, images=None):
    return client.post('/api/creation-projects/recolor-upload', data=value, files=[
        *(('images', (name, raw, 'image/png')) for name, raw in (images or [('底图一.png', png()), ('底图二.png', png()+b'second')])),
        ('file', ('颜色参考.png', png()+b'color-reference', 'image/png'))])


def test_uploaded_recolor_keeps_sources_separate_and_queues_real_edits(project_setup):
    client,store,engine,directory,_=project_setup
    enable_edit(engine)
    value={'request_id':str(uuid4()),'title':'外部底图换色','color_name':'炭灰',
        'change_parts':'顶篷布','preserve_parts':'其他部件及文字场景','image_model':'image-editor'}
    buffer=io.BytesIO();Image.new('RGB',(24,16),'blue').save(buffer,format='PNG')
    second=buffer.getvalue()
    images=[('底图一.png',png()),('底图二.png',second)]
    result=upload_recolor(client,value,images)
    assert result.status_code==202,result.text
    target=result.json()
    assert target['recolor_source']['mode']=='upload'
    assert target['stage']=='images' and target['busy']
    shots=target['documents']['brief']['content']['shots']
    assert [s['name'] for s in shots]==['底图一.png','底图二.png']
    assert [s['size'] for s in shots]==['12x8','24x16']
    assert shots[0]['reference_ids'][0]!=shots[1]['reference_ids'][0]
    for index,shot in enumerate(shots):
        refs=shot['reference_ids']
        assert len(refs)==2 and refs[1]==target['recolor_source']['color_material_id']
        assert material_path(directory,target['id'],refs[0]).read_bytes()==(second if index else png())
        assert material_path(directory,target['id'],refs[1]).read_bytes()==png()+b'color-reference'
    assert upload_recolor(client,value,images).json()['id']==target['id']
    assert upload_recolor(client,{**value,'change_parts':'框架'},images).status_code==409
    assert process_creation_one(store)
    updated=client.get('/api/creation-projects/'+target['id']).json()
    assert len(updated['images'])==2
    assert all(i['mode']=='edit' for i in updated['images'])
    assert [i['size'] for i in updated['images']]==['12x8','24x16']
    for job in updated['images']:
        assert job['execution_profile']['reference_manifest'][0]['usage'].startswith('实际待换色底图')
        assert 'user-uploaded artwork' in job['prompt']
    with Session(engine) as session:
        assert len(list(session.scalars(select(CreationExecution))))==1


@pytest.mark.parametrize('issue',['invalid','pdf','too-many','too-large','total','capability','foreign'])
def test_uploaded_recolor_rejects_invalid_inputs_without_side_effects(project_setup,issue,monkeypatch):
    client,store,engine,directory,_=project_setup
    enable_edit(engine)
    value={'request_id':str(uuid4()),'title':'换色','color_name':'灰',
        'change_parts':'顶布','preserve_parts':'其他部件','image_model':'image-editor'}
    images=None
    if issue=='invalid': images=[('假图片.png',b'invalid-image')]
    if issue=='pdf':
        buffer=io.BytesIO();Image.new('RGB',(12,8),'white').save(buffer,format='PDF')
        images=[('说明书.pdf',buffer.getvalue())]
    if issue=='too-many': images=[(str(i)+'.png',png()) for i in range(17)]
    if issue=='too-large': images=[('过大.png',png()+b'0'*(20*1024*1024))]
    if issue=='total': monkeypatch.setattr('app.upload_recolor.MAX_TOTAL',len(png())*2)
    if issue=='capability':
        with Session(engine) as session,session.begin():
            config=session.scalar(select(ImageConfiguration));options=json.loads(config.model_settings)
            options['image-editor']['capabilities']={'edit':{'state':'unsupported'}}
            config.model_settings=json.dumps(options)
    if issue=='foreign':
        result=upload_recolor(client,value)
        assert result.status_code==202,result.text
        with Session(engine) as session,session.begin():
            session.get(CreationProject,result.json()['id']).owner_id='another-account'
        assert upload_recolor(client,value).status_code==404
        return
    before=list((directory/'creation-projects').glob('*/materials'))
    result=upload_recolor(client,value,images)
    assert result.status_code in (409,422),result.text
    assert list((directory/'creation-projects').glob('*/materials'))==before
    with Session(engine) as session:
        assert not list(session.scalars(select(CreationExecution)))
        assert not list(session.scalars(select(ImageJob)))


def test_uploaded_recolor_accepts_multi_image_body_over_single_image_limit(project_setup):
    client,_,engine,_,_=project_setup
    enable_edit(engine)
    value={'request_id':str(uuid4()),'title':'大图批量换色','color_name':'灰',
        'change_parts':'顶布','preserve_parts':'其他部件','image_model':'image-editor'}
    # Native references retain their original bytes; aggregate multipart uploads
    # must not be rejected by the older 21 MB single-material body limit.
    raw=png()+b'0'*(11*1024*1024)
    result=upload_recolor(client,value,[('一.png',raw),('二.png',raw)])
    assert result.status_code==202,result.text
    assert len(result.json()['materials'])==3
