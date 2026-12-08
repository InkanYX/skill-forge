"""Explicit admin projections: never bypass ownership for model configurations."""
import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.database import (AdminAudit, AdminIntegration, AdminModeration, AdminSetting, AdminUsage,
    AgentRun, CreationExecution, CreationProject, ImageJob, ProductImageExperience,
    TeamProjectShare, UserAccount, WorkflowCase)
from app.market_insights import MarketQuery
from app.admin_policy import MAX_WORKERS, now, policy, policy_lock, today
from app.model_configs import FileConfigStore


class AccountLimits(BaseModel):
    model_config = ConfigDict(extra='forbid')
    concurrency: int | None = Field(default=None, ge=1, le=MAX_WORKERS)
    daily_images: int | None = Field(default=None, ge=0, le=100000)
    daily_research: int | None = Field(default=None, ge=0, le=100000)


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0)
    global_concurrency: int = Field(ge=1, le=MAX_WORKERS)
    account_concurrency: int = Field(ge=1, le=MAX_WORKERS)
    daily_images: int = Field(ge=0, le=100000)
    daily_research: int = Field(ge=0, le=100000)
    global_daily_images: int = Field(ge=0, le=1000000)
    global_daily_research: int = Field(ge=0, le=1000000)
    accounts: dict[UUID, AccountLimits] = Field(default_factory=dict, max_length=1000)

    @model_validator(mode='after')
    def concurrency_fits(self):
        if self.account_concurrency > self.global_concurrency or any(
            item.concurrency and item.concurrency > self.global_concurrency for item in self.accounts.values()):
            raise ValueError('账号并发不能超过全局并发。')
        return self


class ModerationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    hidden: bool
    reason: str = Field(min_length=1, max_length=300)


class IntegrationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0)
    enabled: bool
    api_key: SecretStr | None = Field(default=None)


def audit(session, actor, action, target, detail=None):
    session.add(AdminAudit(id=str(uuid4()), actor_id=actor['id'], action=action,
        target=target, detail=json.dumps(detail or {}, ensure_ascii=False), created_at=now()))


