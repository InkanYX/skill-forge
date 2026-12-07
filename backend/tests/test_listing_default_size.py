import json
from uuid import uuid4
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.creation_projects import process_creation_one
from app.database import CreationExecution, ImageJob
from app.image_purpose import resolved_shot_size
from test_creation_projects import project_setup, confirmed_project, edit, confirm
from test_standard_images import standard


@pytest.mark.parametrize('kind,size,expected',[
    ('listing','default','2000x2000'),('a_plus','default','1464x600'),
    ('listing','1200x800','1200x800'),('a_plus','1200x900','1200x900'),
    ('any','default','default'),('detail','default','default')])
def test_typed_defaults_preserve_explicit_dimensions(kind,size,expected):
    assert resolved_shot_size({'learning':{'image_type':kind}},size)==expected


@pytest.mark.parametrize('goal,expected',[('制作商品套图','2000x2000'),('制作A+','1464x600')])
def test_saved_brief_and_actual_image_request_have_concrete_size(project_setup,goal,expected):
    client,store,engine,directory,_=project_setup
    project=confirmed_project(project_setup)
    # Keep this test focused on server fallback, including historical briefs.
    with Session(engine) as session,session.begin():
        from app.database import CreationProject,CreationDocument
        row=session.get(CreationProject,project['id']);data=json.loads(row.content)
        data['goal']=goal;row.content=json.dumps(data)
        brief=session.get(CreationDocument,data['active']['brief'])
        content=json.loads(brief.content)
        content['shots'][0]['size']='default'
        content['shots'][1]['size']='default'
        brief.content=json.dumps(content)
    response=client.post('/api/creation-projects/'+project['id']+'/generate',json={
        'revision':project['revision'],'request_id':str(uuid4()),'shot_ids':['scene','detail']})
    assert response.status_code==202,response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        jobs=session.scalars(select(ImageJob)).all()
        assert len(jobs)==2
        for job in jobs:
            assert job.size==expected
            assert json.loads(job.execution_profile)['parameters']['size']==expected
