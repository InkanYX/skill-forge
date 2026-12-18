"""Turn user-uploaded artwork into durable, reference-based color variants."""
import hashlib
import io
import json
import shutil
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from app.creation_materials import inspect_material, material_path
from app.creation_projects import LOCK, load_project, material_view, project_view, save_document, touch
from app.creation_skills import snapshot_for
from app.database import CreationExecution, CreationMaterial, CreationProject
from app.image_jobs import now
from app.image_provider import MAX_IMAGE
from app.project_recolor import recolor_prompt

MAX_SOURCES = 16
MAX_TOTAL = 300 * 1024 * 1024


def build_upload_recolor_router(store):
    router = APIRouter()

    @router.post('/creation-projects/recolor-upload', status_code=202)
    def upload_recolor(request: Request,
        request_id: Annotated[UUID, Form()],
        title: Annotated[str, Form(min_length=1, max_length=120)],
        color_name: Annotated[str, Form(min_length=1, max_length=120)],
        change_parts: Annotated[str, Form(min_length=1, max_length=2000)],
        preserve_parts: Annotated[str, Form(min_length=1, max_length=2000)],
        image_model: Annotated[str, Form(max_length=200)],
        images: Annotated[list[UploadFile], File()],
        file: Annotated[UploadFile, File()]):
        if store.engine is None:
            raise HTTPException(503, '请先配置数据库。')
        title, color_name, change_parts, preserve_parts = [v.strip() for v in (title, color_name, change_parts, preserve_parts)]
        if not all((title, color_name, change_parts, preserve_parts)):
            raise HTTPException(422, '请填写方案名称、颜色名称、改色部件和保留范围。')
        if not 1 <= len(images) <= MAX_SOURCES:
            raise HTTPException(422, '请上传1至16张待换色底图。')
        uploads = []
        total = 0
        for item in [*images, file]:
            raw, mime, _ = inspect_material(item.file.read(MAX_IMAGE + 1), item.filename or '')
            if not mime.startswith('image/'):
                raise HTTPException(422, '待换色底图和目标颜色参考均需为 PNG、JPEG 或 WebP 图片。')
            total += len(raw)
            if total > MAX_TOTAL:
                raise HTTPException(422, '待换色底图与颜色参考合计不能超过300MB。')
            with Image.open(io.BytesIO(raw)) as image:
                oriented = ImageOps.exif_transpose(image)
                size = f'{oriented.width}x{oriented.height}'
            # Keep original bytes and filenames; dimensions follow displayed EXIF orientation.
            name = Path((item.filename or 'image').replace('\\', '/')).name[:200]
            uploads.append((name, raw, mime, size, hashlib.sha256(raw).hexdigest()))
        fingerprint = hashlib.sha256(json.dumps([
            'uploaded-artwork', title, color_name, change_parts, preserve_parts, image_model,
            [(item[0], item[4]) for item in uploads]], ensure_ascii=False).encode()).hexdigest()
        target_id = None
        try:
            with LOCK, Session(store.engine) as session, session.begin():
                existing = session.get(CreationExecution, str(request_id))
                if existing:
                    target, data = load_project(session, existing.project_id, request.state.image_owner)
                    if (data.get('recolor_source') or {}).get('fingerprint') != fingerprint:
                        raise HTTPException(409, '提交标识已使用，请刷新并核对已有换色任务。')
                    return project_view(session, target)
                current = store.get(request.state.image_owner)
                model = image_model or (current or {}).get('image_model_name')
                if not current or not current.get('has_api_key') or model not in current['model_names']:
                    raise HTTPException(409, '请先在个人模型配置中保存可用的图片模型。')
                options = current.get('model_settings', {}).get(model, {})
                capabilities = options.get('capabilities', {})
                edit = capabilities.get('edit')
                if not isinstance(edit, dict) or edit.get('state') != 'supported':
                    raise HTTPException(409, '请先在模型配置中测试并确认所选模型的图片编辑能力。')
                profile = store.snapshot(request.state.image_owner, current['id'])
                profile.update(model=model, parameters=options.get('request_parameters', {}), capabilities=capabilities)
                planner = current.get('planning_model_name') or ''
                if current.get('auto_review'):
                    profile.update(review_model=planner, review_parameters=current.get('model_settings', {}).get(planner, {}).get('vision_parameters', {}))
                goal = '上传图片换色：' + color_name + '；只改指定部件颜色，保持原图构图、文字、结构与尺寸。'
                skill = {'mode': 'auto', 'skills': [], 'allow_auto': True}
                snapshot = snapshot_for(store.engine, store.directory, request.state.image_owner, goal, skill)
                target_id = str(uuid4())
                target = CreationProject(id=target_id, title=title, kind='legacy', owner_id=request.state.image_owner,
                    revision=1, content='{}', created_at=now(), updated_at=now())
                session.add(target)
                materials = []
                for index, (name, raw, mime, size, digest) in enumerate(uploads):
                    identifier = str(uuid4())
                    path = material_path(store.directory, target_id, identifier)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
                    material = CreationMaterial(id=identifier, project_id=target_id,
                        name=name if index < len(images) else '目标颜色参考 · ' + color_name,
                        kind='排版参考' if index < len(images) else '产品实拍',
                        media_type=mime, size=len(raw), digest=digest, pages=1, created_at=now())
                    session.add(material)
                    materials.append(material)
                color_id = materials[-1].id
                shots, prompts = [], []
                for index, material in enumerate(materials[:-1]):
                    shot_id = 'upload-' + str(index + 1)
                    size = uploads[index][3]
                    refs = [material.id, color_id]
                    shots.append({'id': shot_id, 'name': material.name, 'size': size, 'copy': '',
                        'objective': '仅调整指定部件颜色', 'selling_point': '',
                        'content': '保留上传底图全部内容，只改变指定部件颜色。',
                        'layout': '完整继承上传底图的排版、文字和画布。', 'notes': '上传底图为实际编辑输入，颜色实拍只提供颜色依据。',
                        'reference_ids': refs, 'production': {
                            'product_identity': '保留底图产品结构与比例，只允许以下部件改色：' + change_parts,
                            'evidence': '上传底图保留为原件；目标颜色仅来自单独上传的产品实拍。',
                            'visual_proof': '保留原图全部视图和细节窗，对应部件统一改为目标颜色。',
                            'scene_and_props': '保持上传底图原有场景、道具、构图及光影关系。',
                            'layout_and_mobile': '保留原图文字、布局及像素尺寸，本次不重新适配画布。',
                            'acceptance': '逐处检查目标部件颜色一致，未指定内容、原图结构和文字均未改变。',
                            'reference_roles': [
                                {'material_id': material.id, 'role': 'style', 'usage': '实际待换色底图；保留全部构图、产品结构和文字。'},
                                {'material_id': color_id, 'role': 'material', 'usage': '仅提供指定部件的目标颜色，不复制结构和背景。'}]}})
                    prompts.append({'shot_id': shot_id, 'reference_ids': refs,
                        'prompt': recolor_prompt(change_parts, preserve_parts, color_name)
                            .replace('actual latest successful finished artwork', 'actual user-uploaded artwork')
                            + '\nRequired original pixel dimensions: ' + size})
                data = {'goal': goal, 'style': '', 'image_count': len(images), 'planning_model': planner,
                    'image_model': model, 'skill': skill, 'skill_snapshot': snapshot,
                    'active': {}, 'messages': [], 'batches': [], 'stage': 'images',
                    'recolor_source': {'mode': 'upload', 'source_material_ids': [m.id for m in materials[:-1]],
                        'color_material_id': color_id, 'color_name': color_name, 'change_parts': change_parts,
                        'preserve_parts': preserve_parts, 'fingerprint': fingerprint}}
                previous = {'analysis': {'facts': '以用户上传底图为产品结构与画面依据。',
                    'selling_points': '仅按用户指定部件换色，不新增卖点或文案。', 'questions': ''},
                    'brief': {'shots': shots}, 'prompts': {'prompts': prompts}}
                for stage, content in previous.items():
                    document = save_document(session, target, data, stage, content)
                    document.confirmed_at = now()
                touch(target, data)
                payload = {'settings': {k: data.get(k) for k in ('goal', 'style', 'image_count', 'planning_model', 'image_model', 'learning')},
                    'skill_snapshot': snapshot, 'profile': profile, 'previous': previous,
                    'source_documents': dict(data['active']), 'materials': [material_view(m) for m in materials],
                    'shot_ids': [s['id'] for s in shots], 'drawing_experience': {}}
                session.add(CreationExecution(id=str(request_id), project_id=target_id, stage='images', status='queued',
                    input=json.dumps(payload, ensure_ascii=False), output='{}', error='', created_at=now(), updated_at=now()))
                session.flush()
                return project_view(session, target)
        except BaseException:
            if target_id:
                folder = material_path(store.directory, target_id, str(uuid4())).parent.parent
                if folder.is_dir():
                    shutil.rmtree(folder)
            raise

    return router
