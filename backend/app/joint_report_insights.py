"""Reader-facing insight rows, with lossless access to historical long analysis."""
import re
from html import escape

LABELS = (('conclusion', '结论'), ('evidence', '关键证据'), ('action', '建议行动'), ('caveat', '注意边界'))
PROCESS = re.compile(r'作为\s*AI|我(?:需要|将|先|会)|接下来(?:我|将|需要)|程序(?:提供|对|汇总|已|将|按|计算)|已发送(?:证据|的)|模型(?:需要|接收|输出)|本轮(?:调用|我)')


def normalize_brief(section, path):
    from app.joint_report_validation import report_error
    brief = section.get('brief')
    if brief is None: return None  # historical drafts remain valid
    if not isinstance(brief, dict): report_error(path+'.brief', '简明分析应为对象。')
    output = {}
    for key, label in LABELS:
        value = brief.get(key, '')
        if not isinstance(value, str): report_error(path+'.brief.'+key, label+'应为文本。')
        if len(value) > (260 if key == 'evidence' else 180):
            report_error(path+'.brief.'+key, label+'过长，请提炼为直接面向读者的简明表述。')
        if PROCESS.search(value): report_error(path+'.brief.'+key, '请写成品结论，不输出AI思考或写作过程。')
        output[key] = value.strip()
    if not output['conclusion']: report_error(path+'.brief.conclusion', '请提供一句明确结论。')
    return output


def legacy_excerpt(section):
    """Whole-sentence quotation only; never manufacture an action or certainty."""
    sentences = re.findall(r'[^。！？\n]+[。！？]?|[^\n]+$', section.get('body', ''))
    chosen = []
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence or PROCESS.search(sentence): continue
        if len(sentence) > 240: continue
        if sum(map(len, chosen))+len(sentence) > 260: break
        chosen.append(sentence)
        if len(chosen) == 2: break
    return ''.join(chosen)


def section_html(section, evidence_html):
    esc = lambda x: escape(str(x), quote=True)
    brief = section.get('brief')
    if brief:
        content = '<dl class="insight-rows">'+''.join('<div data-insight="'+key+'"><dt>'+label+'</dt><dd>'+esc(brief[key])+'</dd></div>'
            for key, label in LABELS if brief.get(key))+'</dl>'
    else:
        excerpt = legacy_excerpt(section)
        content = '<p class="insight-excerpt">'+esc(excerpt)+'</p>' if excerpt else ''
    if section.get('body'):
        content += '<details class="compact-details analysis-detail"><summary>展开完整分析与口径</summary><p>'+esc(section['body'])+'</p></details>'
    return '<div class="report-section insight-section"><h3>'+esc(section['title'])+'</h3>'+content+evidence_html+'</div>'


def summary_parts(report):
    summary = report.get('summary', '')
    if len(summary) <= 260 and not PROCESS.search(summary): return summary, ''
    excerpt = legacy_excerpt({'body': summary})
    return excerpt or report.get('headline') or report.get('verdict', ''), summary


def section_markdown(section):
    lines = ['### '+section['title']]
    brief = section.get('brief')
    if brief:
        lines.extend(label+'：'+brief[key] for key, label in LABELS if brief.get(key))
    elif legacy_excerpt(section): lines.append(legacy_excerpt(section))
    if section.get('body'):
        lines.append('<details><summary>展开完整分析与口径</summary>\n\n'+section['body']+'\n\n</details>')
    lines.append('来源：'+', '.join(section['refs']))
    return lines
