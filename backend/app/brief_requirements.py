"""Executable production cards for newly generated briefs; legacy briefs remain readable."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ReferenceRole(BaseModel):
    model_config = ConfigDict(extra='forbid')
    material_id: str = Field(min_length=1, max_length=80)
    role: Literal['product', 'structure', 'material', 'style']
    usage: str = Field(min_length=4, max_length=500)


class ProductionCard(BaseModel):
    model_config = ConfigDict(extra='forbid')
    product_identity: str = Field(min_length=12, max_length=1600, description='Protected visible shape, parts, proportions, color and occlusion; do not invent geometry')
    evidence: str = Field(min_length=12, max_length=1600, description='Product fact and copy sources, material IDs/pages, known versus unknown claims; no unsupported promises')
    visual_proof: str = Field(min_length=12, max_length=1600, description='How the main view and any supporting views visibly prove the buying benefit; explain if none needed')
    scene_and_props: str = Field(min_length=12, max_length=1600, description='Specific environment, time, activity and props/people boundaries; explain product-only or non-scene cases')
    layout_and_mobile: str = Field(min_length=12, max_length=1600, description='Text hierarchy, safe margins, copy-source relation, mobile reading and independent re-layout intent; listing main stays text-free')
    acceptance: str = Field(min_length=12, max_length=1600, description='Specific P0/P1 checks for identity, copy, evidence, readability and the principal rework direction')
    reference_roles: list[ReferenceRole] = Field(max_length=8)

    @field_validator('product_identity', 'evidence', 'visual_proof', 'scene_and_props', 'layout_and_mobile', 'acceptance')
    @classmethod
    def concrete_text(cls, value):
        if len(value.strip()) < 12 or value.strip().lower() in ('not applicable', 'to be confirmed'):
            raise ValueError('制作卡需填写具体执行说明；不适用项请说明原因和处理方式。')
        return value.strip()


CARD_INSTRUCTIONS = '''
图需交付采用 production_version=1，每张 shots 都必须提供完整 production 制作卡和 design；不能用填满字段代替可执行设计。
production.product_identity：本图必须保护的产品轮廓、部件、比例、颜色及遮挡；只写已知信息。
production.evidence：事实、卖点和逐字文案的来源，注明资料ID/页码或已确认分析；未知参数明确不用，不要求重复上传。
production.visual_proof：主视觉如何证明本张购买主题；辅助视图的内容、数量与作用。不需要辅助视图时写明原因，不强制所有图拼贴。
production.scene_and_props：具体环境、时段、活动及人物道具边界；非场景图说明背景处理。相邻图变化由本套内部决定，不读取其他方案。
production.layout_and_mobile：文字层级、安全边距、文案与证据对应、小屏可读及手机独立重排意图；Listing主图明确无新增文字图形。
production.acceptance：本张具体P0/P1检查点和主要返工方向，禁止用“高级、美观、符合规范”代替。
production.reference_roles：与本张 reference_ids 完全对应，每项 material_id、role(product/structure/material/style)、usage。风格参考不证明产品结构；PDF可列为evidence，不能作为生图reference_id。
画面内容、构图、design 与制作卡互相一致。缺少依据时明确省略相应宣称并给出可执行替代，不以增加无关限制凑字数。
'''


def validate_cards(content):
    if content.get('production_version') != 1:
        raise ValueError('缺少完整制作卡版本 production_version=1。')
    for shot in content['shots']:
        if not shot.get('production'):
            raise ValueError(f'{shot["name"]}：缺少完整逐张制作卡。')
        card = ProductionCard.model_validate(shot['production'])
        roles = [item.material_id for item in card.reference_roles]
        if len(roles) != len(set(roles)) or set(roles) != set(shot.get('reference_ids', [])):
            raise ValueError(f'{shot["name"]}：参考角色需与所选参考图逐一对应。')
        if card.reference_roles and all(item.role == 'style' for item in card.reference_roles):
            raise ValueError(f'{shot["name"]}：不能只传风格参考，请同时选择真实产品原件并标明产品角色。')
        if not shot.get('design'):
            raise ValueError(f'{shot["name"]}：需补全逐张构图、机位、空间、光线与文字设计。')
