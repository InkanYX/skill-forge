"""Route original skill sections by phase; upstream files stay unchanged."""
import re


def sections(text, names):
    """Select complete named heading blocks, excluding code-fenced headings."""
    lines, headings, fence = text.splitlines(keepends=True), [], None
    for i, line in enumerate(lines):
        marker = re.match(r'^\s*(`{3,}|~{3,})', line)
        if marker:
            char = marker[1][0]
            if fence is None:
                fence = char
            elif fence == char:
                fence = None
            continue
        heading = re.match(r'^(#{1,6})\s+(.+?)\s*$', line)
        if heading and fence is None:
            headings.append((i, len(heading[1]), heading[2]))
    blocks, found = [], []
    for pos, (start, level, title) in enumerate(headings):
        if title not in names:
            continue
        end = next((i for i, depth, _ in headings[pos+1:] if depth <= level), len(lines))
        blocks.append(''.join(lines[start:end]).strip())
        found.append(title)
    missing = set(names) - set(found)
    if missing:
        raise ValueError('调研技能阶段章节缺失：' + '、'.join(sorted(missing)))
    return '\n\n'.join(blocks), found


def phase_contents(contents, phase):
    if phase not in ('discovery', 'enrichment', 'report', 'repair'):
        raise ValueError('无效的调研技能阶段。')
    seller = 'sellersprite-amazon-research/SKILL.md'
    xiyou = 'xiyou-insight/SKILL.md'
    market = 'sellersprite-amazon-research/comprehensive/market-analysis.md'
    review = 'sellersprite-amazon-research/comprehensive/review-insights.md'
    profile = 'website-report-profile.md'
    common_seller = ['字段映射与刻度陷阱（v2 实测）', 'MCP 响应解析要点（v2）']
    mapping = {seller: common_seller,
               xiyou: ['数据字段命名规范', '注意事项']}
    if phase in ('discovery', 'enrichment'):
        mapping[seller] = ['关键：v2 参数模式（只有一种）', *common_seller]
        mapping[profile] = ['采集与报表的数据契约']
        if phase == 'discovery':
            mapping[market] = ['第1步: 获取类目节点']
        else:
            mapping[seller] += ['五、推荐组合链路']
            mapping[xiyou] += ['场景3：快速拆解对标竞对打法', '场景5：精准拆解竞品流量以及广告策略', '场景7：高效搭建关键词库']
            mapping[review] = ['第2步: NLP 分类分析']
    elif phase == 'report':
        mapping[market] = ['刻度陷阱', '数据解析要点']
        mapping[review] = ['第2步: NLP 分类分析']
        mapping[profile] = ['成品结构', '内容约束', '固定执行模板 v3（优先于旧描述）',
                            '已有数据优先分析', '报表制作分工（优先于前面的旧输出示例）']
    else:
        mapping[profile] = ['内容约束', '报表制作分工（优先于前面的旧输出示例）']
    selected, manifest = {}, {}
    for name, titles in mapping.items():
        if titles is None:
            selected[name], manifest[name] = contents[name], ['全文']
        else:
            selected[name], manifest[name] = sections(contents[name], titles)
    return selected, manifest
