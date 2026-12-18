"""Apply a pinned skill before the paid image call; review the actual output."""
import hashlib
import json
import shutil
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from app.agent_review import REVIEW_INSTRUCTIONS, parse_review
from app.agent_tools import lint_prompt, unfilled_prompt_variables
from app.creation_skills import skill_context
from app.image_provider import GenerationError


FINAL_PROMPT_POLICY = (
    '当前处于生图执行阶段，以本次提交的最终提示词为画面要求的最高优先级。'
    '参考图的视觉观察、产品资料、历史图需和 Skill 只辅助补足未指定内容，不能推翻最终提示词明确指定的颜色、结构、道具、场景和构图。'
    '出现参考图与最终提示词冲突时，按最终提示词执行；冲突可作为提示记录，不得仅因此返回 needs_input、要求再次授权或阻止生图。'
    '仍须把实际参考图用于 edit，不得改为无参考重画；不要把提示词要求或视觉推测描述为已经证实的产品规格。'
)


class PreparedPrompt(BaseModel):
    status: Literal['ready', 'needs_input']
    prompt: str = Field(default='', max_length=32000)
    explanation: str = Field(default='', max_length=2000)


def identity_reference(store, profile, reference):
    identifier = profile.get('identity_reference_job_id')
    if not identifier:
        return reference
    path = store.directory / 'image-jobs' / str(UUID(identifier)) / 'reference.png'
    if not path.is_file():
        raise GenerationError('原始产品参考图文件缺失，未改用其他素材或重新绘制。')
    return path.read_bytes()


