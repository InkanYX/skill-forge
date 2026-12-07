"""Concurrent planning tests never contact a model or research provider."""
import json
import threading
import time
from collections import Counter
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.creation_projects import CreationWorker, process_creation_one
from app.creation_scheduler import GLOBAL_PLANNING_LIMIT, eligible_creation_jobs, lock_creation_claims
from app.database import CreationProject, CreationExecution
from app.image_jobs import now
from app.image_provider import GenerationError
from test_image_scheduler import scheduler_store


def enqueue(store, owner, status='queued', project_id=None, expired=False):
    identifier = str(uuid4())
    with Session(store.engine) as session, session.begin():
        if project_id is None:
            project_id = str(uuid4())
            session.add(CreationProject(id=project_id, owner_id=owner, title='Test',
                content='{}', created_at=now(), updated_at=now()))
        session.add(CreationExecution(id=identifier, project_id=project_id, stage='prompts',
            status=status, input=json.dumps({'profile': {'id': 'test', 'revision': 'test'}}),
            created_at=now(), updated_at=now(), lease_until=time.time() + (-1 if expired else 3600)
            if status == 'running' else None))
    return identifier, project_id


def test_account_backlog_does_not_block_other_accounts_and_project_is_serial(scheduler_store):
    store = scheduler_store
    running, project = enqueue(store, 'alice', 'running')
    enqueue(store, 'alice', project_id=project)
    for _ in range(5): enqueue(store, 'alice')
    next_id, _ = enqueue(store, 'bob')
    with Session(store.engine) as session, session.begin():
        lock_creation_claims(session)
        eligible = session.scalars(eligible_creation_jobs(session)).all()
        assert [job.id for job in eligible] == [next_id]
    # A legacy/local account with no owner also has just one slot.
    enqueue(store, None, 'running')
    enqueue(store, None)
    with Session(store.engine) as session:
        assert [job.id for job in session.scalars(eligible_creation_jobs(session))] == [next_id]


def test_real_parallel_claims_enforce_four_global_one_per_owner_and_release(scheduler_store):
    store = scheduler_store
    for owner in ('alice', 'bob', 'charlie', 'dana', 'eve'):
        for _ in range(2): enqueue(store, owner)
    # Use the production claim and completion code with an in-memory fake service connection.
    store.get = lambda owner: {'revision': 'test'}
    store.key = lambda *args: 'unit-test-key'
    gate, full = threading.Event(), threading.Event()
    mutex = threading.Lock()
    active, peak, seen, errors = Counter(), Counter(), set(), []
    totals = {'active': 0, 'peak': 0}
    def planner(store, execution_id, project_id, payload, stage):
        with Session(store.engine) as session:
            owner = session.get(CreationProject, project_id).owner_id
        with mutex:
            active[owner] += 1
            peak[owner] = max(peak[owner], active[owner])
            totals['active'] += 1
            totals['peak'] = max(totals['peak'], totals['active'])
            if execution_id in seen: errors.append('duplicate claim')
            seen.add(execution_id)
            if totals['active'] == GLOBAL_PLANNING_LIMIT: full.set()
        try:
            if not gate.wait(15): raise RuntimeError('test timed out')
        finally:
            with mutex:
                active[owner] -= 1
                totals['active'] -= 1
        raise GenerationError('Mock failure releases the planning slot.')
    def work():
        try:
            process_creation_one(store, planner)
        except Exception as error:
            errors.append(type(error).__name__)
    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads: thread.start()
    try:
        assert full.wait(10)
        with Session(store.engine) as session:
            assert len(list(session.scalars(select(CreationExecution).where(CreationExecution.status == 'running')))) == 4
    finally:
        gate.set()
        for thread in threads: thread.join(15)
    while process_creation_one(store, planner): pass
    assert not errors
    assert totals['peak'] == 4 and all(value == 1 for value in peak.values())
    assert len(seen) == 10
    with Session(store.engine) as session:
        assert all(row.status == 'failed' for row in session.scalars(select(CreationExecution)))


def test_expired_planning_lease_releases_account_slot(scheduler_store):
    store = scheduler_store
    old, _ = enqueue(store, 'alice', 'running', expired=True)
    new, _ = enqueue(store, 'alice')
    store.get = lambda owner: None  # Fails cleanly before any provider request.
    assert process_creation_one(store)
    with Session(store.engine) as session:
        assert session.get(CreationExecution, old).status == 'unknown'
        assert session.get(CreationExecution, new).status == 'failed'


def test_creation_worker_starts_four_independent_consumers(monkeypatch):
    entered, release = threading.Barrier(5), threading.Event()
    def fake_process(store):
        entered.wait(timeout=10)
        release.wait(10)
        return False
    monkeypatch.setattr('app.creation_projects.process_creation_one', fake_process)
    worker = CreationWorker(SimpleNamespace())
    worker.start()
    try:
        entered.wait(timeout=10)
        assert len(worker.threads) == 4 and all(thread.is_alive() for thread in worker.threads)
    finally:
        worker.stop_event.set()
        release.set()
        worker.stop()
    assert all(not thread.is_alive() for thread in worker.threads)
