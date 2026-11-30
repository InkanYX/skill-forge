"""Sequential prompt writing with durable, input-bound partial results."""
import hashlib
import json
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import CreationExecution
from app.image_jobs import now
from app.image_provider import GenerationError

PROMPT_CALL_TIMEOUT = 600


def run_prompt_sequence(store, execution_id, project_id, payload, generate):
    # Conversation status messages change on retry; user requirements and drafts do not.
    inputs = {key: value for key, value in payload.items() if key not in ('conversation', 'source_documents')}
    inputs['user_conversation'] = []
    for item in payload.get('conversation', []):
        if item.get('role') != 'user' or item.get('content') in (
                payload.get('instruction'), '开始本阶段分析与编写'):
            continue
        message = {'stage': item.get('stage'), 'content': item.get('content')}
        if message not in inputs['user_conversation']:
            inputs['user_conversation'].append(message)
    fingerprint = hashlib.sha256(json.dumps({'version': 1, 'input': inputs}, sort_keys=True,
                                           ensure_ascii=False).encode()).hexdigest()
    root = store.directory / 'creation-projects' / project_id / 'executions'
    directory = root / execution_id
    directory.mkdir(parents=True, exist_ok=True)
    checkpoint_path = directory / 'prompt-checkpoint.json'
    shots = payload['previous']['brief']['shots']
    completed = []
    with Session(store.engine) as session:
        previous = session.scalars(select(CreationExecution).where(
            CreationExecution.project_id == project_id, CreationExecution.stage == 'prompts',
            CreationExecution.id != execution_id
        ).order_by(CreationExecution.created_at.desc()).limit(1))
        for row in previous:
            if row.status not in ('failed', 'unknown'):
                break
            path = root / row.id / 'prompt-checkpoint.json'
            try:
                saved = json.loads(path.read_text(encoding='utf-8'))
                if saved['fingerprint'] != fingerprint:
                    continue
                candidate = saved['completed']
                from app.creation_projects import Prompts
                Prompts.model_validate({'prompts': [item['prompt'] for item in candidate]})
                if [item['shot_id'] for item in candidate] != [shot['id'] for shot in shots[:len(candidate)]]:
                    continue
                completed = candidate
                break
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def progress(status, current=None):
        checkpoint_path.write_text(json.dumps({'fingerprint': fingerprint, 'completed': completed},
                                             ensure_ascii=False), encoding='utf-8')
        with Session(store.engine) as session, session.begin():
            row = session.get(CreationExecution, execution_id)
            output = json.loads(row.output)
            output['prompt_progress'] = {'status': status, 'completed': len(completed), 'total': len(shots),
                'current': current['id'] if current else '', 'current_name': current.get('name', '') if current else '',
                'timeout_seconds': PROMPT_CALL_TIMEOUT, 'reused': reused}
            row.output, row.updated_at = json.dumps(output, ensure_ascii=False), now()
            row.lease_until = time.time() + 3600

    reused = len(completed)
    progress('running')
    for index, shot in enumerate(shots):
        if index < len(completed):
            continue
        progress('running', shot)
        try:
            content, trace = generate(shot, index, lambda: progress('running', shot))
            entries = content['prompts']
            if len(entries) != 1 or entries[0]['shot_id'] != shot['id']:
                raise GenerationError('模型未返回当前图片的唯一提示词。')
            completed.append({'shot_id': shot['id'], 'prompt': entries[0], 'trace': trace})
            progress('running')
        except Exception as error:
            progress('failed', shot)
            detail = getattr(error, 'message', '请检查运行日志后重试。')
            raise GenerationError(f'第 {index + 1}/{len(shots)} 张「{shot.get("name", shot["id"])}」提示词生成失败；'
                f'已保留 {len(completed)} 张，输入未改变时重新编写会接着完成。{detail}') from error

    result = {'prompts': [entry['prompt'] for entry in completed]}
    (directory / 'planning-response.txt').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    trace = {'planning_method': 'sequential', 'model': payload['profile']['model'],
             'shots': [{'shot_id': entry['shot_id'], **entry['trace']} for entry in completed],
             'files': [], 'materials': [], 'used_skills': []}
    for entry in completed:
        for key in ('files', 'materials', 'used_skills'):
            for value in entry['trace'].get(key, []):
                if value not in trace[key]:
                    trace[key].append(value)
    progress('completed')
    return result, trace
