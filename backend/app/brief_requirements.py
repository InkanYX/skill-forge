"""Executable production cards for newly generated briefs; legacy briefs remain readable."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.reference_coverage import ReferenceCoverage, validate_coverage


class ReferenceRole(BaseModel):
    model_config = ConfigDict(extra='forbid')
    material_id: str = Field(min_length=1, max_length=80)
    role: Literal['product', 'structure', 'material', 'style']
    usage: str = Field(min_length=4, max_length=500)


class EvidencePage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    material_id: str = Field(min_length=1, max_length=80)
    page: int = Field(ge=1, le=100)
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
    reference_coverage: list[ReferenceCoverage] = Field(default_factory=list, max_length=16)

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
production.reference_roles：与本张 reference_ids 完全对应，每项 material_id、role(product/structure/material/style)、usage。风格参考不证明产品结构；PDF不能作为reference_id。
逐图参考必须覆盖画面中可见的产品身份与相关局部：整体场景使用整体产品原件，细节窗补充对应结构原件，不能仅靠纹理/局部图推演整件产品；不把所有上传图片机械塞入每一张。
production.reference_coverage：先实际查看已有图片/说明书，逐项列出本图可见且需要准确还原的整体轮廓、立柱与横梁、顶部及连接件、附属部件、材质颜色等（以实际产品为准，不套用凉亭结构）。每项 feature、kind(identity/structure/appearance)、handling(depict/omit)、sources[{material_id,page?}]、note。identity至少一项；整体图需完整产品依据，局部图注明部件所属及定位依据。structure逐项说明可见连接、数量、位置如何被原件证明，不把“整体结构”一句作为所有复杂细节的替代。
sources必须来自实际查看的产品原件，PDF写实际页码；普通图片省略page字段，查看工具返回的page=1不代表PDF页码。note说明参考中可见的具体证据。程序会按清单优先加入实际参考，不只停留在文字里。按画面需要选图，不固定3或4张；复杂产品可用5至8张。整体身份、关键结构、材质颜色优先于风格图，优先不同证据角度、去掉重复参考。不得依据文件名猜测内容，风格图不能证明结构。
有材料却没选入时直接从已有资料补选；仅当前确无依据时，可将非身份局部设handling=omit、sources=[]，并在note及构图中明确不展示/不放大该局部。不得借此省略产品应有的主体结构，不要求用户重复上传原件。必要证据超过8张时减少同一画面要展示的细节，不能为了塞风格图丢掉结构依据。
shots[].evidence_pages：涉及说明书安装位置、连接、顶部网片或挂钩等结构时，选择实际读过的PDF页，填写 material_id、page、usage；程序将该页渲染为图片，与本张参考图一起传入生图及质检。不涉及PDF结构依据时填空数组。图片参考与证据页合计最多8张，证据页最多4页，不得虚构页码。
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
        validate_coverage(shot)
        if not shot.get('design'):
            raise ValueError(f'{shot["name"]}：需补全逐张构图、机位、空间、光线与文字设计。')
