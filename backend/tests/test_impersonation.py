import json
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth import COOKIE, IMPERSONATION_COOKIE, digest
from app.database import AdminAudit, LoginSession, UserAccount
from test_auth import accounts, member, NEW


def enter(client,user):return client.post('/api/admin/users/'+user['id']+'/impersonate',json={})
def stop(client):return client.post('/api/auth/impersonation/stop',json={})


def test_admin_enters_without_password_and_returns_without_disrupting_member(accounts):
    admin,app,engine,_=accounts
    alice,user=member(accounts,'alice');bob,_=member(accounts,'bob')
    actor=admin.get('/api/auth/me').json()['user'];original=admin.cookies.get(COOKIE)
    assert enter(admin,user).status_code==200
    current=admin.get('/api/auth/me').json()
    assert current['user']['id']==user['id'] and current['user']['impersonation']['admin_id']==actor['id']
    assert admin.cookies.get(COOKIE)==original and current['can_return_admin']
    assert alice.get('/api/auth/me').json()['user']['id']==user['id']
    assert bob.get('/api/auth/me').json()['user'].get('impersonation') is None
    assert admin.get('/api/admin/users').status_code==403
    assert enter(admin,actor).status_code==403
    assert admin.post('/api/auth/password',json={'current_password':'alice-new-password','new_password':'changed-password'}).status_code==403
    assert stop(admin).json()['id']==actor['id']
    assert admin.get('/api/auth/me').json()['user']['id']==actor['id']
    assert not admin.cookies.get(IMPERSONATION_COOKIE)
    with Session(engine) as session:
        events=list(session.scalars(select(AdminAudit).where(AdminAudit.action.like('member.impersonation.%'))))
        assert {e.action for e in events}>={'member.impersonation.start','member.impersonation.stop','member.impersonation.request'}
        assert all(e.actor_id==actor['id'] and e.target==user['id'] for e in events)
        assert all('password' not in json.loads(e.detail) for e in events)


def test_member_denied_and_admin_target_constraints(accounts):
    admin,_,_,_=accounts;alice,user=member(accounts,'alice')
    assert enter(alice,user).status_code==403
    assert stop(alice).status_code==403
    assert enter(admin,admin.get('/api/auth/me').json()['user']).status_code==409
    assert enter(admin,{'id':str(uuid4())}).status_code==404
    pending=admin.post('/api/admin/users',json={'username':'newbie'}).json()['user']
    assert enter(admin,pending).status_code==409
    assert admin.put('/api/admin/users/'+user['id'],json={'display_name':'alice','is_active':False}).status_code==200
    assert enter(admin,user).status_code==409


def test_ticket_tampering_theft_and_replay_fail_closed(accounts):
    admin,app,_,_=accounts;alice,user=member(accounts,'alice')
    assert enter(admin,user).status_code==200
    ticket=admin.cookies.get(IMPERSONATION_COOKIE)
    token=ticket.split('.')[0]
    thief=TestClient(app);thief.cookies.set(COOKIE,token)
    assert thief.get('/api/products').status_code==401
    thief.cookies.clear();thief.cookies.set(IMPERSONATION_COOKIE,ticket)
    assert thief.get('/api/products').status_code==401
    alice.cookies.set(IMPERSONATION_COOKIE,ticket)
    assert alice.get('/api/products').status_code==401
    assert stop(admin).status_code==200
    admin.cookies.set(IMPERSONATION_COOKIE,ticket,domain='testserver.local',path='/')
    assert admin.get('/api/products').status_code==401
    assert admin.get('/api/auth/me').json()['can_return_admin']
    assert stop(admin).status_code==200
    assert admin.get('/api/products').status_code==200
    assert enter(admin,user).status_code==200
    fresh=admin.cookies.get(IMPERSONATION_COOKIE)
    admin.cookies.set(IMPERSONATION_COOKIE,fresh[:-1]+('0' if fresh[-1]!='0' else '1'),domain='testserver.local',path='/')
    assert admin.get('/api/products').status_code==401
    assert stop(admin).status_code==200


def test_target_disable_or_password_reset_invalidates_delegation_and_return_works(accounts):
    admin,app,_,_=accounts;alice,user=member(accounts,'alice')
    other_admin=TestClient(app)
    assert other_admin.post('/api/auth/login',json={'username':'admin','password':NEW}).status_code==200
    for action in ('reset','disable'):
        assert enter(admin,user).status_code==200
        if action=='reset':
            result=other_admin.post('/api/admin/users/'+user['id']+'/reset-password',json={}).json()
        else:
            other_admin.put('/api/admin/users/'+user['id'],json={'display_name':'alice','is_active':False})
        assert admin.get('/api/products').status_code==401
        assert stop(admin).status_code==200
        if action=='reset':
            alice.post('/api/auth/login',json={'username':'alice','password':result['temporary_password']})
            alice.post('/api/auth/password',json={'current_password':result['temporary_password'],'new_password':'alice-again-password'})


def test_admin_revocation_expiry_and_logout(accounts):
    admin,app,engine,_=accounts;alice,user=member(accounts,'alice')
    assert enter(admin,user).status_code==200
    ticket=admin.cookies.get(IMPERSONATION_COOKIE)
    with Session(engine) as session,session.begin():
        session.get(LoginSession,digest('sf-delegated:'+ticket.split('.')[0])).expires_at=time.time()-1
    assert admin.get('/api/products').status_code==401
    assert stop(admin).status_code==200
    assert enter(admin,user).status_code==200
    original=admin.cookies.get(COOKIE)
    assert admin.post('/api/auth/logout',json={}).status_code==200
    assert not admin.cookies.get(COOKIE) and not admin.cookies.get(IMPERSONATION_COOKIE)
    assert alice.get('/api/auth/me').json()['user']['id']==user['id']
    admin.cookies.set(COOKIE,original);admin.cookies.set(IMPERSONATION_COOKIE,ticket)
    assert admin.get('/api/products').status_code==401
