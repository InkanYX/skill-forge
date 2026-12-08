from uuid import uuid4

from sqlalchemy.orm import Session

from app.database import ImageJob
from app.image_final_versions import latest_successful_image
from test_image_jobs import setup, enqueue


def revision(session, parent, day, **overrides):
    values = {column.name: getattr(parent, column.name) for column in ImageJob.__table__.columns}
    values.update(id=str(uuid4()), request_id=str(uuid4()), parent_job_id=parent.id,
        task_id=str(uuid4()), created_at=f'2026-12-{day:02d}T00:00:00+00:00', status='succeeded')
    values.update(overrides)
    child = ImageJob(**values)
    session.add(child)
    session.flush()
    return child


def test_final_image_walks_branches_skips_failed_pending_deleted_and_other_owner(setup):
    original = enqueue(setup)
    with Session(setup[0]) as session, session.begin():
        root = session.get(ImageJob, original.id)
        root.status='succeeded'
        first=revision(session, root, 10)
        second=revision(session, first, 11)
        revision(session, second, 12, status='failed')
        revision(session, second, 13, status='running')
        revision(session, root, 14, deleted_at='2026-12-14')
        revision(session, root, 15, owner_id='different-account')
        assert latest_successful_image(session, root).id == second.id
        assert latest_successful_image(session, first).id == second.id
        # A later successful branch from the original is the latest final result.
        branch=revision(session, root, 16)
        assert latest_successful_image(session, first).id == branch.id

