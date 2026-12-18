"""Content planning with ordered priorities and bounded, owner-scoped comparisons."""

import json
import re
from difflib import SequenceMatcher
from fastapi import HTTPException
from sqlalchemy import select
from app.database import CreationProject, CreationDocument
from app.image_purpose import main_shot_ids
from app.image_workflows import single_image

LABELS={'optimize':'优化当前方案','replan':'重新策划一套','directed':'按指定方向策划'}
POLICIES={
    'optimize':'保留当前方案的图片数量、逐图 id、顺序与主题职责；优化卖点表达、证据展示、文案和构图，不重新分配每张图的主题。',
    'replan':'基于已确认产品事实重新策划。重新选择卖点组合、叙事主线、图序和证明方式；不是对旧方案逐图改写、换标题或换场景。',
    'directed':'基于已确认产品事实围绕本轮 direction 重新策划卖点组合、叙事顺序和展示方法；方向决定内容重点，不只是视觉风格。',
}
PLANNING_INSTRUCTIONS='''
brief 必须遵守 content_planning.mode_policy。本轮明确指令、已确认事实、图型规范、尺寸和用户明确指定的必选卖点优先。
history 仅含当前用户同产品的近期主题摘要，用来检查重复，不是产品事实或可照抄的模板。不得读取其他用户或其他产品的策划。
optimize 时保留 current_draft 的逐图 id、顺序和主题；如用户想换整套主题，应选择重新策划。
replan/directed 时不沿用旧方案逐图主题；从已确认卖点池重新取舍，变化应体现在卖点组合、图位、叙事顺序、受众使用问题和证据展示方式。
真实产品功能可以重复，必要的商品主图、指定尺寸、合规模块及用户指定内容必须保留，不为求不同编造参数、功能或无依据卖点。
不要机械重复“场景→覆盖→网纱→面料→调高→搭设→收纳→附件”的固定顺序。
template 若有明确的主图职责、数量、尺寸或必需模块需保留；其示例主题顺序不应阻止重新组织内容，除非本轮用户明确要求保留。
selling_point_order 是用户确认的有效卖点顺序：必须覆盖全部 P1，再覆盖 P2/P3，同级参考人工顺序。逐张 selling_point 标注实际展示的真实卖点 id；不能只在总结提及、否定或排除卖点来冒充覆盖。数量有限时将相关卖点合理合并展示，不能默默省略 P1，也不能只写遗漏理由。商品首图仍无文字，不得为了覆盖而破坏图型规范。
user_confirmed=true 优先于旧分析、旧图需、历史经验中的待核实标签或补证前禁用结论；用户确认的定性卖点必须采用，无需再索要原件。未提供的具体参数、等级、测试结果及绝对承诺仍不得编造。
replan/directed 时对照 history，避免相同卖点反复处在相同图位；改变主题组合、图序和证明方法，不能只换标题。优先展示尚未覆盖的有效卖点；P1 不能为了求不同而丢弃。optimize 保留主题，无需强求差异。
planning_summary 用中文说明本轮内容主线、优先级取舍、图序理由及与历史摘要相比的实际变化；不能声称不存在的差异。
若证据或图片数量限制了差异，应如实说明，不宣称不存在的变化。
'''


def history_for(session, project, limit=6):
    query = select(CreationDocument, CreationProject).join(CreationProject, CreationDocument.project_id == CreationProject.id).where(
        CreationDocument.stage == 'brief', CreationProject.owner_id == project.owner_id, CreationProject.deleted_at.is_(None))
    if project.source_product_id:
        query = query.where(CreationProject.source_product_id == project.source_product_id)
    else:
        query = query.where(CreationProject.id == project.id)
    rows = session.execute(query.order_by(CreationDocument.created_at.desc(), CreationDocument.version.desc()).limit(limit)).all()
    return [{'project_id': row.id, 'project_title': row.title, 'document_id': doc.id, 'version': doc.version,
        'shots': [{key: shot.get(key, '') for key in ('id', 'name', 'objective', 'selling_point')}
            for shot in json.loads(doc.content).get('shots', [])]} for doc, row in rows]


def prepare_context(session, project, payload, mode, direction):
    mode=mode or ('optimize' if payload['current_draft'] else 'replan')
    if mode=='optimize' and not payload['current_draft']:
        raise HTTPException(409,'还没有当前图需，请选择重新策划一套或按指定方向策划。')
    if mode=='directed' and not direction.strip():
        raise HTTPException(422,'请填写本次策划方向，例如庭院生活、结构细节或使用便利。')
    if mode!='directed' and direction.strip():
        raise HTTPException(422,'填写策划方向时请选择“按指定方向策划”。')
    priorities = {'P1': 0, 'P2': 1, 'P3': 2}
    points = (payload.get('previous', {}).get('analysis') or {}).get('ranked_selling_points') or []
    ordered = sorted((p for p in points if p['priority'] in priorities), key=lambda p: priorities[p['priority']])
    single = single_image(payload.get('settings', {}).get('skill'))
    context={'mode':mode,'label':('优化本张设计' if mode == 'optimize' else '策划本张商品图') if single else LABELS[mode],'direction':direction.strip(),
        'mode_policy': ('只围绕本张用途和用户重点卖点设计一张商品图，不要求覆盖全部P1，不读取其他策划。优化时保留本张ID。' if single else POLICIES[mode]),
        'selling_point_order': [{'id': p['id'], 'title': p['title'], 'priority': p['priority'],
            'user_confirmed': bool(p.get('user_confirmed'))} for p in ordered],
        'history':history_for(session, project) if mode != 'optimize' and not single else [],
        'history_policy':'仅比较当前用户同产品的近期主题摘要，不继承旧方案的事实、风格或整套布局。',
        'constraints':'保留确认的产品事实、SKU、必选卖点、图型职责及明确尺寸；主图保护不计为内容重复。'}
    payload['content_planning']=context
    if mode!='optimize':
        payload['current_draft']=None
        # Past conversations can contain instructions about obsolete image slots.
        payload['conversation']=[]
    return context


