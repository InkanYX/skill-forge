// Evaluate the latest submitted version; historical failures belong to history.
export function productionProgress(project) {
  const images = project.images || [];
  const batches = project.batches || [];
  const latest = batches.at(-1);
  const byId = new Map(images.map(image => [image.id, image]));
  const current = latest ? [...new Set(latest.job_ids)].map(id => byId.get(id)) : images;
  const result = { total: current.length, succeeded: 0, pending: 0, failed: 0, unknown: 0, complete: false };
  for (const image of current) {
    if (!image || ['queued', 'running'].includes(image.status)) result.pending++;
    else if (image.status === 'succeeded') result.succeeded++;
    else if (['failed', 'cancelled'].includes(image.status)) result.failed++;
    else result.unknown++;
  }
  result.complete = result.total > 0 && result.succeeded === result.total;
  return result;
}

export function isEcomSingle(project) {
  const skill = project?.skill || project?.settings?.skill;
  return skill?.mode === 'isolated' && skill.workflow === 'ecom-details-image' && skill.options?.scope === 'single';
}

export function planningDestination(project, stage = 'brief') {
  return `#/${isEcomSingle(project) ? 'ecom-single' : stage === 'images' ? 'studio' : 'planning'}?project=${encodeURIComponent(project.id)}${stage === 'images' && !isEcomSingle(project) ? '' : '&stage=' + stage}`;
}

export function projectDestination(project) {
  if (isEcomSingle(project)) return planningDestination(project, project.documents?.prompts?.confirmed_at || project.images?.length || project.batches?.length ? 'images' : project.documents?.brief?.confirmed_at ? 'prompts' : ['brief', 'prompts', 'images'].includes(project.stage) ? project.stage : 'brief');
  const id = encodeURIComponent(project.id);
  if (project.kind === 'product') return `#/products?project=${id}`;
  // Historical images must not hide newly invalidated planning work.
  if (project.style_anchor && !project.documents?.prompts?.confirmed_at)
    return `#/planning?project=${id}&stage=${project.documents?.brief?.confirmed_at ? 'prompts' : 'brief'}`;
  if (project.images?.length || project.batches?.length || project.documents?.prompts?.confirmed_at) return `#/studio?project=${id}`;
  return `#/planning?project=${id}&stage=${project.documents?.brief?.confirmed_at ? 'prompts' : 'brief'}`;
}

export function unsubmittedShotIds(project) {
  const live = new Set((project.images || []).map(image => image.id));
  const submitted = new Set();
  for (const batch of project.batches || []) {
    (batch.shot_ids || []).forEach((shot, index) => {
      if (live.has(batch.job_ids[index])) submitted.add(shot);
    });
  }
  return (project.documents?.prompts?.content?.prompts || []).map(item => item.shot_id).filter(id => !submitted.has(id));
}

export function projectStatus(project) {
  if (project.busy) return { key: 'busy', label: '正在执行' };
  if (project.kind === 'product') return project.analysis_confirmed
    ? { key: 'ready', label: '卖点已确认' } : { key: 'draft', label: '待分析 / 确认' };
  if (project.style_anchor && !project.documents?.prompts?.confirmed_at)
    return { key: 'draft', label: project.documents?.brief?.confirmed_at ? '样图已认可 · 待确认提示词' : '样图已认可 · 待完善图需' };
  const progress = productionProgress(project);
  if (progress.pending) return { key: 'busy', label: `制作中 · ${progress.succeeded}/${progress.total}` };
  if (progress.failed || progress.unknown) return { key: 'attention', label: `待处理 · ${progress.failed + progress.unknown} 张` };
  const remaining = unsubmittedShotIds(project).length;
  if (project.documents?.prompts?.confirmed_at && remaining) return { key: 'ready', label: `待生图 · ${remaining} 张尚未生成` };
  if (progress.complete) return { key: 'complete', label: `本轮已完成 · ${progress.succeeded} 张` };
  if (project.documents?.prompts?.confirmed_at) return { key: 'ready', label: '待生图' };
  if (project.documents?.brief?.confirmed_at) return { key: 'draft', label: '待编写 / 确认提示词' };
  return { key: 'draft', label: '待编写 / 确认图需' };
}
