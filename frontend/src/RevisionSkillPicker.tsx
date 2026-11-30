import { useEffect, useId, useState } from 'react';
import { useAuth } from './AuthGate';
import { listPackages, type SkillPackage } from './skillPackageApi';

export function useRevisionSkillChoice(sourceId: string, active = true) {
  const { user } = useAuth();
  const [off, setOff] = useState(false);
  const [mode, setMode] = useState<'inherit' | 'manual'>('inherit');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [packages, setPackages] = useState<SkillPackage[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => { setOff(false); setMode('inherit'); setSelectedIds([]); }, [sourceId, user.id]);
  useEffect(() => {
    if (!active || off || mode !== 'manual') return;
    let alive = true; setLoading(true); setError('');
    listPackages().then(items => {
      if (!alive) return;
      const available = items.filter(item => item.current_version && (item.source === 'builtin' || !item.owner_id || item.owner_id === user.id));
      setPackages(available); setSelectedIds(previous => previous.filter(id => available.some(item => item.id === id)));
    }).catch(reason => { if (alive) setError(reason instanceof Error ? reason.message : 'Skill 列表读取失败'); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [active, off, mode, user.id, attempt]);
  const ready = off || mode === 'inherit' || (!loading && !error && selectedIds.length > 0);
  function toggle(id: string) { setSelectedIds(previous => previous.includes(id) ? previous.filter(item => item !== id) : [...previous, id]); }
  function append(form: FormData) {
    if (!ready) throw new Error(error || '请至少选择一个可用 Skill。');
    form.set('use_revision_skill', String(!off));
    form.delete('skill');
    if (!off && mode === 'manual') {
      const skills = selectedIds.map(id => {
        const item = packages.find(value => value.id === id);
        if (!item?.current_version) throw new Error('所选 Skill 已不可用，请重新选择。');
        return { skill_id: item.id, version_id: item.current_version.id };
      });
      form.set('skill', JSON.stringify({ mode: 'manual', skills, allow_auto: false }));
    }
  }
  return { off, setOff, mode, setMode, selectedIds, packages, loading, error, ready, toggle, append, reload: () => setAttempt(value => value + 1) };
}

export default function RevisionSkillPicker({ choice, inherited }: {
  choice: ReturnType<typeof useRevisionSkillChoice>;
  inherited?: { name: string; version: string };
}) {
  const id = useId();
  return <div className="revision-skill-picker" aria-label="改图 Skill 设置">
    <div className="revision-skill-heading"><strong>改图 Skill</strong><span>{choice.off ? '本次关闭' : choice.mode === 'inherit' ? '默认加载' : `已选 ${choice.selectedIds.length} 个`}</span></div>
    <label className="revision-material-option"><input type="checkbox" checked={choice.off} onChange={event => choice.setOff(event.target.checked)} />关闭 Skill</label>
    {!choice.off && <>
      <label htmlFor={id}>Skill 使用方式</label>
      <select id={id} value={choice.mode} onChange={event => choice.setMode(event.target.value as 'inherit' | 'manual')}>
        <option value="inherit">沿用来源任务的 Skill</option><option value="manual">自行选择 Skill</option>
      </select>
      {choice.mode === 'inherit' ? <small>{inherited ? `沿用 ${inherited.name} · ${inherited.version} 的技能版本。` : '默认加载产品图片制作 Skill。'}本次修改要求优先。</small> : <>
        {choice.loading && <small role="status">正在读取可用 Skill…</small>}
        {choice.error && <p className="feedback feedback-error" role="alert">{choice.error} <button type="button" className="button-secondary" onClick={choice.reload}>重新读取</button></p>}
        {!choice.loading && !choice.error && <div className="revision-skill-catalog">{choice.packages.map(item => <label className="revision-skill-option" key={item.id}>
          <input type="checkbox" checked={choice.selectedIds.includes(item.id)} disabled={choice.selectedIds.length >= 12 && !choice.selectedIds.includes(item.id)} onChange={() => choice.toggle(item.id)} />
          <span><strong>{item.name}</strong><small>{item.description || '自定义制作技能'}</small></span>
        </label>)}</div>}
        {!choice.loading && !choice.error && !choice.packages.length && <small>暂无可用 Skill，请在<a href="#/skills">技能库</a>启用后重新读取。</small>}
        <small>可选择 1–12 个 Skill，仅加载所选技能。本次修改要求优先。</small>
      </>}
    </>}
    {choice.off && <small>仅根据本次要求、产品信息卡和当前图片整理提示词；上传资料是否读取由下方选项单独决定。</small>}
  </div>;
}
