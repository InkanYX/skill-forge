---
name: premium-listing-experimental
description: Experimental ecommerce Listing image planning and self-contained English prompts with faithful products and diverse compositions. Use only for the explicitly selected experimental Listing workflow; not Amazon A+.
metadata:
  version: "0.2.0"
  required_references:
    - references/listing-design.md
    - references/prompt-contract.md
---

# 商品套图实验版

这是稳定版之外的独立试验入口，只用于商品套图，不修改或搭配 A+。按网站当前阶段返回所需结构，已确认的产品资料、卖点优先级和用户明确要求是输入。

策划时完整读取 [逐张设计](references/listing-design.md)，写提示词和修图时完整读取 [提示词约定](references/prompt-contract.md)。不读取稳定版十段式、旧模板1或其他技能来补充默认限制。

产品身份、结构、数量、比例、颜色与准确文案是硬边界；产品参考控制这些事实，不自动锁定拍摄机位和背景。说明书的部件尺寸不可直接当作画面外露长度或整体尺寸。依据不足时避免无依据的特写，不用改款掩盖结构问题。

产品准确与广告美术同时成立。不要把“真实”解释成随手拍、“不夸大性能”解释成空场景、“保留产品”解释成复制实拍机位、平光和所有临时布置。参考里的工厂灯、杂乱背景、曝光与拍摄瑕疵不属于商品身份。策划先在 art_direction 给出本轮有吸引力的场景与摄影构想，再决定逐张布局；把模糊形容词变成可执行设计，还必须判断这套设计本身是否值得拍。

首图默认适配产品用途、有吸引力的真实场景，完整展示产品，无可读文字、图形装饰、人物（含倒影）或第三方品牌。用途道具可选且从属于商品，尺度和接触可信，不暗示包含物；明确指定的背景优先。附图围绕购买问题独立设计，不能继承首图的无文字规则。

确认图需后写完整英文提示词，图中文字逐字保留确认语言；确认提示词后由网站执行。模型、接口、参数、参考上传、失败重试、版本保存与导出由网站管理，不执行 CLI，不切换服务商，不自动付费返工。生成完成、质检通过和用户认可分别记录。
