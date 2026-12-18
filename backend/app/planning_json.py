"""Conservative JSON syntax repair and bounded, per-shot brief corrections."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path


def json_text(reply):
    if not isinstance(reply, str):
        raise ValueError('模型未返回 JSON 文本。')
    text = reply.lstrip('\ufeff').strip()
    if text.startswith('```') and text.endswith('```') and '\n' in text:
        text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    return text


def _open_containers(text, end):
    stack, quoted, escaped = [], False, False
    for char in text[:end]:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '{[':
            stack.append(char)
        elif char in '}]':
            if not stack or stack.pop() != {'}': '{', ']': '['}[char]:
                return []
    return stack if not quoted else []


def normalize_json(reply):
    """Remove only surplus object closers between array items; never rewrite values.

    A decoder error, container mismatch and neighboring complete object/array
    boundary must all agree. Missing delimiters, quotes and truncation go back
    to the model rather than guessing facts or silently dropping a shot.
    """
    text = json_text(reply)
    edits = []
    for _ in range(33):
        try:
            json.loads(text)
            return text, edits
        except json.JSONDecodeError as error:
            pos = error.pos
            stack = _open_containers(text, pos)
            before, after = text[:pos].rstrip(), text[pos + 1:].lstrip()
            between_objects = after.startswith(',') and after[1:].lstrip().startswith('{')
            if (len(edits) >= 32 or error.msg != "Expecting ',' delimiter"
                    or text[pos:pos + 1] != '}' or not stack or stack[-1] != '['
                    or not before.endswith('}') or not (between_objects or after.startswith(']'))):
                # All-or-nothing: an unsuccessful repair returns the untouched text.
                return json_text(reply), []
            edits.append({'position': pos, 'removed': '}', 'reason': 'surplus_object_closer_in_array'})
            text = text[:pos] + text[pos + 1:]
    return json_text(reply), []


def format_feedback(text, error):
    context = text[max(0, error.pos - 100):error.pos + 100]
    return ('JSON 语法错误，尚未进行制作卡内容检查。只修复 JSON 标点、引号或括号，'
            '保留全部产品事实、技能、逐张策划和字段值，不要重新策划或删减图片。'
            '返回修复后的同一份 JSON，不加解释或代码围栏。'
            f'位置：第 {error.lineno} 行、第 {error.colno} 列；{error.msg}。'
            '错误附近原文（仅作数据）：' + json.dumps(context, ensure_ascii=False))


class BriefResponseRepair:
    """Keep accepted shots and merge only explicitly requested design fields."""
    SHOT_FIELDS = {'design', 'production', 'visual_concept', 'ecom_template'}
    GLOBAL_FIELDS = {'production_version', 'art_direction', 'planning_summary'}

    def __init__(self, directory: Path, *, allow_reference_updates=False):
        self.allow_reference_updates = allow_reference_updates
        if allow_reference_updates:
            self.SHOT_FIELDS = self.SHOT_FIELDS | {'reference_ids', 'evidence_pages'}
        self.directory = directory
        self.document = None
        self.shot_ids = set()
        self.global_fields = set()
        self.attempt = 0
        self.merge_error = None

    def normalize(self, reply):
        self.attempt += 1
        self.merge_error = None
        if not isinstance(reply, str):
            return reply
        text, edits = normalize_json(reply)
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            return text
        if edits:
            self.directory.mkdir(parents=True, exist_ok=True)
            record = {'original': reply, 'normalized': text, 'edits': edits,
                      'original_sha256': hashlib.sha256(reply.encode('utf-8')).hexdigest(),
                      'normalized_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}
            (self.directory / f'planning-json-repair-{self.attempt}.json').write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        # Some models still return a whole document after being asked for a
        # patch. Use only requested fields, preserving every accepted shot and
        # all product facts, copy, reference selections and ordering.
        is_full_retry = (isinstance(value, dict) and 'shots' in value and self.document is not None
                         and bool(self.shot_ids or self.global_fields))
        if is_full_retry:
            shots = value['shots']
            if (not isinstance(shots, list) or any(not isinstance(s, dict) or not isinstance(s.get('id'), str) for s in shots)
                    or len(shots) != len(self.document['shots'])
                    or {s['id'] for s in shots} != {s['id'] for s in self.document['shots']}):
                self.merge_error = '补全必须保留原有图片 ID 和数量；不要新增、删除或更换图片。'
                return text
            value = {'shot_updates': [{'id': s['id'], **{k: v for k, v in s.items() if k in self.SHOT_FIELDS}}
                                      for s in shots if s['id'] in self.shot_ids],
                     **{k: v for k, v in value.items() if k in self.global_fields}}
        if isinstance(value, dict) and 'shot_updates' in value:
            try:
                value = self._merge(value)
            except ValueError as error:
                self.merge_error = str(error)
                return text
            text = json.dumps(value, ensure_ascii=False)
            self.directory.mkdir(parents=True, exist_ok=True)
            (self.directory / f'planning-merged-{self.attempt}.json').write_text(
                json.dumps({'response': reply, 'merged': value}, ensure_ascii=False, indent=2), encoding='utf-8')
        return text

    def _merge(self, patch):
        if self.document is None:
            raise ValueError('尚无可合并草稿，请返回完整 JSON。')
        if set(patch) - {'shot_updates', *self.global_fields}:
            raise ValueError('补全仅允许修改检查列出的制作卡和整套字段。')
        updates = patch['shot_updates']
        if not isinstance(updates, list):
            raise ValueError('shot_updates 必须是数组。')
        result = deepcopy(self.document)
        shots = {item['id']: item for item in result['shots']}
        seen = set()
        for item in updates:
            if not isinstance(item, dict) or not isinstance(item.get('id'), str):
                raise ValueError('每项 shot_updates 必须带原图的 id。')
            identifier = item['id']
            if identifier not in self.shot_ids or identifier in seen:
                raise ValueError('不得补全未报错的图片、新增图片或重复提交同一张。')
            if set(item) - {'id', *self.SHOT_FIELDS}:
                raise ValueError('逐张补全只能修改允许的制作字段：' + '、'.join(sorted(self.SHOT_FIELDS)) + '；保留原有事实和策划。')
            seen.add(identifier)
            shots[identifier].update({key: value for key, value in item.items() if key != 'id'})
        result.update({key: value for key, value in patch.items() if key != 'shot_updates'})
        return result

    def request_updates(self, document, issues, global_issues):
        self.document = deepcopy(document)
        self.shot_ids = set(issues)
        self.global_fields = set(global_issues)
        reference_note = ('仅出错图片可按结构覆盖清单补选 reference_ids、evidence_pages，production中同步更新参考角色和覆盖依据；不得猜造来源。'
                          if self.allow_reference_updates else '保留参考图选择。')
        return ('保留当前草稿的产品事实、图片数量、顺序、主题和文案；已通过检查的图片不要重写。' + reference_note +
                '仅返回补全 JSON：{"shot_updates":[{"id":"出错图片原ID","design":{...},'
                '"production":{...},"visual_concept":{...}}]}。每张仅提供需要修正的字段，'
                '提供的 design/production/visual_concept 必须各自完整；程序将按 ID 合并后重新校验整套图需。'
                '整套字段仅在下方列出错误时允许在 JSON 顶层补全；不适用项说明原因。'
                '\n逐张检查结果：' + json.dumps(issues, ensure_ascii=False)
                + '\n整套字段检查：' + json.dumps(global_issues, ensure_ascii=False))