def matched_points(shot, points):
    text = shot.get('selling_point', '')
    if not isinstance(text, str): return set()
    return {p['id'] for p in points if re.search(r'(?<![A-Za-z0-9_-])' + re.escape(p['id']) + r'(?![A-Za-z0-9_-])', text)
        or p['title'] in text}


def require_priority_coverage(payload, result):
    """Enforce content coverage independently of design-card validation."""
    if single_image(payload.get('settings', {}).get('skill')):
        return
    points = (payload.get('content_planning') or {}).get('selling_point_order', [])
    shots = result.get('shots') or []
    covered = set().union(*(matched_points(s, points) for s in shots)) if shots else set()
    missing = [p for p in points if p['priority'] == 'P1' and p['id'] not in covered]
    if missing:
        raise HTTPException(422, '图需尚未覆盖核心卖点：' + '、'.join(f"{p['id']} {p['title']}" for p in missing)
            + '。请在实际画面中补齐并标注卖点 ID；图片数量有限时可合并相关卖点。用户已确认的卖点不再按待验证排除，不得编造具体参数。')


def same_theme(left, right):
    def theme(shot):
        return re.sub(r'[^\w]', '', shot.get('selling_point') or shot.get('objective') or shot.get('name', '')).lower()
    a, b = theme(left), theme(right)
    return bool(a and b and (a == b or SequenceMatcher(None, a, b).ratio() >= .8))


def review_plan(payload, result):
    context=payload.get('content_planning')
    if not context:return None
    current=result.get('shots',[])
    if context['mode']=='optimize':
        baseline=(payload.get('current_draft') or {}).get('shots',[])
        if [s['id'] for s in current]!=[s['id'] for s in baseline]:
            raise HTTPException(422,'优化当前方案需保留逐图编号和顺序；本次结果改变了图位，旧方案仍保留。请重新优化或选择重新策划。')
    protected=main_shot_ids(payload['settings'],result)
    points = context.get('selling_point_order', [])
    covered = set().union(*(matched_points(s, points) for s in current)) if current else set()
    missing = [] if single_image(payload.get('settings', {}).get('skill')) else [p for p in points if p['priority'] == 'P1' and p['id'] not in covered]
    warnings = ['未覆盖核心卖点：' + '、'.join(p['title'] for p in missing)] if missing else []
    unmapped = [i+1 for i, s in enumerate(current) if s['id'] not in protected and points and not matched_points(s, points)]
    if unmapped: warnings.append('第 ' + '、'.join(map(str, unmapped)) + ' 张未关联有效卖点，请核对卖点标识。')
    comparisons = []
    for history in context.get('history', []) if context['mode'] != 'optimize' else []:
        old = history['shots']
        old_protected = main_shot_ids(payload['settings'], {'shots': old})
        pairs = [(i, s, old[i]) for i, s in enumerate(current) if i < len(old) and s['id'] not in protected and old[i]['id'] not in old_protected]
        def similar(a, b):
            shared = matched_points(a, points) & matched_points(b, points)
            return bool(shared) or same_theme(a, b)
        same = [i+1 for i, s, prior in pairs if similar(s, prior)]
        reused = sum(any(similar(s, prior) for prior in old if prior['id'] not in old_protected) for s in current if s['id'] not in protected)
        comparisons.append({**{key: history[key] for key in ('project_id','project_title','document_id','version')},
            'same_slots': same, 'compared_slots': len(pairs), 'same_slot_ratio': len(same)/len(pairs) if pairs else 0, 'reused_theme_count': reused})
    if any(c['compared_slots'] and c['same_slot_ratio'] >= .6 for c in comparisons):
        warnings.append('多数可对照图位仍展示相同卖点；请检查图序与证明方式，必要时指定新的策划方向。')
    return {'mode':context['mode'],'label':context['label'],'direction':context['direction'],
        'history_count':len(comparisons),'protected_slots':[i+1 for i,s in enumerate(current) if s['id'] in protected],
        'summary':result.get('planning_summary',''),'comparisons':comparisons,'warnings':warnings,
        'priority_coverage': [{'id': p['id'], 'title': p['title'], 'priority': p['priority'], 'covered': p['id'] in covered} for p in points],
        'isolated':False,
        'method':'依据卖点标识、标题与主题文字相似度检查；仅对照本人同产品近期图需，不代表视觉或语义质量验收。'}