def build_admin_router(engine, directory):
    def admin(request: Request):
        user = request.state.user
        if not user or user.get('role') != 'admin':
            raise HTTPException(403, '仅管理员可以使用管理中心。')
        if engine is None:
            raise HTTPException(503, '管理中心需要数据库。')
        return user

    router = APIRouter(prefix='/api/admin/center', tags=['admin-center'], dependencies=[Depends(admin)])

    @router.get('/policy')
    def read_policy():
        with Session(engine) as session:
            row = session.get(AdminSetting, 'policy')
            return {**policy(session), 'revision': row.revision if row else 0}

    @router.put('/policy')
    def save_policy(body: PolicyInput, actor=Depends(admin)):
        with Session(engine) as session, session.begin():
            policy_lock(session)
            row = session.get(AdminSetting, 'policy', with_for_update=True)
            if body.revision != (row.revision if row else 0):
                raise HTTPException(409, '配置已被其他管理员更新，请刷新后再保存。')
            known = set(session.scalars(select(UserAccount.id)))
            if any(str(key) not in known for key in body.accounts):
                raise HTTPException(422, '账号额度包含不存在的账号。')
            content = body.model_dump(mode='json', exclude={'revision'})
            content['accounts'] = {key: {k: v for k, v in value.items() if v is not None}
                                   for key, value in content['accounts'].items()}
            if row:
                row.content, row.revision = json.dumps(content), row.revision + 1
            else:
                row = AdminSetting(id='policy', content=json.dumps(content), revision=1)
                session.add(row)
            audit(session, actor, 'policy.update', 'policy', content)
            return {**content, 'revision': row.revision}

    @router.get('/usage')
    def usage():
        with Session(engine) as session:
            rows = session.execute(select(AdminUsage.owner_id, AdminUsage.kind, func.count())
                .where(AdminUsage.day == today()).group_by(AdminUsage.owner_id, AdminUsage.kind))
            return {'day': today(), 'timezone': 'Asia/Shanghai', 'items': [
                {'owner_id': owner, 'kind': kind, 'attempts': count} for owner, kind, count in rows]}

    task_types = {'image': ImageJob.__table__, 'analysis': CreationExecution.__table__,
                  'agent': AgentRun.__table__, 'research': MarketQuery.__table__}

    @router.get('/tasks')
    def tasks(kind: Literal['image', 'analysis', 'agent', 'research'] = 'image',
              status: str = Query(default='', max_length=24), owner: str = Query(default='', max_length=36),
              page: int = Query(default=1, ge=1), page_size: int = Query(default=30, ge=1, le=100)):
        table = task_types[kind]
        projects = CreationProject.__table__
        owner_column = projects.c.owner_id if kind == 'analysis' else table.c.owner_id
        source = table.join(projects, table.c.project_id == projects.c.id) if kind == 'analysis' else table
        title = projects.c.title if kind == 'analysis' else (
            table.c.shot_name if kind == 'image' else table.c.tool if kind == 'research' else table.c.id)
        conditions = []
        if status: conditions.append(table.c.status == status)
        if owner: conditions.append(owner_column == owner)
        with Session(engine) as session:
            total = session.scalar(select(func.count()).select_from(source).where(*conditions))
            rows = session.execute(select(table.c.id, owner_column.label('owner_id'), title.label('title'),
                table.c.status, table.c.created_at, table.c.updated_at).select_from(source).where(*conditions)
                .order_by(table.c.created_at.desc(), table.c.id).offset((page - 1) * page_size).limit(page_size)).mappings()
            return {'items': [dict(row) | {'kind': kind} for row in rows], 'total': total, 'page': page}

    @router.post('/tasks/{kind}/{identifier}/cancel')
    def cancel(kind: Literal['image', 'analysis', 'agent', 'research'], identifier: UUID, actor=Depends(admin)):
        table = task_types[kind]
        with Session(engine) as session, session.begin():
            values = {'status': 'cancelled', 'updated_at': now()}
            if kind == 'image':
                values.update(message='管理员取消排队，未调用服务商。', encrypted_key='', lease_until=None)
            if kind == 'research': values.update(active_key=None, error='管理员取消排队，未调用服务商。')
            if kind == 'analysis': values.update(lease_until=None, error='管理员取消排队，未调用服务商。')
            if kind == 'agent': values.update(finished_at=now(), error='管理员取消排队，未调用服务商。')
            result = session.execute(update(table).where(table.c.id == str(identifier), table.c.status == 'queued').values(**values))
            if result.rowcount != 1:
                raise HTTPException(409, '仅可取消排队任务；任务可能已开始，请刷新查看。')
            audit(session, actor, 'task.cancel', kind + ':' + str(identifier))
            return {'status': 'cancelled'}

    content_types = {'project': TeamProjectShare.__table__, 'case': WorkflowCase.__table__,
                     'experience': ProductImageExperience.__table__}

    @router.get('/content')
    def content(kind: Literal['project', 'case', 'experience'] = 'project', page: int = Query(default=1, ge=1)):
        table = content_types[kind]
        # Only metadata enters the cross-account management page, never project source/configuration blobs.
        columns = [table.c.id, table.c.owner_id]
        columns += [table.c.title] if kind != 'experience' else [table.c.status, table.c.content]
        with Session(engine) as session:
            rows = session.execute(select(*columns).order_by(table.c.id).offset((page - 1) * 30).limit(30)).mappings()
            items = []
            for row in rows:
                state = session.get(AdminModeration, kind + ':' + row['id'])
                item = dict(row)
                if kind == 'experience':
                    try:
                        guidance = json.loads(item.pop('content')).get('guidance', '')
                    except (TypeError, ValueError, AttributeError):
                        guidance = ''
                    item['title'] = str(guidance)[:160] or '作图经验'
                items.append(item | {'hidden': bool(state and state.hidden), 'reason': state.reason if state else ''})
            return {'items': items, 'total': session.scalar(select(func.count()).select_from(table)), 'page': page}

    @router.put('/content/{kind}/{identifier}')
    def moderate(kind: Literal['project', 'case', 'experience'], identifier: UUID, body: ModerationInput, actor=Depends(admin)):
        table = content_types[kind]
        with Session(engine) as session, session.begin():
            policy_lock(session)
            if not session.scalar(select(table.c.id).where(table.c.id == str(identifier))):
                raise HTTPException(404, '内容不存在。')
            target = kind + ':' + str(identifier)
            row = session.get(AdminModeration, target)
            if row: row.hidden, row.reason = body.hidden, body.reason
            else: session.add(AdminModeration(id=target, hidden=body.hidden, reason=body.reason))
            audit(session, actor, 'content.hide' if body.hidden else 'content.restore', target, {'reason': body.reason})
            return {'hidden': body.hidden}

    @router.get('/integrations')
    def integrations():
        from app.sellersprite import shared_key
        from app.market_insights import xiyou_key
        from app.category_sources import source_key
        with Session(engine) as session:
            items = []
            for name, loader in (('sellersprite', shared_key), ('xiyou', xiyou_key), ('youtube', lambda: source_key('youtube')), ('brave', lambda: source_key('brave'))):
                row = session.get(AdminIntegration, name)
                items.append({'id': name, 'configured': bool(loader()), 'enabled': row.enabled if row else True,
                    'revision': row.revision if row else 0, 'source': 'managed' if row else 'environment'})
            return {'items': items}

    @router.put('/integrations/{provider}')
    def integration(provider: Literal['sellersprite', 'xiyou', 'youtube', 'brave'], body: IntegrationInput, actor=Depends(admin)):
        with Session(engine) as session, session.begin():
            policy_lock(session)
            row = session.get(AdminIntegration, provider, with_for_update=True)
            if body.revision != (row.revision if row else 0):
                raise HTTPException(409, '公共连接已更新，请刷新后重试。')
            key = body.api_key.get_secret_value().strip() if body.api_key is not None else None
            if key is not None and (not key or len(key) > 4096 or any(c in key for c in '\r\n')):
                raise HTTPException(422, '请输入有效密钥。')
            if body.enabled and not key and not (row and row.encrypted_key):
                # Import existing shared environment credential only when explicitly taking over management.
                from app.sellersprite import shared_key
                from app.market_insights import xiyou_key
                from app.category_sources import source_key
                key = (shared_key if provider == 'sellersprite' else xiyou_key)() if provider in ('sellersprite', 'xiyou') else source_key(provider)
                if not key: raise HTTPException(422, '启用前请填写团队密钥。')
            store = FileConfigStore(directory / 'admin-integrations')
            if not store.key_path.is_file() and session.scalar(select(AdminIntegration.id).where(AdminIntegration.encrypted_key != '').limit(1)):
                raise HTTPException(503, '公共 MCP 加密文件缺失，请恢复原文件后再保存。')
            encrypted = store._cipher().encrypt(key.encode()).decode() if key else None
            if row:
                if encrypted is not None: row.encrypted_key = encrypted
                row.enabled, row.revision = body.enabled, row.revision + 1
            else:
                session.add(AdminIntegration(id=provider, encrypted_key=encrypted or '', enabled=body.enabled, revision=1))
            audit(session, actor, 'integration.update', provider, {'enabled': body.enabled, 'key_replaced': body.api_key is not None})
            return {'saved': True}

    @router.get('/audit')
    def records(page: int = Query(default=1, ge=1)):
        with Session(engine) as session:
            rows = session.scalars(select(AdminAudit).order_by(AdminAudit.created_at.desc(), AdminAudit.id)
                .offset((page - 1) * 30).limit(30))
            return {'items': [{key: getattr(row, key) for key in ('id', 'actor_id', 'action', 'target', 'created_at')}
                             for row in rows], 'total': session.scalar(select(func.count()).select_from(AdminAudit)), 'page': page}

    return router
