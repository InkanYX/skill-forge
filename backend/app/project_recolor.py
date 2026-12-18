"""Reference-based whole-set color variants; paid work starts only after submission."""
import hashlib
import json
import shutil
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.authorization import require_edit
from app.creation_materials import inspect_material, material_path
from app.creation_projects import LOCK, check_idle, clone_materials, load_project, material_view, project_view, save_document, touch
from app.database import CreationDocument, CreationExecution, CreationMaterial, CreationProject, ImageJob
from app.image_batches import visible_batches
from app.image_final_versions import latest_successful_image
from app.image_jobs import artifact, now
from app.image_provider import MAX_IMAGE


def source_batch(session, project, data, batch_id):
    batch = next((b for b in visible_batches(data.get('batches', [])) if b['execution_id'] == str(batch_id)), None)
    if not batch or not batch.get('job_ids'):
        raise HTTPException(422, '请选择已完成的套图版本。')
    # A complete set may have been submitted in several batches. Merge only the
    # selected version's frozen plan, never pictures from another plan/version.
    batches = visible_batches(data.get('batches', []))
    first = session.get(ImageJob, batch['job_ids'][0])
    brief_id = (json.loads(first.execution_profile or '{}').get('source_documents') or {}).get('brief') if first else None
    if brief_id:
        slots = {}
        for candidate in batches:
            head = session.get(ImageJob, candidate['job_ids'][0]) if candidate.get('job_ids') else None
            if not head or (json.loads(head.execution_profile or '{}').get('source_documents') or {}).get('brief') != brief_id:
                continue
            for shot, job_id in zip(candidate.get('shot_ids', []), candidate['job_ids']): slots[shot] = job_id
            if candidate['execution_id'] == batch['execution_id']: break
        doc = session.get(CreationDocument, brief_id)
        ordered = [s['id'] for s in json.loads(doc.content)['shots']] if doc and doc.project_id == project.id else []
        if slots and ordered:
            if set(slots) != set(ordered):
                raise HTTPException(409, '该方案还有未生成的图位，请先完成整套图。')
            batch = {**batch, 'shot_ids':ordered, 'job_ids':[slots[s] for s in ordered]}
    originals = [session.get(ImageJob, i) for i in batch['job_ids']]
    if any(not j or j.owner_id != project.owner_id or j.task_id != project.id or j.deleted_at or j.status != 'succeeded' for j in originals):
        raise HTTPException(409, '所选套图尚未完整生成或有图片已被删除，请先补齐。')
    return batch, originals, [latest_successful_image(session, j) for j in originals]


def recolor_prompt(parts, protected, label):
    return ('Edit only the color of the specified product parts in Image 1.\n'
        'REFERENCE ROLES: Image 1 is the actual latest successful finished artwork to edit. '
        'Image 2 is a real target-color product photograph, used ONLY for color on the specified parts. '
        'Remaining references are identity/structure evidence; their old colors must not override Image 2. '
        'Do not copy Image 2 background, composition, perspective, branding, geometry or accessories.\n'
        f'Color variant label (not text to render): {label}\nChange ONLY these parts: {parts}\n'
        f'Preserve these parts and objects: {protected}\n'
        'Use the actual color photograph, not the color label, for hue, undertone and saturation. '
        'Preserve the original material, texture, stitching, folds, highlights, shadows and reflections; '
        'lit surfaces stay lighter than shaded surfaces. Apply the same target color to every visible occurrence '
        'of the selected parts, including detail windows, installation steps, folded states and small product views. '
        'Do not tint text, dimension lines, logos, netting, hardware, props, vehicles or background unless explicitly selected. '
        'Keep the exact original composition, camera, proportions, product construction, contents, all visible copy, '
        'numbers, units, qualifications, typography and lighting. Do not add text to a text-free hero image. '
        'Do not redesign, stretch, crop, rotate, resize or replace the product. '
        'Only the requested part colors may change; all earlier accepted corrections remain. '
        'Output a complete PNG image with the same pixel dimensions as Image 1. '
        'Check color consistency and that no original-color fragments remain on targeted parts.')


