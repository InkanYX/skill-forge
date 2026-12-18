from uuid import uuid4

from sqlalchemy.orm import Session

from app.database import CreationProject, TeamProjectShare
from app.image_jobs import now
from test_auth import accounts, member


def add(session, owner, title, kind, source=None, visibility='team'):
    pid, sid = str(uuid4()), str(uuid4())
    session.add(CreationProject(id=pid,owner_id=owner,title=title,kind=kind,
        source_product_id=source,revision=1,content='{}',created_at=now(),updated_at=now()))
    session.add(TeamProjectShare(id=sid,project_id=pid,owner_id=owner,title=title,kind=kind,
        visibility=visibility,version=0,source_revision=0,content='{}',created_at=now(),updated_at=now()))
    return pid,sid


def test_directory_preserves_account_product_plan_relationship_and_privacy(accounts):
    alice,a=member(accounts,'alice');bob,b=member(accounts,'bob')
    with Session(accounts[2]) as session,session.begin():
        product,product_share=add(session,a['id'],'凉棚资料','product')
        first,first_share=add(session,a['id'],'场景套图','plan',product)
        second,second_share=add(session,a['id'],'A+方案','plan',product)
        private,private_share=add(session,a['id'],'私有产品名称','product',visibility='private')
        orphan,orphan_share=add(session,a['id'],'历史策划','plan',private)
        add(session,b['id'],'同名产品','product')
    response=bob.get('/api/team-shares/directory')
    assert response.status_code==200,response.text
    data=response.json();rows={r['id']:r for r in data['items']}
    assert {a['id'],b['id']}.issubset({u['id'] for u in data['accounts']})
    assert rows[first_share]['source_product_id']==product
    assert rows[second_share]['source_product_id']==product
    assert rows[orphan_share]['source_product_id'] is None
    assert private_share not in rows and '私有产品名称' not in response.text
    assert rows[first_share]['author']['id']==a['id']
    assert 'snapshot' not in rows[product_share]
    mine=alice.get('/api/team-shares/directory?mine=true').json()
    assert mine['accounts']==[{'id':a['id'],'name':'alice'}]
    assert all(r['author']['id']==a['id'] for r in mine['items'])
    assert next(r for r in mine['items'] if r['id']==orphan_share)['source_product_id']==private
    assert private_share in {r['id'] for r in mine['items']}
    assert bob.get('/api/creation-projects/'+first).status_code==404


def test_directory_does_not_lose_products_after_flat_list_limit(accounts):
    client,_,engine,_=accounts
    user=client.get('/api/auth/me').json()['user']
    with Session(engine) as session,session.begin():
        product,_=add(session,user['id'],'最早产品','product')
        for index in range(201): add(session,user['id'],f'策划{index}','plan',product)
    data=client.get('/api/team-shares/directory').json()
    assert len(data['items'])==202
    assert len(client.get('/api/team-shares').json()['items'])==202
    assert len([row for row in data['items'] if row['source_product_id']==product])==201
