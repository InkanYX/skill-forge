"""Shared scene-first policy for new planning and visual acceptance."""


def product_review_reference(reference, manifest):
    """A style anchor must not become product identity evidence during review."""
    refs = reference if isinstance(reference, list) else [reference] if reference is not None else []
    for index, content in enumerate(refs):
        role = manifest[index].get('role') if index < len(manifest) else None
        if role not in ('style', '风格参考', '排版参考'):
            return content
    return None


def product_review_references(reference, manifest):
    """Keep all identity/detail evidence, excluding style-only artwork."""
    refs = reference if isinstance(reference, list) else [reference] if reference is not None else []
    return [picture for index, picture in enumerate(refs)
            if index >= len(manifest) or manifest[index].get('role') not in ('style', '风格参考', '排版参考')]

MAIN_SCENE_RULES = '''商品套图首图默认制作有吸引力、符合产品真实用途的场景图；在产品保真、无文字、无人物的硬边界内，场景美感和第一眼吸引力是首要视觉目标。只在用户明确指定白底或其他背景时覆盖默认场景；历史白底方案不自动成为新策划默认。
允许符合用途且尺度合理的无品牌道具：车棚可停放无标识车辆，凉亭可布置户外家具、坐垫与绿植，宴会篷可布置桌椅和低矮花艺；按当前产品结构、尺寸和安装状态选择，不机械套用案例。道具从属于产品，保留主要轮廓、入口与关键结构，不改产品来容纳道具，不暗示包含物、容量或未经证实的性能；非包含物说明放在图外记录，不给首图加字。
首图 copy 为空，禁止任何可读文字、标题、参数、图标、徽章、水印、边框、人物、背景人群、剪影及人物倒影；不出现第三方品牌、可识别车标、车牌文字或角色形象。产品原有标识优先通过合理机位避开，不伪造或替换品牌，也不以无字为由擅改产品结构；无法兼顾时在图需明确冲突。
环境、光线和构图必须经过设计，不能只是产品换背景；不固定居中、三分之四机位或占比，不为首图预留标题区。通过可信空间、环境材质、光影和用途布置表达吸引力，避免杂乱堆物、空草坪配树篱、抠图感和夸张广角。'''

VISUAL_PLANNING_RULES = '''每张必须提交 visual_concept：buyer_feeling 写具体购买感受和表达理由；focal_point 写第一视觉焦点和后续动线；environment 写具体地点、地面/背景材质及有目的的布置（非场景图说明证据背景）；reference_policy 说明身份参考与风格参考的职责、是否改变实拍机位和背景；avoid 写本张最可能的审美失败及具体替代方案。不能用通用形容词填满字段，不增加产品事实。
产品实拍约束产品身份、材质与结构，不默认继承其摄影机位、构图占比、摄影棚或杂乱背景。新机位须有原件支持，无法确认的隐藏结构不编造。以买家能看懂的功能/空间作为取景依据；不要为完整展示把深色侧墙或顶面填满画面。不得同时要求单一机位看清几何上不可能同时可见的两端。
视觉策划：art_direction 先写买家应产生的感受、适配产品的具体环境及其选择理由、环境材质与布置、光影和修图质感、字体图形不变项、镜头与版式节奏。不能只写高级、沉浸、丰富等形容词。
每张先设计去掉文字也成立的画面，再安排信息；objective 写购买问题，content/production.visual_proof 写主画面及有价值的支撑证据。每张一个主要主题，可组合相关子卖点、真实特写、状态对照或使用动线，不靠卡片、图标和装饰重复充数。结构和尺寸图以清楚证据为先，不强制全部变场景图。
design 的 composition/camera/depth/lighting 写可执行的摄影决定和理由，避免把主体占比、正面机位、三层空间、非对称或右上标题当成通用模板；按任务交替使用环境全景、内部视角、近景、状态对照和步骤。文字跟随画面自然留白，必要条件清楚，附图/A+可选有辨识度且易读的字体，不能用艺术字代替构图。
notes/production.acceptance 写本张最容易失败的视觉点及具体返工方向，检查内容是否新增决策信息、相邻图是否重复机位和排版；无法从单图判断的整套节奏留给整套检查。
新套图优先先生成一张代表性场景图，必要时再选一张信息/结构图验证排版；用户认可后才把它记录为风格锚点，用实际成图作为样式参考扩展，产品原件仍锁定结构。不得把文字提案冒称已认可成图；用户明确选择整批生成时尊重其选择。视觉返工由用户明确触发，不自动增加付费调用。已确认提示词不静默重写，旧图需须先修订并重新确认。'''

VISUAL_REVIEW_RULES = '''视觉验收须在 requirements 项明确覆盖四个维度：场景美感与用途适配、构图焦点与空间层次、内容丰富度与证据价值、风格辨识度与排版质量；lighting 项检查商业摄影质感、材质与接触，不以出现风格关键词判定通过。
先判断去掉文字后画面是否仍成立；指出空洞背景替换、主体贴边、屋顶挤占使用空间、无意义道具、重复大标题或等大卡片等实际问题，给出机位、取景、光影、布局或证据视图的具体修正，不只说再高级一点。不要求每种图型都复杂或都有人物；无字图不因缺少标题判为失败。
生成完成、自动质检通过、用户认可分别记录。明显不满足已确认视觉目标时标 rework，无法判断标 uncertain；保留已付费原生图，不自动返工、重试或把它当作用户已认可的风格参考。单张不能证明全套差异。'''
