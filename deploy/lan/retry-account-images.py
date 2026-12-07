"""Explicit operator batch retry, preserving lineage and restart-safe request IDs."""
import json
import sys
import time
from collections import Counter
from pathlib import Path
from uuid import UUID, uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.authorization import principal
from app.database import UserAccount, ImageJob, database_url, make_engine
from app.image_configurations import ImageConfigStore
from app.image_retry import retry_job


def main():
    username, operation, output_path = sys.argv[1:4]
    output = Path(output_path)
    engine = make_engine(database_url())
    import os
    store = ImageConfigStore(engine, Path(os.environ['SKILL_FORGE_DATA_DIR']))
    report = json.loads(output.read_text(encoding='utf-8')) if output.is_file() else None

    def save():
        temporary = output.with_suffix('.tmp')
        temporary.write_text(json.dumps(report, ensure_ascii=True, indent=2), encoding='utf-8')
        temporary.replace(output)

    try:
        with Session(engine) as session:
            user = session.scalar(select(UserAccount).where(UserAccount.username == username))
            if not user or not user.is_active:
                raise RuntimeError('Account not found or inactive.')
            owner = user.id
            if report and (report['owner_id'] != owner or report['operation'] != operation):
                raise RuntimeError('Saved retry operation does not match account.')
            if report is None:
                jobs = list(session.scalars(select(ImageJob).where(
                    ImageJob.owner_id == owner, ImageJob.deleted_at.is_(None)).order_by(ImageJob.created_at)))
                superseded = {json.loads(job.execution_profile or '{}').get('retry_source_job_id') for job in jobs}
                candidates = [job for job in jobs if job.status == 'failed' and job.id not in superseded
                    and not json.loads(job.execution_profile or '{}').get('verification')]
                report = {'operation': operation, 'owner_id': owner, 'username': username,
                    'phase': 'submitting', 'initial_counts': dict(Counter(job.status for job in jobs)),
                    'superseded_failed_records': sum(job.status == 'failed' and job.id in superseded for job in jobs),
                    'items': [{'source_id': job.id, 'request_id': str(uuid5(UUID(operation), job.id))} for job in candidates]}
                save()
        token = principal.set({'id': owner})
        try:
            for item in report['items']:
                if item.get('job_id') or item.get('blocked'):
                    continue
                try:
                    result = retry_job(engine, store.directory, store, item['source_id'], item['request_id'], owner)
                    item.update(job_id=result.id, model=result.model_name, status=result.status)
                except HTTPException as error:
                    # The retry service's errors contain no credentials or provider response.
                    item.update(blocked=True, http_status=error.status_code, reason=str(error.detail))
                save()
        finally:
            principal.reset(token)
        report['phase'] = 'monitoring'
        save()
        while True:
            active = False
            with Session(engine) as session:
                for item in report['items']:
                    if not item.get('job_id'):
                        continue
                    job = session.get(ImageJob, item['job_id'])
                    if job is None:
                        item.update(status='missing')
                        continue
                    result = json.loads(job.execution_result or '{}')
                    diagnostic = json.loads(job.provider_diagnostic or '{}')
                    item.update(status=job.status, model=job.model_name, attempts=len(result.get('attempts', [])),
                        http_status=diagnostic.get('http_status'), error_type=diagnostic.get('error_type'),
                        has_output=any((store.directory / 'image-jobs' / job.id / ('result.' + suffix)).is_file()
                            for suffix in ('png', 'jpg', 'webp')))
                    active = active or job.status in ('queued', 'running')
            report['counts'] = dict(Counter(item.get('status', 'blocked') for item in report['items']))
            report['updated_at'] = time.time()
            report['phase'] = 'monitoring' if active else 'complete'
            save()
            if not active:
                break
            time.sleep(10)
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
