import type { ImageRecord } from './imageTaskApi';

export default function RevisionAnalysisInfo({item}:{item:ImageRecord}) {
  const analysis=item.execution_result?.revision_analysis;
  if(!analysis)return null;
  const labels:Record<string,string>={understanding:'正在理解修改要求',inspecting:'正在分析来源图片',planning:'正在编写编辑提示词',ready:'修改分析与提示词已准备',failed:'修改分析未完成'};
  return <details className="skill-execution-info"><summary>{labels[analysis.stage]||'修改分析记录'}</summary>
    <p>你的要求：{analysis.user_instruction}</p>
    {analysis.read_uploaded_materials!==undefined&&<p>上传资料读取：{analysis.read_uploaded_materials?'已开启，按需查阅':'未开启，不读取原始上传文件'}</p>}
    {analysis.use_revision_skill!==undefined&&<p>改图 Skill：{analysis.use_revision_skill?analysis.used_skills?.length?analysis.used_skills.map(skill=>`${skill.name} · ${skill.version}`).join('、'):'已开启，正在加载':'本次关闭'}</p>}
    {analysis.intent&&<p>需求理解：{analysis.intent.user_issue}</p>}
    {analysis.visual_observations&&<details><summary>图片实际分析</summary><p className="case-prompt">{analysis.visual_observations}</p></details>}
    {analysis.edit_reference?.available&&<p>实际编辑底图已加载并完成视觉分析。</p>}
    {analysis.image_mode&&<p>制作方式：{analysis.image_mode==='composite'?'原图合成 · 不调用生图接口':'基于底图编辑'}</p>}
    {!!analysis.selected_assets?.length&&<details open><summary>本次实际选用的素材 · {analysis.selected_assets.length} 张</summary><ul>{analysis.selected_assets.map(asset=><li key={asset.material_id}>
      <strong>{asset.name}</strong><p>{asset.usage}</p>
      {asset.box&&analysis.image_mode==='composite'&&<small>放置区域（左、上、右、下）：{asset.box.map(value=>`${Math.round(value*100)}%`).join('、')} · 保持原图比例</small>}
    </li>)}</ul></details>}
    {!!analysis.edit_reference_reads?.length&&<details><summary>编辑底图核对记录</summary><ul>{analysis.edit_reference_reads.map((read,index)=><li key={index}>
      {read.crop?`局部：${read.crop.join(', ')}`:'全图'}{read.question&&` · ${read.question}`}
      <p className="case-prompt">{read.observation}</p>
    </li>)}</ul></details>}
    {!!analysis.materials?.length&&<p>已关联 {analysis.materials.length} 份原始产品资料，已查阅 {analysis.material_reads?.length||0} 项。</p>}
    {!!analysis.material_reads?.length&&<details><summary>实际查阅的产品资料</summary><ul>{analysis.material_reads.map((read,index)=><li key={index}>
      {read.name} · 第 {read.page} 页 · {read.method==='image'?'视觉核对':'文字读取'}
      {read.observation&&<p className="case-prompt">{read.observation}</p>}
    </li>)}</ul></details>}
    {analysis.plan&&<>
      <strong>发现的问题</strong><ul>{analysis.plan.observed_issues.map((value,index)=><li key={index}>{value}</li>)}</ul>
      <strong>修改步骤</strong><ol>{analysis.plan.correction_steps.map((value,index)=><li key={index}>{value}</li>)}</ol>
      <strong>保持不变</strong><ul>{analysis.plan.preserve.map((value,index)=><li key={index}>{value}</li>)}</ul>
      {!!analysis.plan.uncertainties.length&&<><strong>待核实信息</strong><ul>{analysis.plan.uncertainties.map((value,index)=><li key={index}>{value}</li>)}</ul></>}
      <details><summary>{analysis.stage==='failed'?'本次生成的提示词（未通过时不会提交）':'实际编辑提示词'}</summary><p className="case-prompt">{analysis.plan.prompt}</p></details>
    </>}
    {!!analysis.prompt_checks?.length&&<details open={analysis.stage==='failed'}><summary>提示词检查结果</summary><ul>{analysis.prompt_checks.map((check,index)=><li key={index}>
      {check.severity==='error'?'未通过':'提醒'}：{check.message}
    </li>)}</ul></details>}
    {analysis.error&&<p className="feedback feedback-error">{analysis.error}</p>}
    <small>文本模型：{analysis.text_model||'尚未调用'} · 视觉模型：{analysis.vision_model||'尚未调用'}</small>
  </details>;
}
