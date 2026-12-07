"""Short database admission locks keep planning limits consistent across workers."""
from sqlalchemy import false, func, or_, select, text, update

from app.database import CreationExecution, CreationProject

GLOBAL_PLANNING_LIMIT = 4
ACCOUNT_PLANNING_LIMIT = 1


def lock_creation_claims(session):
    dialect = session.get_bind().dialect.name
    if dialect == 'postgresql':
        session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': 0x53464352454154})
    elif dialect == 'sqlite':
        session.execute(update(CreationExecution).where(false()).values(updated_at=CreationExecution.updated_at))
    else:
        raise RuntimeError('Planning scheduling requires PostgreSQL or SQLite.')


def eligible_creation_jobs(session):
    running = dict(session.execute(select(CreationProject.owner_id, func.count())
        .join(CreationExecution, CreationExecution.project_id == CreationProject.id)
        .where(CreationExecution.status == 'running').group_by(CreationProject.owner_id)).all())
    if sum(running.values()) >= GLOBAL_PLANNING_LIMIT:
        return None
    busy_projects = select(CreationExecution.project_id).where(CreationExecution.status == 'running')
    conditions = [CreationExecution.status == 'queued', CreationExecution.project_id.not_in(busy_projects)]
    blocked = [owner for owner, count in running.items() if owner is not None and count >= ACCOUNT_PLANNING_LIMIT]
    if blocked:
        conditions.append(or_(CreationProject.owner_id.is_(None), CreationProject.owner_id.not_in(blocked)))
    if running.get(None, 0) >= ACCOUNT_PLANNING_LIMIT:
        conditions.append(CreationProject.owner_id.is_not(None))
    return (select(CreationExecution).join(CreationProject, CreationExecution.project_id == CreationProject.id)
        .where(*conditions).order_by(CreationExecution.created_at, CreationExecution.id))
