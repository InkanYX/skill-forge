"""Explicit sales-owner reassignment, derived solely from the sales master."""
import json
from collections import Counter

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.material_registry import MaterialRecord, apply_values, audit, digest, dumps, now, validated, view

OWNERSHIP = {'sales': '销售', 'sales_key': '销售字段', 'department': '部门', 'team': '团队', 'group': '小组'}


class SelectedRelation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)


class SalesCorrectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    records: list[SelectedRelation] = Field(min_length=1, max_length=200)
    sales_record_id: str = Field(min_length=1, max_length=36)


class SalesCorrectionConfirm(SalesCorrectionInput):
    token: str = Field(min_length=64, max_length=64)


def attach_sales_correction_routes(router, engine, actor):
    @router.get('/sales-corrections/options')
    def options(request: Request):
        actor(request, True)
        with Session(engine) as session:
            rows = session.scalars(select(MaterialRecord).where(MaterialRecord.kind == 'sales', MaterialRecord.deleted == False, MaterialRecord.active == True).order_by(MaterialRecord.department, MaterialRecord.id))
            return [{'id': row.id, 'data': json.loads(row.content)} for row in rows]

    def plan(session, body):
        ids = [r.id for r in body.records]
        if len(set(ids)) != len(ids):
            raise HTTPException(422, '所选关系重复，请重新选择。')
        locked = {r.id: r for r in session.scalars(select(MaterialRecord).where(MaterialRecord.id.in_([*ids, body.sales_record_id])).order_by(MaterialRecord.id).with_for_update())}
        owner = locked.get(body.sales_record_id)
        if not owner or owner.kind != 'sales' or owner.deleted or not owner.active:
            raise HTTPException(422, '请选择有效的销售归属记录。')
        owner_data = json.loads(owner.content)
        if not all(owner_data.get(k) for k in ('sales', 'sales_key', 'department')):
            raise HTTPException(422, '该销售的姓名、销售字段或部门不完整，请先在销售归属中补齐。')
        ownership = {k: owner_data.get(k, '') for k in OWNERSHIP}
        items = []
        for selected in sorted(body.records, key=lambda r: r.id):
            row = locked.get(selected.id)
            if not row or row.kind != 'links' or row.deleted:
                raise HTTPException(409, '所选链接关系已删除或无效，请刷新后重新选择。')
            if row.revision != selected.revision:
                raise HTTPException(409, '所选关系已被更正，请刷新后重新选择；本次未保存。')
            before = json.loads(row.content)
            after = validated('links', {**before, **ownership})
            items.append({'id': row.id, 'revision': row.revision, 'before': before, 'after': after,
                          'status': 'ready' if after != before else 'unchanged', 'message': '',
                          'changes': [{'field': k, 'label': label, 'before': before.get(k, ''), 'after': after[k]} for k, label in OWNERSHIP.items() if before.get(k, '') != after[k]]})
        fingerprints = {e['id']: digest(['links', e['after']]) for e in items}
        repeats = Counter(fingerprints.values())
        conflicts = {r.fingerprint: r.id for r in session.scalars(select(MaterialRecord).where(MaterialRecord.fingerprint.in_(set(fingerprints.values()))))}
        for entry in items:
            fingerprint = fingerprints[entry['id']]
            if repeats[fingerprint] > 1 or conflicts.get(fingerprint, entry['id']) != entry['id']:
                entry.update(status='invalid', message='更正后将与另一条关系完全重复，请先核对重复记录。')
        snapshot = {'sales_record_id': owner.id, 'sales_revision': owner.revision, 'ownership': ownership, 'items': items}
        return {**snapshot, 'token': digest(snapshot), 'counts': dict(Counter(e['status'] for e in items)),
                'empty_fields': [label for k, label in OWNERSHIP.items() if not ownership[k]]}, locked

    @router.post('/sales-corrections/check')
    def check(body: SalesCorrectionInput, request: Request):
        actor(request, True)
        with Session(engine) as session:
            result, _ = plan(session, body)
            return result

    @router.post('/sales-corrections/confirm')
    def confirm(body: SalesCorrectionConfirm, request: Request):
        name = actor(request, True)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            result, locked = plan(session, body)
            if result['token'] != body.token:
                raise HTTPException(409, '销售归属或关系已变化，请重新预览；本次未保存。')
            if result['counts'].get('invalid'):
                raise HTTPException(409, '所选关系存在重复冲突，请调整选择后重新预览；本次未保存。')
            for entry in result['items']:
                if entry['status'] != 'ready':
                    continue
                row = locked[entry['id']]
                before = view(row)
                apply_values(row, entry['after'])
                row.revision += 1
                source = json.loads(row.source)
                source.setdefault('sales_corrections', []).append({'sales_record_id': body.sales_record_id, 'sales_revision': result['sales_revision'], 'actor': name, 'at': now()})
                row.source = dumps(source)
                audit(session, row, name, 'sales_correct', before)
            try:
                if result['counts'].get('ready'):
                    from app.sales_registry_sync import sync_material_changes
                    sync_material_changes(session, name, ['links'])
                session.commit()
            except IntegrityError:
                raise HTTPException(409, '更正产生重复关系或有并发更改，本批次未保存，请重新预览。')
            return {'updated': result['counts'].get('ready', 0), 'skipped': result['counts'].get('unchanged', 0)}
