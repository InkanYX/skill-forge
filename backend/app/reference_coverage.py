"""Resolve model-selected visual evidence before a brief is confirmed.

The planner identifies visible parts from the materials it reads. This module
checks and applies those explicit selections; it does not infer parts from names.
"""
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


class CoverageSource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    material_id: str = Field(min_length=1, max_length=80)
    page: int | None = Field(default=None, ge=1, le=100)


class ReferenceCoverage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    feature: str = Field(min_length=2, max_length=160)
    kind: Literal['identity', 'structure', 'appearance']
    handling: Literal['depict', 'omit'] = 'depict'
    sources: list[CoverageSource] = Field(default_factory=list, max_length=8)
    note: str = Field(min_length=8, max_length=500)


def validate_coverage(shot, *, required=False):
    card = shot.get('production') or {}
    entries = [ReferenceCoverage.model_validate(item) for item in card.get('reference_coverage', [])]
    if not entries:
        if required:
            raise ValueError('缺少逐图参考覆盖清单 reference_coverage；请按可见整体和关键结构补选实际材料。')
        return
    if not any(item.kind == 'identity' and item.handling == 'depict' for item in entries):
        raise ValueError('参考覆盖清单必须包含实际展示范围的产品身份依据；局部图需注明所属部件及定位。')
    roles = {item['material_id']: item['role'] for item in card.get('reference_roles', [])}
    selected = set(shot.get('reference_ids', []))
    pages = {(item['material_id'], item['page']) for item in shot.get('evidence_pages', [])}
    for item in entries:
        if item.handling == 'omit':
            if item.kind == 'identity' or item.sources:
                raise ValueError('省略项不得用于产品身份，也不能同时声明引用依据。')
            continue
        if not item.sources:
            raise ValueError(f'{item.feature}：缺少实际结构依据；从已有资料补选，或明确不展示该局部，不得猜造。')
        for source in item.sources:
            if source.page is not None:
                if (source.material_id, source.page) not in pages:
                    raise ValueError(f'{item.feature}：说明书依据尚未加入本张实际证据页。')
            elif source.material_id not in selected or roles.get(source.material_id) == 'style':
                raise ValueError(f'{item.feature}：依据必须加入实际参考，风格图不能证明产品结构。')
            elif item.kind in ('identity', 'structure') and roles.get(source.material_id) not in ('product', 'structure'):
                raise ValueError(f'{item.feature}：产品身份和结构不能只用材质参考证明。')


def resolve_coverage(shot, materials):
    """Select explicitly cited core evidence first, then remaining non-style/style.

    Runs only while planning, never after prompt approval. A missing source or
    too much essential evidence is returned to the existing bounded repair loop.
    """
    from copy import deepcopy
    result = deepcopy(shot)
    card = result.get('production') or {}
    entries = [ReferenceCoverage.model_validate(item) for item in card.get('reference_coverage', [])]
    if not entries:
        return result
    catalog = {item['id']: item for item in materials}
    roles = {item['material_id']: item for item in card.get('reference_roles', [])}
    core, pages = [], []
    priority = {'identity': 0, 'structure': 1, 'appearance': 2}
    for item in sorted(entries, key=lambda entry: priority[entry.kind]):
        if item.handling != 'depict':
            continue
        for source in item.sources:
            material = catalog.get(source.material_id)
            if not material:
                raise ValueError(f'{item.feature}：引用材料不属于当前任务，请从已有实际资料中重选。')
            if material['media_type'].startswith('image/') and source.page is not None:
                # Material viewers report page=1 for standalone images too.
                # Persist canonical image references so subsequent validation
                # and generation never mistake them for PDF evidence pages.
                if source.page != 1:
                    raise ValueError(f'{item.feature}：图片 {material.get("name", source.material_id)} 不支持第{source.page}页；图片引用省略page，不能使用大于1的页码。')
                source.page = None
            if source.page is not None:
                if material['media_type'] != 'application/pdf' or source.page > material['pages']:
                    raise ValueError(f'{item.feature}：材料 {material.get("name", source.material_id)} 的第{source.page}页无效；仅PDF可使用页码，且不得超过实际{material["pages"]}页。')
                if not any(p['material_id'] == source.material_id and p['page'] == source.page for p in pages):
                    pages.append({'material_id': source.material_id, 'page': source.page, 'usage': (item.feature + '：' + item.note)[:500]})
            else:
                if not material['media_type'].startswith('image/'):
                    raise ValueError(f'{item.feature}：PDF依据必须指定实际页码。')
                if roles.get(source.material_id, {}).get('role') == 'style' or material.get('kind') in ('风格参考', '排版参考'):
                    raise ValueError(f'{item.feature}：风格参考不能用作产品身份或结构依据。')
                if source.material_id not in core:
                    core.append(source.material_id)
                role = 'product' if item.kind == 'identity' else 'structure' if item.kind == 'structure' else 'material'
                previous = roles.get(source.material_id)
                # A source used by both appearance and structure keeps its stronger role.
                if not previous or previous['role'] not in ('product', 'structure'):
                    roles[source.material_id] = {'material_id': source.material_id, 'role': role, 'usage': (item.feature + '：' + item.note)[:500]}
    if len(core) + len(pages) > 8 or len(pages) > 4:
        raise ValueError('必要结构依据超过8张或说明书超过4页；请聚焦当前画面，减少同时展示的局部，不得丢掉关键依据。')
    # Preserve user/planner selected non-style evidence ahead of optional style images.
    extras = sorted((ref for ref in result.get('reference_ids', []) if ref not in core),
                    key=lambda ref: roles.get(ref, {}).get('role') == 'style')
    for page in result.get('evidence_pages', []):
        if any(p['material_id'] == page['material_id'] and p['page'] == page['page'] for p in pages):
            continue
        if len(pages) < 4 and len(core) + len(pages) < 8:
            pages.append(page)
    selected = core + extras[:8 - len(core) - len(pages)]
    result['reference_ids'] = selected
    result['evidence_pages'] = pages
    card['reference_coverage'] = [item.model_dump(exclude_none=True) for item in entries]
    card['reference_roles'] = [roles.get(ref) or {'material_id': ref, 'role': 'product', 'usage': '核对产品原始外观及实际结构。'} for ref in selected]
    result['production'] = card
    validate_coverage(result, required=True)
    return result
