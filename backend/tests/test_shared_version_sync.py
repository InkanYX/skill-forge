import io
import json
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.database import CreationProject, ImageJob, TeamProjectShare
from app.image_jobs import artifact, now
from app.team_sharing import publish
from test_auth import accounts, member
from test_image_jobs import png
from test_team_sharing import completed


def add_version(accounts, project_id, original, status='succeeded'):
    identifier=str(uuid4());batch_id=str(uuid4())
    artifact(accounts[3],identifier,'result.png').parent.mkdir(parents=True)
    artifact(accounts[3],identifier,'result.png').write_bytes(png())
    with Session(accounts[1].state.image_configs.engine) as session,session.begin():
        source=session.get(ImageJob,original)
        project=session.get(CreationProject,project_id)
        fields={column.name:getattr(source,column.name) for column in ImageJob.__table__.columns}
        fields.update(id=identifier,request_id=identifier,status=status,parent_job_id=None,
                      created_at='2026-12-12T00:00:00Z',updated_at=now())
        session.add(ImageJob(**fields))
        data=json.loads(project.content)
        old_batch=data['batches'][0]['execution_id']
        data['batches'].append({'execution_id':batch_id,'job_ids':[identifier],'created_at':now()})
        project.content=json.dumps(data);project.revision+=1
    return identifier,old_batch,batch_id


def test_share_capacity_is_two_gib_and_copy_boundary_remains_atomic(accounts,monkeypatch):
    import app.team_sharing as sharing
    assert sharing.MAX_SHARE_BYTES==2*1024**3
    assert sharing.SHARE_LIST_LIMIT==1000
    alice,user=member(accounts,'alice')
    project,_,_,sid=completed(accounts,user['id'])
    monkeypatch.setattr(sharing,'MAX_SHARE_BYTES',3*len(png()))
    with Session(accounts[2]) as session,session.begin():
        share=session.get(TeamProjectShare,sid)
        publish(session,accounts[3],share,session.get(CreationProject,project))
        version=share.version
        snapshot=share.content
    monkeypatch.setattr(sharing,'MAX_SHARE_BYTES',3*len(png())-1)
    with Session(accounts[2]) as session,session.begin():
        share=session.get(TeamProjectShare,sid)
        with pytest.raises(HTTPException) as failure:
            publish(session,accounts[3],share,session.get(CreationProject,project))
        assert failure.value.status_code==413
        assert share.version==version and share.content==snapshot


def test_deleted_version_withdraws_from_shared_view_files_and_export_when_republish_fails(accounts,monkeypatch):
    import app.team_sharing as sharing
    alice,user=member(accounts,'alice');bob,_=member(accounts,'bob')
    project,_,old,sid=completed(accounts,user['id'])
    latest,old_batch,new_batch=add_version(accounts,project,old)
    before=bob.get('/api/team-shares/'+sid).json()
    assert len(before['snapshot']['batches'])==2,before['snapshot'].get('publish_error')
    monkeypatch.setattr(sharing,'MAX_SHARE_BYTES',1)
    token=str(uuid4())
    deleted=alice.post('/api/creation-projects/'+project+'/batches/delete',json={
        'batch_ids':[old_batch],'request_id':token})
    assert deleted.status_code==200,deleted.text
    shared=bob.get('/api/team-shares/'+sid).json()
    assert [b['execution_id'] for b in shared['snapshot']['batches']]==[new_batch]
    assert {image['id'] for image in shared['snapshot']['images']}=={latest}
    assert all(not key.startswith('images/'+old+'/') for key in shared['snapshot']['files'])
    assert '2GB' in shared['snapshot']['publish_error']
    assert shared['version']>before['version']
    assert bob.get('/api/team-shares/'+sid+'/files/images/'+old+'/original.png').status_code==404
    assert bob.get('/api/team-shares/'+sid+'/files/images/'+latest+'/original.png').status_code==200
    downloaded=bob.get('/api/team-shares/'+sid+'/download')
    assert downloaded.status_code==200,downloaded.text
    with ZipFile(io.BytesIO(downloaded.content)) as bundle:
        assert not any(name.startswith('images/'+old+'/') for name in bundle.namelist())
        assert {image['id'] for image in json.loads(bundle.read('snapshot.json'))['images']}=={latest}
    assert artifact(accounts[3],old,'result.png').is_file()
    monkeypatch.setattr(sharing,'MAX_SHARE_BYTES',2*1024**3)
    restored=alice.post('/api/creation-projects/'+project+'/batches/restore/'+token)
    assert restored.status_code==200,restored.text
    shared=bob.get('/api/team-shares/'+sid).json()
    assert len(shared['snapshot']['batches'])==2
    assert 'publish_error' not in shared['snapshot']
    assert {image['id'] for image in shared['snapshot']['images']}=={old,latest}


def test_deletion_sync_does_not_wait_for_newest_version_to_succeed(accounts):
    alice,user=member(accounts,'alice');bob,_=member(accounts,'bob')
    project,_,old,sid=completed(accounts,user['id'])
    second,old_batch,second_batch=add_version(accounts,project,old)
    _,_,_=add_version(accounts,project,second,status='failed')
    response=alice.post('/api/creation-projects/'+project+'/batches/delete',json={
        'batch_ids':[old_batch],'request_id':str(uuid4())})
    assert response.status_code==200,response.text
    shared=bob.get('/api/team-shares/'+sid).json()['snapshot']
    assert [b['execution_id'] for b in shared['batches']]==[second_batch]
    assert {image['id'] for image in shared['images']}=={second}
    assert shared['final_job_ids']==[second]