def read_cache(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def apply_rules(directory, snapshot, context, files, prompt, explanation):
    """Image-only models still receive the chosen skill; no text capability is assumed."""
    final = prompt + '\n\n本次适用的制作规范（用户明确要求优先，接口模型和参数由用户配置）：\n' + context + '\n\n' + FINAL_PROMPT_POLICY
    (directory / 'skill-workflow.json').write_text(json.dumps({'skill': snapshot, 'prompt': final,
        'input_prompt': prompt, 'files': files, 'planning_method': 'rules',
        'planning_note': explanation, 'prompt_priority': 'final_prompt_first',
        'text_model': ''}, ensure_ascii=False, indent=2), encoding='utf-8')
    return final


def accept_final_prompt(profile, directory: Path, prompt: str, reference) -> str:
    """Validate executable inputs only; never plan or rewrite a confirmed prompt."""
    if not prompt.strip():
        raise GenerationError('最终提示词为空，未提交生图。')
    references = reference if isinstance(reference, list) else [reference] if reference is not None else []
    if any(not isinstance(item, bytes) or not item for item in references):
        raise GenerationError('参考图内容缺失或格式无效，未提交生图。')
    placeholders = unfilled_prompt_variables(prompt)
    if placeholders:
        raise GenerationError('最终提示词仍有未填写内容：' + ', '.join(placeholders[:8]) + '；未提交生图。')
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'input-prompt.txt').write_text(prompt, encoding='utf-8')
    record = {'method': 'confirmed_prompt', 'prompt_priority': 'submitted_final_prompt',
              'prompt_sha256': hashlib.sha256(prompt.encode('utf-8')).hexdigest(),
              'reference_sha256s': [hashlib.sha256(item).hexdigest() for item in references],
              'planning_repeated': False, 'skill_refresh_deferred_to_planning': bool(
                  profile.get('skill_refresh_required') or profile.get('skill_update_after_confirmation'))}
    (directory / 'final-prompt-execution.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    return prompt


def prepare(store, owner, profile: dict, directory: Path, prompt: str, reference: bytes | list[bytes] | None) -> str:
    if profile.get('prepared_by_agent'):
        return accept_final_prompt(profile, directory, prompt, reference)
    # Lazy import keeps the image queue and agent tools on the same adapters.
    from app.agent_runtime import _chat, _vision, AgentError
    snapshot = profile['skill_workflow']
    from app.task_skill_configuration import POLICY_REVISION, CURRENT_SKILL_RULES
    if profile.get('skill_refresh_required') and not snapshot.get('workflow_selection'):
        prompt += '\n\n' + CURRENT_SKILL_RULES
    experiences = profile.get('drawing_experience', {}).get('direct', [])
    if experiences:
        prompt += '\n\n人工确认的产品作图经验（仅适用于本次用途，不是产品事实，不覆盖本轮明确要求）：\n' + '\n'.join(item['guidance'] for item in experiences)
    try:
        base_url, key, model = store.resolve_text(owner)
    except HTTPException as error:
        raise GenerationError(str(error.detail)) from None
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'input-prompt.txt').write_text(prompt, encoding='utf-8')
    connection = store.get(owner)
    unified = bool(connection and connection.get('unified_models'))
    if unified and not connection.get('planning_model_name') and connection.get('capabilities', {}).get('text', {}).get('state') != 'supported':
        context, files = skill_context(store.directory, snapshot)
        return apply_rules(directory, snapshot, context, files, prompt, '文字辅助尚未确认可用，直接应用制作规范；普通文字调用入口仍可使用和验证。')
    references = reference if isinstance(reference, list) else [reference] if reference is not None else []
    if any(not isinstance(item, bytes) or not item for item in references):
        raise GenerationError('参考图内容缺失或格式无效，未提交生图。')
    reference_hashes = [hashlib.sha256(item).hexdigest() for item in references]
    reference_hash = (reference_hashes[0] if len(reference_hashes) == 1 else
                      hashlib.sha256(json.dumps(reference_hashes).encode()).hexdigest() if reference_hashes else None)
    identity = identity_reference(store, profile, references[0] if references else None)
    identity_hash = hashlib.sha256(identity).hexdigest() if identity else None
    observations = ''
    vision_model = ''
    try:
        vision_url, vision_key, vision_model = store.resolve_vision(owner)
    except HTTPException:
        pass
    cache = store.directory / 'creation-cache' / hashlib.sha256(str(owner).encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    fingerprint = json.dumps([POLICY_REVISION, FINAL_PROMPT_POLICY, prompt, profile.get('conversation_context'), reference_hash, identity_hash, snapshot, base_url, model,
                              profile['id'], profile['revision'], vision_model, store.parameters(owner, 'text'), store.parameters(owner, 'vision')], sort_keys=True, ensure_ascii=False)
    cache_path = cache / f'{hashlib.sha256(fingerprint.encode()).hexdigest()}.json'
    context_cache = cache_path.with_suffix('.md')
    cached = read_cache(cache_path)
    if cached and (not context_cache.is_file() or not isinstance(cached.get('prompt'), str) or not 0 < len(cached['prompt']) <= 32000):
        cached = None
    if cached:
        document = cached
        final_prompt = document['prompt']
        shutil.copyfile(context_cache, directory / 'skill-context.md')
    else:
        try:
            if reference is not None and vision_model:
                analysis_key = json.dumps([reference_hash, identity_hash, vision_url, vision_model, profile['id'], profile['revision']])
                analysis_path = cache / f'reference-{hashlib.sha256(analysis_key.encode()).hexdigest()}.json'
                analyzed = read_cache(analysis_path)
                observations = analyzed.get('observations', '') if analyzed else ''
                if not observations:
                    try:
                        analyses = []
                        for index, picture in enumerate(references):
                            analysis = _vision(vision_url, vision_key, vision_model, picture,
                                f'当前为第 {index + 1}/{len(references)} 张参考图。分析待制作素材的可见结构、部件数量、颜色、连接关系与不能确认的细节。有产品身份参考图时优先核对，不能把错误生成的结构当成原产品事实。不要编造尺寸、认证或性能。',
                                reference=identity if identity_hash != reference_hashes[index] else None,
                                parameters=store.parameters(owner, 'vision'))
                            if not analysis.strip():
                                raise GenerationError(f'第 {index + 1} 张参考图分析未返回内容，未提交图片。')
                            analyses.append(f'参考图 {index + 1}：{analysis[:max(1, 12000 // len(references))]}')
                        observations = '\n'.join(analyses)
                    except AgentError as error:
                        if not unified: raise
                        from app.model_capabilities import evidence, save_evidence
                        save_evidence(store, owner, 'vision', vision_model, evidence(vision_model, False, error.diagnostic, error.message), profile['revision'])
                        observations = '无法自动分析参考图，仅使用用户确认的信息，图片仍作为实际编辑输入。'
                    else:
                        if not observations.strip(): raise GenerationError('参考图分析未返回内容，未提交图片。')
                        analysis_path.write_text(json.dumps({'observations': observations}, ensure_ascii=False), encoding='utf-8')
            instructions = (
                    '你按以下技能规范编写商品图片的完整提示词。只使用用户确认的事实；保留所有明确要求和准确文案。'
                    '用户明确要求改变的颜色、背景或部位以本轮要求为准，其余保留原产品特征。'
                    '只应用本次用途相关条款，不得把规范中的其它示例当成用户要求。不要求用户建目录或执行脚本。'
                    '有参考图时必须基于实际参考图编辑，不得无参考重画。用户选择的模型与请求参数优先；技能里的模型、质量、尺寸和格式仅作建议，不覆盖用户配置。'
                    '技能脚本不可执行，不得假装已经联网、验图或生成图片。'
                    '先根据任务选择适用技能，读取 SKILL.md，再按需读取相关文件。不要只阅读目录就声称使用了技能。'
                    '发现入口要求读取的必要文件不存在时停止，不得绕过必要步骤。'
                    '不要执行脚本，不要修改文件；生成操作将由网站在策划通过后执行。'
                    '完成文件读取和策划后，最终只返回 JSON：{"status":"ready|needs_input","prompt":"完整提示词","explanation":"需要补充时说明"}。'
                    '缺少必须确认的事实时用 needs_input；不要编造。')
            brief = {'requirements': prompt,
                    'final_prompt_authoritative': True,
                    'purpose': snapshot['purpose'], 'has_edit_reference': reference is not None,
                    'reference_count': len(references), 'reference_manifest': profile.get('reference_manifest', []),
                    'conversation': profile.get('conversation_context'),
                    'request_parameters': profile.get('parameters', {}),
                    'reference_observations': observations or '无自动视觉观察，不能推测图片中未确认的信息。'}
            from app.skill_agent import plan_with_skills
            reply, reading = plan_with_skills(store.engine, store.directory, directory, snapshot, instructions, brief,
                lambda messages, tools: _chat(base_url, key, model, messages, tools, timeout=300, parameters=store.parameters(owner, 'text')))
            if not isinstance(reply, str):
                raise GenerationError('技能策划未返回可识别的提示词，未提交图片。')
            (directory / 'planning-response.txt').write_text(reply, encoding='utf-8')
            text = reply.strip()
            if text.startswith('```') and text.endswith('```'):
                text = text.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
            prepared = PreparedPrompt.model_validate_json(text)
            if prepared.status != 'ready' or not prepared.prompt.strip():
                raise GenerationError(prepared.explanation or '需要补充制作资料，未提交图片。')
            final_prompt = prepared.prompt.strip()
        except AgentError as error:
            if unified:
                from app.model_capabilities import evidence, save_evidence
                save_evidence(store, owner, 'text', model, evidence(model, False, error.diagnostic, error.message), profile['revision'])
            raise GenerationError(error.message, diagnostic=error.diagnostic) from None
        except ValidationError:
            raise GenerationError('技能策划未返回有效的完整提示词，未提交图片。') from None
        route = 'local-edit' if reference is not None else snapshot['purpose'] if snapshot['purpose'] == 'main-image' else 'general'
        checks = lint_prompt(final_prompt, route)
        if any(item['severity'] == 'error' for item in checks):
            (directory / 'prompt-checks.json').write_text(json.dumps(checks, ensure_ascii=False), encoding='utf-8')
            raise GenerationError('提示词检查未通过：' + '；'.join(item['message'] for item in checks if item['severity'] == 'error'))
        document = {'skill': snapshot, 'prompt': final_prompt, 'input_prompt': prompt, **reading,
                    'prompt_priority': 'final_prompt_first',
                    'preparation_note': prepared.explanation,
                    'reference_sha256': reference_hash, 'reference_sha256s': reference_hashes, 'reference_observations': observations,
                    'text_model': model, 'prompt_checks': checks}
        shutil.copyfile(directory / 'skill-context.md', context_cache)
        cache_path.write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')
    (directory / 'skill-workflow.json').write_text(json.dumps({**document, 'reused_preparation': bool(cached)}, ensure_ascii=False, indent=2), encoding='utf-8')
    return final_prompt


def review(store, owner, directory: Path, requirements: str, prompt: str, reference: bytes | list[bytes] | None, profile=None) -> dict:
    from app.agent_runtime import _vision, AgentError
    try:
        if profile and profile.get('review_model'):
            url, key, model = profile['base_url'], store.key(profile['id'], profile['revision']), profile['review_model']
            if not key: raise HTTPException(409, '运行时密钥已失效。')
        else:
            url, key, model = store.resolve_vision(owner)
    except HTTPException:
        pending = {'status': 'uncertain', 'summary': '未配置视觉模型，待人工审核。', 'checks': [],
                   'method': 'manual_pending', 'compared_reference': False}
        (directory / 'automatic-review.json').write_text(json.dumps(pending, ensure_ascii=False, indent=2), encoding='utf-8')
        return pending
    try:
        image = (directory / 'preview.jpg') if (directory / 'preview.jpg').is_file() else directory / 'result.png'
        from app.image_workflows import selection_from_snapshot, review_rules
        workflow = selection_from_snapshot((profile or {}).get('skill_workflow'))
        revision = bool(profile and profile.get('revision_context'))
        require_visual = bool(profile and not revision and profile.get('visual_concept'))
        direction = profile.get('visual_style') if profile and not revision else None
        shot_design = profile.get('shot_design') if profile and not revision else None
        main_image = bool(profile and not revision and profile.get('shot_role') == 'main-image')
        style_review = ('\n本次确认的视觉规范：' + json.dumps(direction, ensure_ascii=False)
            + ('\n按主图职责检查适用的风格与构图。' if main_image else '\n逐项检查风格、构图、文字密度与可读性；单图不能证明整套构图有变化，标记该项需整套人工检查。')) if direction else ''
        if main_image and not workflow:
            style_review += '\n图型优先：本图是 Listing 商品套图主图，检查产品完整展示、结构保真、场景美感、用途适配、构图与光影；不得要求增加文案或套用附图/A+排版。文字、图标、徽章、水印、边框、人物（含倒影剪影）及第三方品牌应标记返工；用途适配、尺度合理且从属于产品的无品牌车辆、家具和陈设允许存在，不因非售卖道具本身判错，不暗示包含物。原有标识优先机位避开，不伪造品牌。背景对照已确认图需，不把新版默认场景强加给历史白底图或局部编辑。'
        if shot_design:
            style_review += '\n逐项对照本张已确认设计：' + json.dumps(shot_design, ensure_ascii=False) + '\n分别检查构图占比、景别机位、层次、光线、文字位置及风格辨识度；偏离时明确指出，不以提示词中出现风格名当作通过依据。不能从像素确认的项目标记 uncertain。'
        if profile and profile.get('reference_manifest'):
            evidence = profile.get('review_reference_manifest', [item for item in profile['reference_manifest'] if item.get('role') not in ('style', '风格参考', '排版参考')])
            style_review += '\n参考资料角色与用途（按所附产品参考图顺序）：' + json.dumps(evidence, ensure_ascii=False)
            style_review += '\n逐项对照全部相关原件检查柱数、梁柱连接、屋架、网帘与挂钩等实际可见结构。不得把生成的细节当作原件证据；被遮挡或原件无法证明的结构标uncertain，明显不符标rework，不得仅凭场景美观判通过。'
        if profile and profile.get('shot_production'):
            style_review += '\n本张已确认制作卡（结构保护、证据与验收点）：' + json.dumps(profile['shot_production'], ensure_ascii=False)
        if profile and profile.get('shot_template'):
            style_review += '\n本张已确认ecom模板与变体（优先于方案默认模板）：' + json.dumps(profile['shot_template'], ensure_ascii=False)
            style_review += ('\n如包含 reference_coverage，按其 feature 逐项对照实际图片中的可见轮廓、数量、连接位置和比例；'
                             '覆盖清单只表示策划选择，不代表已经核验通过。证据看不清时判 uncertain，'
                             '可见结构冲突判 rework，不凭文字说明宣告通过；omit项不能被生成成未经证实的细节窗。')
        if profile and not revision and profile.get('visual_concept'):
            style_review += '\n本张画面创意与具体审美风险：' + json.dumps(profile['visual_concept'], ensure_ascii=False) + '\n结合实际提示词检查焦点、场景布置和已确认的避错目标；给出具体可执行的返工方向。'
            style_review += ('\n返回JSON还必须提供 visual_checks 数组，逐项覆盖 scene（场景美感与用途）、composition（焦点和空间）、'
                'content（内容和证据价值）、style（风格与排版）。每项包含 item、status(passed/rework/uncertain)、detail。'
                'detail 写实际观察与具体修改建议，不以提示词出现关键词判为通过；不适用场景或文字时说明对应的背景/证据组织。')
        if workflow:
            style_review += '\n所选 Skill 的独立验收标准：' + review_rules(workflow)
            if main_image:
                style_review += '\n本张为商品套图首张，保持产品完整展示、无新增文案和图形。背景与机位按已确认的 ecom 模板方案验收。'
        instructions = ('按用户本次要求与实际编辑提示词检查修改是否完成、是否误改无关内容；本次要求高于旧图需和风格规范。'
            '不要以缺少精确尺寸或与旧版构图不同判为失败。只返回 JSON：'
            'checks 必须覆盖 structure、quantity、proportion、material、color、text、lighting、requirements 八项，不适用时说明。'
            '{"status":"passed|rework|uncertain","summary":"说明","checks":[{"item":"检查项","status":"passed|rework|uncertain","detail":"依据"}]}。') if revision else REVIEW_INSTRUCTIONS
        if workflow and not revision:
            from app.visual_quality import VISUAL_REVIEW_RULES
            instructions = instructions.removesuffix('\n' + VISUAL_REVIEW_RULES)
        raw = _vision(url, key, model, image.read_bytes(), instructions + '\n' + FINAL_PROMPT_POLICY
                      + '\n质检以实际提示词的明确要求为准；按要求改变的特征不算与参考图不一致的错误。'
                      + '\n用户制作要求：' + requirements + '\n实际提示词：' + prompt + style_review, reference=reference,
                      parameters=profile.get('review_parameters', {}) if profile and profile.get('review_model') else store.parameters(owner, 'vision'))
        result = {**parse_review(raw, require_visual=require_visual), 'method': 'vision', 'model': model,
                  'compared_reference': bool(reference),
                  'compared_reference_count': len(reference) if isinstance(reference, list) else 1 if reference else 0}
    except (AgentError, GenerationError, OSError) as error:
        raw = getattr(error, 'message', '质检执行失败，请人工检查已有原图。')
        result = {'status': 'uncertain', 'summary': raw, 'checks': [], 'method': 'vision',
                  'model': model, 'compared_reference': False}
    (directory / 'automatic-review.json').write_text(json.dumps({**result, 'raw_response': raw}, ensure_ascii=False, indent=2), encoding='utf-8')
    return result
