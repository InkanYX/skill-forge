"""Resolve a picture slot to its newest successful, non-deleted edit."""
from sqlalchemy import select

from app.database import ImageJob
import json


def project_images_with_edits(session, project):
    tree = select(ImageJob.id).where(ImageJob.task_id == project.id,
        ImageJob.owner_id == project.owner_id).cte('project_image_tree', recursive=True)
    tree = tree.union(select(ImageJob.id).join(tree, ImageJob.parent_job_id == tree.c.id)
        .where(ImageJob.owner_id == project.owner_id))
    return list(session.scalars(select(ImageJob).where(ImageJob.id.in_(select(tree.c.id)))
        .order_by(ImageJob.created_at, ImageJob.task_index, ImageJob.id)))


def source_project_id(session, job):
    from app.database import CreationProject
    seen = set()
    while job and job.id not in seen:
        seen.add(job.id)
        project = session.get(CreationProject, job.task_id) if job.task_id else None
        if project and project.owner_id == job.owner_id:
            return project.id
        parent = session.get(ImageJob, job.parent_job_id) if job.parent_job_id else None
        if parent is None or parent.owner_id != job.owner_id:
            return None
        job = parent
    return None


def final_project_set(session, project, data):
    """Latest submitted plan, merging partial batches by their frozen shot IDs."""
    from app.image_batches import visible_batches
    batches = visible_batches(data.get('batches', []))
    if not batches:
        roots = [j for j in project_images_with_edits(session, project)
            if j.task_id == project.id and not j.deleted_at and not j.parent_job_id]
        return list(dict.fromkeys(latest_successful_image(session, j).id for j in roots))
    def document(batch):
        first = session.get(ImageJob, batch['job_ids'][0]) if batch.get('job_ids') else None
        return (json.loads(first.execution_profile or '{}').get('source_documents') or {}).get('brief') if first else None
    from app.database import CreationDocument
    # An incomplete new plan must not replace the previously completed set.
    for brief_id in dict.fromkeys(document(b) for b in reversed(batches)):
        slots = {}
        matching = [b for b in batches if document(b) == brief_id]
        # Legacy versions lack a frozen-plan identity; do not merge distinct
        # historical versions just because both identities are missing.
        if brief_id is None: matching = matching[-1:]
        for batch in matching:
            for index, identifier in enumerate(batch['job_ids']):
                job = session.get(ImageJob, identifier)
                if not job or job.owner_id != project.owner_id or job.deleted_at: continue
                shot_ids = batch.get('shot_ids') or []
                key = shot_ids[index] if index < len(shot_ids) else str(index)
                final = latest_successful_image(session, job)
                if final.status == 'succeeded': slots[key] = final.id
        doc = session.get(CreationDocument, brief_id) if brief_id else None
        order = [s['id'] for s in json.loads(doc.content).get('shots', [])] if doc and doc.project_id == project.id else []
        if order and not all(key in slots for key in order): continue
        keys = [key for key in order if key in slots] + [key for key in slots if key not in order]
        if keys: return list(dict.fromkeys(slots[key] for key in keys))
    return []


def latest_successful_image(session, job):
    # A selected historical edit still belongs to the same original picture slot.
    root, seen = job, set()
    while root.parent_job_id and root.id not in seen:
        seen.add(root.id)
        parent = session.get(ImageJob, root.parent_job_id)
        if parent is None or parent.owner_id != job.owner_id:
            break
        root = parent
    tree = select(ImageJob.id).where(ImageJob.id == root.id).cte('final_image_tree', recursive=True)
    tree = tree.union(select(ImageJob.id).join(tree, ImageJob.parent_job_id == tree.c.id)
        .where(ImageJob.owner_id == job.owner_id))
    latest = session.scalar(select(ImageJob).where(ImageJob.id.in_(select(tree.c.id)),
        ImageJob.owner_id == job.owner_id, ImageJob.deleted_at.is_(None),
        ImageJob.status == 'succeeded').order_by(ImageJob.created_at.desc(), ImageJob.id.desc()).limit(1))
    return latest or job
