import AuthGate, { useAuth } from './AuthGate';
import MemberManagement from './MemberManagement';
import AdminCenter from './AdminCenter';
import ModelSettingsPage from './ModelSettingsPage';
import { useEffect, useRef, useState } from 'react';
import ImageCreation from './ImageCreation';
import ProductRecolor from './ProductRecolor';
import EcomSingle from './EcomSingle';
import { ProductAnalysisPage, PlanningPage } from './WorkflowPages';
import ArtworkLibrary from './ArtworkLibrary';
import ImageRevision from './ImageRevision';
import SkillLibrary from './SkillLibrary';
import Workspace from './Workspace';
import WorkflowCases from './WorkflowCases';
import ExperienceLibrary from './ExperienceLibrary';
import TeamSharing from './TeamSharing';
import MarketInsights from './MarketInsights';
import MarketResearch from './MarketResearch';
import CategoryResearch from './CategoryResearch';
import CompetitorMonitor from './CompetitorMonitor';
import KeywordRankings from './KeywordRankings';
import MaterialRegistry from './MaterialRegistry';
import SalesAnalysis from './SalesAnalysis';
import HistoricalAds from './HistoricalAds';
import { CreationSkillProvider } from './CreationSkillContext';
import { rememberCreation } from './resumeCreation';
import { useStudioMotion } from './useStudioMotion';
import { saveWorkspaceScroll, useWorkspaceScroll, useWorkspaceView } from './useWorkspaceView';
import './workspace-navigation.css';

const pages = [
  { id: 'workspace', href: '#/', title: '工作台首页' },
  { id: 'market', href: '#/market', title: '市场洞察' },
  { id: 'market-research', href: '#/market-research', title: '市场研究室' },
  { id: 'monitor', href: '#/monitor', title: '竞品监控' },
  { id: 'category-research', href: '#/category-research', title: '品类需求调研' },
  { id: 'keywords', href: '#/keywords', title: '关键词排名' },
  { id: 'materials', href: '#/materials', title: '料号管理' },
  { id: 'sales-analysis', href: '#/sales-analysis', title: '销售与广告分析' },
  { id: 'historical-ads', href: '#/historical-ads', title: '历史广告分析' },
  { id: 'products', href: '#/products', title: '产品资料' },
  { id: 'planning', href: '#/planning', title: '图片策划' },
  { id: 'ecom-single', href: '#/ecom-single', title: '单张商品图设计' },
  { id: 'studio', href: '#/studio', title: '图片创作' },
  { id: 'recolor', href: '#/recolor', title: '一键换色' },
  { id: 'library', href: '#/library', title: '图片与生成记录' },
  { id: 'showcases', href: '#/showcases', title: '项目案例' },
  { id: 'learning', href: '#/learning', title: '创作经验' },
  { id: 'team', href: '#/team', title: '团队作品' },
  { id: 'skills', href: '#/skills', title: '创作技能库' },
  { id: 'members', href: '#/members', title: '成员管理' },
  { id: 'admin', href: '#/admin', title: '管理中心' },
  { id: 'settings', href: '#/settings', title: '个人模型配置' },
] as const;
const navigationGroups = [
  { id: 'creation', title: '内容创作', ids: ['products', 'planning', 'ecom-single', 'studio', 'recolor', 'library'] },
  { id: 'research', title: '市场调研', ids: ['market-research', 'market', 'category-research', 'keywords', 'monitor'] },
  { id: 'sales', title: '商品与销售', ids: ['materials','sales-analysis','historical-ads'] },
  { id: 'team', title: '团队资产', ids: ['team', 'showcases', 'learning', 'skills'] },
  { id: 'settings', title: '系统设置', ids: ['settings', 'members', 'admin'] },
];
const navigationIcons: Record<string, string> = {
  'market-research': 'M3 3v18h18M7 16l4-6 4 3 5-8M16 5h4v4M7 5h4',
  'ecom-single': 'M4 4h16v16H4ZM7 14l4-4 6 7M15 7h2M16 6v2',
  monitor: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12ZM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z',
  recolor: 'M12 3a9 9 0 1 0 0 18h2a2 2 0 0 0 1-4c-2-1-1-3 1-3h2a3 3 0 0 0 3-3 9 9 0 0 0-9-8ZM7 10h.01M10 7h.01M15 7h.01',
  'category-research': 'M4 4h16v12H9l-5 5V4ZM8 8h8M8 12h5',
  'sales-analysis': 'M3 3v18h18M7 16l4-5 4 2 5-8M17 5h3v3',
  'historical-ads': 'M3 5h18v15H3ZM3 9h18M7 2v6M17 2v6M7 13h3M7 16h7',
  materials: 'M4 4h16v16H4ZM4 9h16M9 9v11M13 13h4M13 17h4',
  admin: 'M12 3 3 7v5c0 5 9 9 9 9s9-4 9-9V7l-9-4ZM8 12l3 3 5-6',
  market: 'M3 3v18h18M7 15l4-5 4 3 5-8M16 5h4v4',
  keywords: 'M4 21V11h4v10M10 21V7h4v14M16 21V3h4v18',
  workspace: 'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z',
  products: 'M12 3 3 8l9 5 9-5-9-5Zm-9 5v9l9 5 9-5V8M12 13v9M7.5 5.5l9 5',
  planning: 'M8 5H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-3M9 3h6v4H9ZM8 12h8M8 16h5',
  studio: 'm15 3 6 6M4 20l4-1L21 6l-3-3L5 16l-1 4ZM4 4v4M2 6h4M17 16v6M14 19h6',
  library: 'M4 3h16v14H4ZM1 7v14h15M7 13l4-4 3 3 2-2 4 4M8 6h.01',
  showcases: 'M4 4h16v16H4ZM4 10h16M10 10v10',
  learning: 'M12 5c-3-2-7-2-10 0v15c3-2 7-2 10 0 3-2 7-2 10 0V5c-3-2-7-2-10 0ZM12 5v15',
  team: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75',
  skills: 'm12 3 3 6 6 3-6 3-3 6-3-6-6-3 6-3 3-6Z',
  settings: 'M4 7h16M4 17h16M9 4v6M15 14v6',
  members: 'M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM2 21v-2a4 4 0 0 1 4-4h6a4 4 0 0 1 4 4v2M20 8v6M17 11h6',
};
function NavigationIcon({ name }: { name: string }) {
  return <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={navigationIcons[name]} /></svg>;
}
function currentRoute() {
  const hash = window.location.hash;
  const [path, query] = hash.split('?');
  if (path === '#/cases') return '#/library?notes=1';
  if (path === '#/templates') return '#/planning?view=templates';
  if (path === '#/agent') {
    const params = new URLSearchParams(query || '');
    params.set('mode', 'skill');
    return `#/studio?${params}`;
  }
  if (path === '#/sets') {
    const params = new URLSearchParams(query || '');
    return params.get('set') ? '#/library?task=' + encodeURIComponent(params.get('set')!) : '#/planning?new=1';
  }
  return hash;
}
function currentPage() {
  const hash = currentRoute().split('?')[0];
  if (hash === '#/market') return 'market';
  if (hash === '#/market-research') return 'market-research';
  if (hash === '#/monitor') return 'monitor';
  if (hash === '#/recolor') return 'recolor';
  if (hash === '#/category-research') return 'category-research';
  if (hash === '#/keywords') return 'keywords';
  if (hash === '#/materials') return 'materials';
  if (hash === '#/sales-analysis') return 'sales-analysis';
  if (hash === '#/historical-ads') return 'historical-ads';
  if (hash === '#/members') return 'members';
  if (hash === '#/admin') return 'admin';
  if (hash === '#/planning') return 'planning';
  if (hash === '#/ecom-single') return 'ecom-single';
  if (hash === '#/products') return 'products';
  if (hash === '#/library') return 'library';
  if (hash === '#/showcases') return 'showcases';
  if (hash === '#/learning') return 'learning';
  if (hash === '#/team') return 'team';
  if (hash === '#/edit') return 'edit';
  if (hash === '#/skills') return 'skills';
  return hash === '#/studio' || hash === '#image-studio-heading' ? 'studio'
    : hash === '#/settings' || hash === '#model-settings-heading' ? 'settings' : 'workspace';
}

