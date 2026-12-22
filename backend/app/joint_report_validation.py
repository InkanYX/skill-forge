"""Locate invalid report citations without guessing replacement evidence."""
import re
from copy import deepcopy


class ReportValidationError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        first = issues[0]
        super().__init__(f"报告校验失败：{first['path']}，{first['message']}（共 {len(issues)} 处）。")


class ReportEvidenceError(ReportValidationError):
    pass


def report_error(path, message, reference=None):
    raise ReportValidationError([{'path': path, 'message': message, 'reference': reference}])


def validate_percentage_scale(raw, number, unit, reference, path):
    """Growth ratios can exceed one; shares and unknown fields cannot assume it."""
    field = str(reference).rsplit('/', 1)[-1]
    field = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', field).lower()
    growth = bool(re.search(r'(?:^|_)(?:growth|yoy|mom)(?:_|$)|(?:^|_)change_rate$', field))
    explicit_percent = (isinstance(raw, str) and raw.strip().endswith(('%', '％'))
                        or bool(re.search(r'(?:^|_)(?:percent|percentage|pct)(?:_|$)', field)))
    valid_number = number is not None and number >= -1 and (growth or number <= 1)
    if unit != '%' or explicit_percent or raw is not None and not valid_number:
        report_error(path, '百分比换算与来源刻度不匹配；增长率可超过100%，已是百分数的来源不能再乘100。', reference)


def has_observation_number(text):
    """Time-window labels are metadata, not unreferenced measured quantities."""
    text = re.sub(r'(?<!\d)\d{4}(?:[-/]\d{1,2}(?:[-/]\d{1,2})?|年(?:\d{1,2}月(?:\d{1,2}日)?)?)', '', text)
    text = re.sub(r'(?:近|最近|过去|前|后)\s*\d+\s*(?:小时|天|日|周|个月|月|年)', '', text)
    text = re.sub(r'\b(?:last|past|recent)\s+\d+\s*(?:hours?|days?|weeks?|months?|years?)\b', '', text, flags=re.I)
    return bool(re.search(r'\d', text))


def normalize_report_shape(draft):
    """Accept omitted/null optional groups; reject wrong shapes with field paths."""
    if not isinstance(draft, dict): report_error('report', '报告应为JSON对象。')
    draft = deepcopy(draft)

    def objects(node, key, path):
        if node.get(key) is None: node[key] = []
        value = node[key]
        if not isinstance(value, list): report_error(f'{path}.{key}', '应为数组；没有数据时可省略或填空数组。')
        for index, item in enumerate(value):
            if not isinstance(item, dict): report_error(f'{path}.{key}[{index}]', '应为JSON对象。')
        return value

    def refs(node, key, path):
        if node.get(key) is None: node[key] = []
        if not isinstance(node[key], list): report_error(f'{path}.{key}', '引用集合必须为数组。')

    for key in ('sections', 'charts', 'products', 'voc', 'tables', 'highlights', 'scorecard'):
        objects(draft, key, 'report')
    if draft.get('limitations') is None: draft['limitations'] = []
    if not isinstance(draft['limitations'], list): report_error('report.limitations', '限制说明应为数组。')
    for key in ('summary', 'verdict'):
        if draft.get(key) is None: draft[key] = ''
    for key in ('sections', 'charts', 'products', 'voc', 'tables', 'highlights', 'scorecard'):
        for index, item in enumerate(draft[key]):
            path = f'report.{key}[{index}]'
            for field in ('title', 'body', 'name', 'unit', 'note', 'label', 'period', 'scope', 'reason', 'topic'):
                if field in item and item[field] is None: item[field] = ''
            for field in ('chapter', 'dimension'):
                if item.get(field) is not None and not isinstance(item[field], str):
                    report_error(f'{path}.{field}', '应为文本。')
            if key in ('sections', 'scorecard'): refs(item, 'refs', path)
            if key == 'sections' and 'brief' in item:
                from app.joint_report_insights import normalize_brief
                item['brief'] = normalize_brief(item, path)
            if key == 'voc':
                refs(item, 'positive_refs', path); refs(item, 'negative_refs', path)
            if key == 'products':
                if item.get('fields') is None: item['fields'] = {}
                if not isinstance(item['fields'], dict): report_error(path+'.fields', '商品字段引用应为对象。')
            if key == 'charts':
                for si, series in enumerate(objects(item, 'series', path)):
                    spath = f'{path}.series[{si}]'
                    objects(series, 'points', spath)
            if key == 'tables':
                columns = objects(item, 'columns', path)
                for ci, column in enumerate(columns):
                    for field in ('key', 'label'):
                        if not isinstance(column.get(field), str) or not column[field].strip():
                            report_error(f'{path}.columns[{ci}].{field}', '表格列需要非空文本。')
                for ri, row in enumerate(objects(item, 'rows', path)):
                    if row.get('cells') is None: row['cells'] = {}
                    if not isinstance(row['cells'], dict): report_error(f'{path}.rows[{ri}].cells', '单元格集合应为对象。')
                    for name, cell in row['cells'].items():
                        cpath = f'{path}.rows[{ri}].cells.{name}'
                        if cell is not None and not isinstance(cell, dict): report_error(cpath, '单元格需要来源引用，不能直接填数值。')
                        if isinstance(cell, dict):
                            # A null optional source cell is missing data, not a broken citation.
                            if set(cell) <= {'ref', 'refs', 'text', 'unit', 'scale'} and cell.get('ref') in (None, '') and not cell.get('text') and not cell.get('refs'):
                                row['cells'][name] = None
                            elif 'refs' in cell: refs(cell, 'refs', cpath)
    return draft


def validate_report_references(calls, draft):
    from app.joint_research import evidence_ref
    issues = []

    def check(value, path):
        try:
            evidence_ref(calls, value)
        except ValueError as exc:
            issues.append({'path': path, 'reference': value if isinstance(value, (str, int, float, bool, type(None))) else '[非文本引用]',
                           'message': str(exc)})

    def walk(node, path='report'):
        if isinstance(node, list):
            for index, item in enumerate(node): walk(item, f'{path}[{index}]')
        elif isinstance(node, dict):
            if re.fullmatch(r'report\.charts\[\d+\]\.series\[\d+\]\.points\[\d+\]', path):
                for key in ('ref', 'label_ref'):
                    if key not in node: check(None, f'{path}.{key}')
            for key, value in node.items():
                field = f'{path}.{key}'
                if key in ('ref', 'label_ref') or key in ('asin_ref', 'parent_ref', 'brand_ref', 'price_ref', 'sales_ref', 'revenue_ref', 'period_ref', 'scope_ref', 'date_ref') and value is not None:
                    check(value, field)
                elif key in ('refs', 'positive_refs', 'negative_refs'):
                    if not isinstance(value, list):
                        issues.append({'path': field, 'reference': '[非列表引用]', 'message': '引用集合必须为数组。'})
                    else:
                        for index, ref in enumerate(value): check(ref, f'{field}[{index}]')
                elif key == 'fields' and re.fullmatch(r'report\.products\[\d+\]', path):
                    if isinstance(value, dict):
                        for name, ref in value.items():
                            if name != 'asin' and ref in (None, ''): continue
                            check(ref, f'{field}.{name}')
                else: walk(value, field)

    walk(draft)
    if issues: raise ReportEvidenceError(issues[:100])
