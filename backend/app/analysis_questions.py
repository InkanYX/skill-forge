"""Product-scoped answers and a small, auditable analysis revision without file rereads."""
import copy
import hashlib
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.image_jobs import now


class QuestionAnswer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question_id: str = Field(min_length=1, max_length=64)
    answer: str = Field(max_length=4000)


def split_questions(text):
    text = (text or '').strip()
    if not text or text.rstrip('。.;；') in ('无', '无待确认问题', '暂无', '暂无待确认问题'):
        return []
    parts = re.split(r'(?m)^\s*(?:\d{1,2}\s*[.、．)）]|[-*]\s+)\s*', text)
    parts = [part.strip() for part in parts if part.strip()]
    if len(parts) == 1 and not re.search(r'(?m)^\s*\d+[.、．)）]', text):
        parts = [part.strip() for part in text.splitlines() if part.strip()]
    return [{'id': hashlib.sha256(question.encode()).hexdigest()[:32], 'question': question}
            for question in dict.fromkeys(parts)]


def question_view(data, document):
    if not document:
        return None
    current = split_questions(document['content'].get('questions', ''))
    saved = data.get('analysis_answers', {})
    items = [{**item, **{k: saved.get(item['id'], {}).get(k, default) for k, default in (
        ('answer', ''), ('status', 'unanswered'), ('explanation', ''), ('updated_at', None))}, 'active': True}
        for item in current]
    ids = {item['id'] for item in items}
    items.extend({**record, 'id': identifier, 'active': False} for identifier, record in saved.items()
                 if identifier not in ids and record.get('answer'))
    return {'document_id': document['id'], 'items': items}


def save_answers(data, document, answers):
    view = question_view(data, document)
    allowed = {item['id']: item for item in view['items']}
    if len({item.question_id for item in answers}) != len(answers):
        raise HTTPException(422, '同一问题不能重复提交。')
    if any(item.question_id not in allowed for item in answers):
        raise HTTPException(409, '待确认问题已更新，请刷新后回答。')
    saved = data.setdefault('analysis_answers', {})
    for item in answers:
        original = allowed[item.question_id]
        answer = item.answer.strip()
        if answer == original['answer']:
            continue
        if not original['active']:
            raise HTTPException(409, '此问题已归档；如需更正，请在本轮分析要求中说明。')
        saved[item.question_id] = {'question': original['question'], 'answer': answer,
            'status': 'draft' if answer else 'unanswered', 'updated_at': now(),
            'source_document_id': document['id']}


def pending_answers(data, document):
    items = question_view(data, document)['items']
    return [item for item in items if item['active'] and item['answer'].strip() and item['status'] == 'draft']


class PointUpdate(BaseModel):
    id: str
    title: str = Field(min_length=1, max_length=200)
    priority: Literal['P1', 'P2', 'P3', 'VERIFY']
    product_evidence: str = Field(max_length=2000)
    expression_limits: str = Field(max_length=1500)
    reason: str = Field(max_length=2000)
    confirmed_by_answer: bool = False


class Resolution(BaseModel):
    question_id: str
    resolved: bool
    explanation: str = Field(max_length=1200)


class AnswerResolution(BaseModel):
    facts: str = Field(min_length=1, max_length=24000)
    selling_points: str = Field(min_length=1, max_length=16000)
    points: list[PointUpdate] = Field(max_length=30)
    resolutions: list[Resolution] = Field(min_length=1, max_length=40)


def resolve_answers(store, payload):
    from app.analysis_pipeline import request_json, decode
    from app.creation_projects import Analysis
    base = payload['current_draft']
    answers = payload['question_answers']
    # The caller supplies these answers explicitly. Do not reopen product files,
    # invoke MCP, or allow the model to invent review counts and citations.
    context = {k: v for k, v in base.items() if k not in ('research_snapshot', 'question_answers')}
    message = request_json(store, payload,
        '根据用户逐条回答修订已有产品分析，用户本轮明确说明优先。保留无关的已知事实和卖点；不重新读取文件、不查询市场。'
        '区分用户明确确认的产品事实与“不知道/以后确认”等未决回答，不替用户猜测。'
        'points 必须逐项对应原候选 id，不能增删；仅对回答直接支持的卖点设 confirmed_by_answer=true，'
        '其他卖点保留原级别、证据和限制。撤销限制只限用户已明确解决的内容。'
        'resolutions 必须包含每个提交的问题 id；回答不足时 resolved=false 并给出具体尚缺什么。'
        '不要修改或编造评论、引用、数量与市场结论。只返回符合 schema 的 JSON。',
        {'product_analysis': context, 'user_answers': answers}, AnswerResolution)
    revised = AnswerResolution.model_validate(decode(message)).model_dump()
    points = {point['id']: point for point in base.get('ranked_selling_points') or []}
    ids = [point['id'] for point in revised['points']]
    resolution_ids = [item['question_id'] for item in revised['resolutions']]
    if len(ids) != len(set(ids)) or set(ids) != points.keys():
        raise ValueError('回答处理未完整对应原卖点。')
    if len(resolution_ids) != len(set(resolution_ids)) or set(resolution_ids) != {item['id'] for item in answers}:
        raise ValueError('回答处理遗漏或增加了问题。')
    result = copy.deepcopy(base)
    result.update(facts=revised['facts'], selling_points=revised['selling_points'])
    for update in revised['points']:
        point = next(p for p in result['ranked_selling_points'] if p['id'] == update['id'])
        confirmed = update.pop('confirmed_by_answer')
        if confirmed:
            point.update(update)
            point['user_confirmed'] = True
    resolved = {item['question_id'] for item in revised['resolutions'] if item['resolved']}
    result['questions'] = '\n\n'.join(f'{index+1}. {item["question"]}' for index, item in enumerate(
        item for item in split_questions(base.get('questions', '')) if item['id'] not in resolved))
    result['question_answers'] = [*base.get('question_answers', []),
        *[{**answer, **next(item for item in revised['resolutions'] if item['question_id'] == answer['id'])}
          for answer in answers]]
    Analysis.model_validate(result)
    return result, {'question_resolutions': revised['resolutions'], 'read_materials': False, 'mcp_queries': 0}
