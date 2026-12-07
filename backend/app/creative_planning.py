"""Opt-in visual exploration, bound to this plan's approved facts and inputs."""
import hashlib
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing import Annotated

CreativeMode = Literal['precise', 'balanced', 'exploratory']
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2400)]
LABELS = {'precise': '精确执行', 'balanced': '平衡创意', 'exploratory': '大胆探索'}
POLICIES = {
    'precise': '严格落实用户指定构图、场景、机位和排版；仅补全未指定细节。没有明确要求的布局不要冒称用户已锁定。',
    'balanced': '锁定产品事实、展示目标、重点卖点、准确文案和交付尺寸。自主决定场景表达、机位、主体位置、排版与证据方式；不要机械复用示例布局。',
    'exploratory': '先探索三个有实质差异的视觉概念；选定后按该方向策划完整图需。差异体现于叙事、空间组织、证据表达和文字系统，不是只换颜色、风格名或背景。',
}
HARD_RULES = '产品SKU、结构、比例、真实颜色、事实与文案依据、用户确认文字、交付规格和图型边界必须准确；Listing主图（首图）默认漂亮的真实使用场景，无文字、无人、无第三方品牌，允许用途适配且尺度真实的从属道具；A+不混用无字主图限制。'
CREATIVE_INSTRUCTIONS = '''
创意测试版：creative_planning 是本轮策划授权。先区分硬性事实、用户明确指定项与可选设计方法。
产品保真、事实证据、准确文案与图型硬性要求始终遵守。用户明确指定的视觉要求必须落实；若有冲突，说明取舍，不能篡改事实。
Skill中的示例配色、机位、主体百分比、三层空间、非对称、细节窗、杂志排版及场景节奏是可选方法，不要求全部叠加。按购买问题选择最有效表达；结构证据可简洁，不为复杂而添加装饰。
冻结风格中的用户选择、品牌要求仍须遵守；signature描述作为所选风格的表达指导，不能把每个示例技巧当作每张必选布局。design最终仍需完整且具体。
creative_planning.locked 是用户指定必须保留的视觉条件；flexible 是允许自主设计的范围，均不得覆盖产品事实和图型规则。
探索自由只发生在图需确认之前；确认后，提示词完整执行已确认图需，不借创意重新设计。optimize仍保留当前图需的主题、ID及顺序。
explore=true时，只输出schema规定的三个视觉方向，不输出完整图需、提示词或图片。每个方向写清概念、场景、构图、文字系统、代表画面、整套节奏和取舍；明确代表画面是文字提案，未生成预览图。三个方向至少在构图和文字组织上存在实质区别，不读取其他方案。
explore=false时输出完整图需；若有selected_direction，沿用其设计逻辑，并落实本轮新增或修正的要求。用户最新明确要求与当前已确认产品资料优先；方向中的旧示例不作为产品事实。仅修改补充要求或策划方式无需重新探索。planning_summary说明如何沿用方向及落实修改；逐张notes区分必须保留与设计决定。制作卡不能因创意程度省略。
'''


class VisualDirection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r'^[a-zA-Z0-9_-]+$')]
    name: Text
    concept: Text
    scene: Text
    composition: Text
    typography: Text
    representative: Text
    rhythm: Text
    tradeoff: Text


class VisualDirections(BaseModel):
    model_config = ConfigDict(extra='forbid')
    directions: list[VisualDirection] = Field(min_length=3, max_length=3)

    @model_validator(mode='after')
    def different(self):
        for field in ('id', 'name', 'concept', 'composition', 'typography'):
            values = [''.join(getattr(item, field).lower().split()) for item in self.directions]
            if len(set(values)) != 3:
                raise ValueError(f'三个方向的 {field} 不应相同；请提出实质不同的设计。')
        return self


class CreativeContract(BaseModel):
    mode: CreativeMode
    locked: str = Field(default='', max_length=4000)
    flexible: str = Field(default='', max_length=4000)
    hard_rules: str = Field(default=HARD_RULES, max_length=2400)
    selected_direction: VisualDirection | None = None


def request_options(value):
    return {key: getattr(value, key) for key in ('creative_mode', 'creative_locked', 'creative_flexible',
                                                'explore_directions', 'creative_direction_id')}


def direction_context(data, materials):
    """Track factual/style changes, excluding drafts, credentials and per-round instructions."""
    source = {key: data.get(key) for key in ('goal', 'style', 'image_count', 'market', 'language', 'sku',
        'audience', 'selected_selling_points', 'visual_style_snapshot', 'learning', 'skill', 'template', 'case_reference')}
    source['analysis_id'] = data.get('active', {}).get('analysis')
    source['source_document_id'] = (data.get('source') or {}).get('document_id')
    source['materials'] = sorted(({key: item.get(key) for key in ('id', 'digest', 'kind')}
                                  for item in materials), key=lambda item: item['id'])
    return hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def prepare_creative(data, payload, value):
    if value.explore_directions and value.creative_mode != 'exploratory':
        raise HTTPException(422, '只有大胆探索模式可以生成视觉方向。')
    if value.creative_direction_id and (value.creative_mode != 'exploratory' or value.explore_directions):
        raise HTTPException(422, '请在大胆探索中选择方向后再生成图需。')
    creative = {'mode': value.creative_mode, 'label': LABELS[value.creative_mode],
        'policy': POLICIES[value.creative_mode], 'hard_rules': HARD_RULES,
        'locked': value.creative_locked.strip(), 'flexible': value.creative_flexible.strip(),
        'explore': value.explore_directions, 'selected_direction': None}
    fingerprint = direction_context(data, payload.get('materials', []))
    if value.creative_mode == 'exploratory' and not value.explore_directions:
        saved = data.get('creative_directions') or {}
        if not saved.get('directions'):
            raise HTTPException(409, '尚无视觉方向，请先探索三个方向。')
        selected_id = value.creative_direction_id or saved.get('selected_direction_id')
        selected = next((item for item in saved.get('directions', []) if item['id'] == selected_id), None)
        if selected is None:
            raise HTTPException(422, '请先选择一个视觉方向，再生成完整图需。')
        if not saved.get('confirmed_at') or saved.get('selected_direction_id') != selected_id:
            raise HTTPException(409, '请先点击“确认此方向”保存选择，再生成完整图需。')
        context = saved.get('confirmed_context') or saved.get('context_fingerprint')
        if context and context != fingerprint:
            raise HTTPException(409, '产品资料或风格已变化，请复核并确认沿用该方向；无需重新探索。')
        creative['selected_direction'] = VisualDirection.model_validate(selected).model_dump()
    payload['creative_planning'] = creative
    payload['creative_fingerprint'] = fingerprint
    payload['creative_request'] = request_options(value)
    data['creative_preferences'] = {**request_options(value), 'creative_direction_id':
        creative['selected_direction']['id'] if creative['selected_direction'] else '', 'brief_mode': payload['content_planning']['mode'],
        'planning_direction': payload['content_planning']['direction'], 'instruction': value.instruction}
    return creative