def build_recolor_router(store):
    router = APIRouter()

    @router.get('/creation-projects/{project_id}/recolor-source')
    def preview(project_id: UUID, batch_id: UUID, request: Request):
        if store.engine is None: raise HTTPException(503, '请先配置数据库。')
        with Session(store.engine) as session:
            source, data = load_project(session, project_id, request.state.image_owner)
            batch, originals, jobs = source_batch(session, source, data, batch_id)
            return {'revision':source.revision,'batch_id':batch['execution_id'],'items':[
                {'id':j.id,'original_id':old.id,'name':j.shot_name,'size':j.size,
                 'image_url':f'/api/image-jobs/{j.id}/image','preview_url':f'/api/image-jobs/{j.id}/preview'}
                for old,j in zip(originals,jobs)]}

    @router.post('/creation-projects/{project_id}/recolor', status_code=202)
    def recolor(project_id: UUID, request: Request,
        revision: Annotated[int, Form(ge=1)], request_id: Annotated[UUID, Form()],
        batch_id: Annotated[UUID, Form()], title: Annotated[str, Form(min_length=1,max_length=120)],
        color_name: Annotated[str, Form(min_length=1,max_length=120)],
        change_parts: Annotated[str, Form(min_length=1,max_length=2000)],
        preserve_parts: Annotated[str, Form(min_length=1,max_length=2000)],
        image_model: Annotated[str, Form(max_length=200)],
        file: Annotated[UploadFile, File()]):
        if store.engine is None: raise HTTPException(503, '请先配置数据库。')
        title, color_name, change_parts, preserve_parts = [v.strip() for v in (title,color_name,change_parts,preserve_parts)]
        if not all((title,color_name,change_parts,preserve_parts)):
            raise HTTPException(422, '请填写方案名称、颜色名称、改色部件和保留范围。')
        raw, mime, pages = inspect_material(file.file.read(MAX_IMAGE+1),file.filename or '')
        if not mime.startswith('image/'): raise HTTPException(422, '颜色参考请上传产品实拍图片，不能使用 PDF。')
        fingerprint = hashlib.sha256(json.dumps([str(project_id),str(batch_id),title,color_name,change_parts,preserve_parts,image_model,
            hashlib.sha256(raw).hexdigest()],ensure_ascii=False).encode()).hexdigest()
        target_id = None
        try:
            with LOCK, Session(store.engine) as session, session.begin():
                existing=session.get(CreationExecution,str(request_id))
                if existing:
                    target,data=load_project(session,existing.project_id,request.state.image_owner)
                    if (data.get('recolor_source') or {}).get('fingerprint') != fingerprint:
                        raise HTTPException(409,'提交标识已使用，请刷新并核对已有换色任务。')
                    return project_view(session,target)
                source,data=load_project(session,project_id,request.state.image_owner,revision)
                require_edit(source);check_idle(session,source.id)
                batch,originals,jobs=source_batch(session,source,data,batch_id)
                current=store.get(request.state.image_owner)
                model=image_model or (current or {}).get('image_model_name')
                if not current or not current.get('has_api_key') or model not in current['model_names']:
                    raise HTTPException(409,'请先在个人模型配置中保存可用的图片模型。')
                profile=store.snapshot(request.state.image_owner,current['id'])
                options=current.get('model_settings',{}).get(model,{})
                capabilities=options.get('capabilities',{})
                edit=capabilities.get('edit')
                if not isinstance(edit,dict) or edit.get('state') != 'supported':
                    raise HTTPException(409,'请先在模型配置中测试并确认所选模型的图片编辑能力，再进行一键换色。')
                if any(json.loads(j.execution_profile or '{}').get('base_url') != profile['base_url'] for j in jobs):
                    raise HTTPException(409,'当前服务商与套图来源不同，请先确认并恢复原服务商连接。')
                profile.update(model=model,parameters=options.get('request_parameters',{}),capabilities=capabilities)
                if current.get('auto_review'):
                    planner=current.get('planning_model_name') or data['planning_model']
                    profile['review_model']=planner
                    profile['review_parameters']=current.get('model_settings',{}).get(planner,{}).get('vision_parameters',{})
                original=json.loads(originals[0].execution_profile or '{}')
                doc_ids=original.get('source_documents') or data.get('active',{})
                brief=session.get(CreationDocument,doc_ids.get('brief',''))
                prompts=session.get(CreationDocument,doc_ids.get('prompts',''))
                if not brief or not prompts or brief.project_id!=source.id or prompts.project_id!=source.id:
                    raise HTTPException(409,'来源版本缺少锁定的图需或提示词，不能安全制作换色套图。')
                shots={s['id']:s for s in json.loads(brief.content)['shots']}
                old_prompts={p['shot_id']:p for p in json.loads(prompts.content)['prompts']}
                shot_ids=batch.get('shot_ids') or list(old_prompts)
                if len(shot_ids)!=len(jobs) or len(set(shot_ids))!=len(shot_ids) or any(i not in shots or i not in old_prompts for i in shot_ids):
                    raise HTTPException(409,'来源版本图号映射不完整，请先修复来源方案。')
                if any(not artifact(store.directory,j.id,'result.png').is_file() for j in jobs):
                    raise HTTPException(409,'来源成图文件缺失，尚未提交换色任务。')
                target_id=str(uuid4())
                target=CreationProject(id=target_id,title=title,kind=source.kind,source_product_id=source.source_product_id,
                    owner_id=source.owner_id,revision=1,content='{}',created_at=now(),updated_at=now())
                session.add(target)
                mapping=clone_materials(session,store.directory,source.id,target.id)
                color_id=str(uuid4());path=material_path(store.directory,target.id,color_id)
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
                materials=list(session.scalars(select(CreationMaterial).where(CreationMaterial.project_id==target.id)))
                color=CreationMaterial(id=color_id,project_id=target.id,name='目标颜色参考 · '+color_name,
                    kind='产品实拍',media_type=mime,size=len(raw),digest=hashlib.sha256(raw).hexdigest(),pages=pages,created_at=now())
                session.add(color);materials.append(color)
                target_data=json.loads(json.dumps(data))
                for key in ('mobile_source','desktop_source','recolor_source','style_anchor'):
                    target_data.pop(key,None)
                target_data.update(active={},messages=[],batches=[],stage='images',image_count=len(jobs),image_model=model,
                    goal=data.get('goal','')+'\n制作颜色变体：'+color_name+'；只改色，不重新策划或重排版。',
                    recolor_source={'project_id':source.id,'batch_id':batch['execution_id'],'job_ids':[j.id for j in jobs],
                        'color_material_id':color_id,'color_name':color_name,'change_parts':change_parts,
                        'preserve_parts':preserve_parts,'fingerprint':fingerprint})
                new_shots,new_prompts=[],[]
                for shot_id,job in zip(shot_ids,jobs):
                    shot=json.loads(json.dumps(shots[shot_id]));ref_id=str(uuid4())
                    artwork=artifact(store.directory,job.id,'result.png').read_bytes()
                    _,art_mime,_=inspect_material(artwork,'result.png')
                    ref_path=material_path(store.directory,target.id,ref_id);ref_path.write_bytes(artwork)
                    material=CreationMaterial(id=ref_id,project_id=target.id,name=shot['name']+' · 最新成图',kind='排版参考',
                        media_type=art_mime,size=len(artwork),digest=hashlib.sha256(artwork).hexdigest(),pages=1,created_at=now())
                    session.add(material);materials.append(material)
                    old_refs=old_prompts[shot_id].get('reference_ids',[])
                    if len(old_refs)>6 or any(r not in mapping for r in old_refs):
                        raise HTTPException(422,'来源每张最多保留6张原参考图，新增成图和颜色参考后合计不超过8张。')
                    refs=[ref_id,color_id,*[mapping[r] for r in old_refs]]
                    shot.update(size=job.size,reference_ids=refs,notes='只改色；以最新成图为编辑底图，目标颜色实拍只约束指定部件颜色。')
                    shot['production']=shot.get('production') or {
                        'evidence':'来源方案的已确认资料与最终成图；目标颜色来自本次上传实拍。',
                        'visual_proof':'保留原图的产品展示与细节证据，只改变指定部件颜色。',
                        'scene_and_props':'保留原图场景、道具与构图。',
                        'layout_and_mobile':'保持来源成图画布及排版，不重新适配尺寸。'}
                    shot['production'].update(product_identity='保留来源成图全部结构与比例，只允许 '+change_parts+' 按目标颜色参考改色。',
                            acceptance='检查所有视图及局部窗均改色一致，未指定部件、文字、场景与结构未改变。',
                            reference_roles=[{'material_id':ref_id,'role':'style','usage':'最新成图，保留构图及已有修正。'},
                                {'material_id':color_id,'role':'material','usage':'只读取指定部件目标颜色，不继承背景或结构。'},
                                *[{'material_id':mapping[r],'role':'structure','usage':'产品身份和结构依据，忽略旧配色。'} for r in old_refs]])
                    new_shots.append(shot)
                    new_prompts.append({'shot_id':shot_id,'reference_ids':refs,
                        'prompt':recolor_prompt(change_parts,preserve_parts,color_name)+'\nRequired original pixel dimensions: '+job.size})
                if len(materials)>50 or sum(m.size for m in materials)>300*1024*1024:
                    raise HTTPException(422,'换色资料超过50份或300MB，请减少来源资料后再试。')
                previous={'brief':{'shots':new_shots},'prompts':{'prompts':new_prompts}}
                analysis=session.get(CreationDocument,doc_ids.get('analysis',''))
                if analysis and analysis.project_id==source.id: previous['analysis']=json.loads(analysis.content)
                for stage in ('analysis','brief','prompts'):
                    if stage not in previous: continue
                    text=json.dumps(previous[stage],ensure_ascii=False)
                    for old,new in mapping.items(): text=text.replace(old,new)
                    previous[stage]=json.loads(text)
                    doc=save_document(session,target,target_data,stage,previous[stage]);doc.confirmed_at=now()
                target_data['stage']='images';touch(target,target_data)
                session.flush()
                payload={'settings':{k:target_data.get(k) for k in ('goal','style','image_count','planning_model','image_model','learning')},
                    'skill_snapshot':original.get('skill_workflow') or data.get('skill_snapshot'),
                    'profile':profile,'previous':previous,'source_documents':dict(target_data['active']),
                    'materials':[material_view(m) for m in materials],'shot_ids':shot_ids,'drawing_experience':{}}
                session.add(CreationExecution(id=str(request_id),project_id=target.id,stage='images',status='queued',
                    input=json.dumps(payload,ensure_ascii=False),output='{}',error='',created_at=now(),updated_at=now()))
                session.flush()
                return project_view(session,target)
        except BaseException:
            if target_id:
                folder=material_path(store.directory,target_id,str(uuid4())).parent.parent
                if folder.is_dir(): shutil.rmtree(folder)
            raise

    from app.upload_recolor import build_upload_recolor_router
    router.include_router(build_upload_recolor_router(store))
    return router