export default function App(){return <AuthGate><WorkspaceApp /></AuthGate>;}
function WorkspaceApp() {
  const {user,logout,changePassword}=useAuth();
  const [page, setPage] = useState(currentPage);
  const [route, setRoute] = useState(currentRoute);
  const previousRoute=useRef(route);
  useWorkspaceScroll(user.id,route);
  useStudioMotion(route);
  const [menuOpen, setMenuOpen] = useState(false);
  const [collapsedGroups,setCollapsedGroups]=useWorkspaceView<Record<string,boolean>>('navigation-groups',{});
  const activeGroup=navigationGroups.find(group=>group.ids.includes(page==='edit'?'studio':page));
  const activeGroupId=activeGroup?.id;
  useEffect(()=>{
    if(activeGroupId)setCollapsedGroups(previous=>previous[activeGroupId]?{...previous,[activeGroupId]:false}:previous);
  },[route,activeGroupId]);
  useEffect(() => {
    if (!menuOpen) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setMenuOpen(false); document.getElementById('navigation-toggle')?.focus(); }
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [menuOpen]);
  useEffect(() => { rememberCreation(user.id, route); }, [user.id, route]);
  useEffect(() => {
    const navigate = () => {
      const route = currentRoute();
      if(previousRoute.current!==route)saveWorkspaceScroll(user.id,previousRoute.current);
      previousRoute.current=route;
      if (route !== window.location.hash) window.history.replaceState(null, '', route);
      setPage(currentPage()); setRoute(route); setMenuOpen(false);
    };
    navigate();
    window.addEventListener('hashchange', navigate);
    return () => window.removeEventListener('hashchange', navigate);
  }, [user.id]);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#workspace" onClick={event => { event.preventDefault(); document.getElementById('workspace')?.focus(); }}>跳到主要内容</a>
      <aside className={`sidebar ${menuOpen ? 'navigation-open' : ''}`}>
        <div className="sidebar-brand-row">
        <a className="brand" href="#/" aria-label="电商运营工作台首页">
          <span className="brand-icon">营</span><span>电商运营工作台<small>内容 · 洞察 · 经营</small></span>
        </a>
        <button id="navigation-toggle" className="navigation-toggle" type="button" aria-label={menuOpen ? '收起导航' : '展开导航'} aria-expanded={menuOpen} aria-controls="workspace-navigation" onClick={() => setMenuOpen(open => !open)}><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d={menuOpen ? 'm6 6 12 12M6 18 18 6' : 'M4 6h16M4 12h16M4 18h16'} /></svg></button>
        </div>
        <nav id="workspace-navigation" aria-label="工作空间导航"><a className={`nav-link navigation-home ${page==='workspace'?'nav-active':''}`} href="#/" aria-current={page==='workspace'?'page':undefined} onClick={()=>setMenuOpen(false)}><NavigationIcon name="workspace"/><span>工作台首页</span></a>{navigationGroups.map(group => {
          const items=group.ids.map(id=>pages.find(item=>item.id===id)!).filter(item=>!['members','admin'].includes(item.id)||user.role==='admin');
          const collapsed=!!collapsedGroups[group.id];
          return <div className={`navigation-group${activeGroupId===group.id?' navigation-group-active':''}`} key={group.id}><button type="button" className="navigation-group-toggle" aria-expanded={!collapsed} aria-controls={'navigation-'+group.id} onClick={()=>setCollapsedGroups(previous=>({...previous,[group.id]:!previous[group.id]}))}><span>{group.title}</span>{collapsed&&activeGroupId===group.id&&<i className="navigation-current-marker" aria-label="当前页面所在分组"/>}<small>{items.length}</small><svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m5 3 5 5-5 5"/></svg></button><div id={'navigation-'+group.id} className="navigation-group-items" hidden={collapsed}>{items.map(item => {const active=page===item.id||(page==='edit'&&item.id==='studio');return <a key={item.id} className={`nav-link ${active?'nav-active':''}`} aria-current={active?'page':undefined} href={item.href} onClick={()=>setMenuOpen(false)}><NavigationIcon name={item.id}/><span>{item.title}</span>{active&&<span className="nav-active-dot"/>}</a>;})}</div></div>;
        })}</nav>
        <div className="sidebar-note"><span className="note-label">一起做好每一次经营</span><p>从产品到内容，<br />从洞察到增长。</p><a href="#/team">浏览团队作品 <span aria-hidden="true">↗</span></a></div>
      </aside>

      <div className="main-shell">
        <header className="topbar"><div className="breadcrumb"><span>{activeGroup?.title||'电商运营工作台'}</span><span aria-hidden="true">/</span><strong>{page === 'edit' ? '图片创作 · 继续修改' : pages.find((item) => item.id === page)?.title}</strong></div><div className="account-controls"><span className="account-avatar" aria-hidden="true">{(user.display_name || user.username).slice(0, 1)}</span><span className="account-name">{user.display_name}<small>{user.role==='admin'?'管理员':'成员'}</small></span>{!user.impersonation&&<button type="button" onClick={changePassword}>修改密码</button>}<button type="button" onClick={logout}>退出</button></div></header>
        <main id="workspace" tabIndex={-1}>
          {page === 'market' && <MarketInsights />}
          {page === 'market-research' && <MarketResearch route={route} />}
          {page === 'monitor' && <CompetitorMonitor />}
          {page === 'recolor' && <ProductRecolor />}
          {page === 'ecom-single' && <EcomSingle route={route} />}
          {page === 'category-research' && <CategoryResearch />}
          {page === 'keywords' && <KeywordRankings route={route} />}
          {page === 'materials' && <MaterialRegistry />}
          {page === 'sales-analysis' && <SalesAnalysis />}
          {page === 'historical-ads' && <HistoricalAds />}
          {page === 'members' && <MemberManagement />}
          {page === 'admin' && (user.role === 'admin' ? <AdminCenter /> : <p role="alert">仅管理员可以访问管理中心。</p>)}
          {page === 'studio' && <CreationSkillProvider><ImageCreation route={route} /></CreationSkillProvider>}
          {page === 'settings' && <ModelSettingsPage />}
          {page === 'planning' && <CreationSkillProvider key={route}><PlanningPage route={route} /></CreationSkillProvider>}
          {page === 'products' && <CreationSkillProvider key={route}><ProductAnalysisPage route={route} /></CreationSkillProvider>}
          {page === 'library' && <ArtworkLibrary key={route} />}
          {page === 'showcases' && <WorkflowCases key={route} route={route} />}
          {page === 'learning' && <ExperienceLibrary />}
          {page === 'team' && <TeamSharing key={route} route={route} />}
          {page === 'edit' && <ImageRevision key={route}/>}
          {page === 'skills' && <SkillLibrary />}
          {page === 'workspace' && <Workspace />}
          <footer className="page-footer">电商运营工作台<span>内容创作 / 市场调研 / 销售分析 / 团队协作</span></footer>
        </main>
      </div>
    </div>
  );
}
