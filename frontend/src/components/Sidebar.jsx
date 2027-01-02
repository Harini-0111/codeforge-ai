import {
  AssistantIcon,
  BrandIcon,
  CloseIcon,
  CodeIcon,
  FolderIcon,
  HistoryIcon,
  MoonIcon,
  NetworkIcon,
  OverviewIcon,
  ShieldCheckIcon,
  SidebarToggleIcon,
  SunIcon,
  SymbolIcon,
} from './Icons';

const NAV_ITEMS = [
  { id: 'overview', label: 'Overview', Icon: OverviewIcon },
  { id: 'review', label: 'Code Review', Icon: CodeIcon },
  { id: 'grounded', label: 'Grounded Review', Icon: ShieldCheckIcon },
  { id: 'projects', label: 'Projects', Icon: FolderIcon },
  { id: 'architecture', label: 'Architecture', Icon: NetworkIcon },
  { id: 'symbols', label: 'Symbols', Icon: SymbolIcon },
  { id: 'assistant', label: 'Repository Assistant', Icon: AssistantIcon },
  { id: 'history', label: 'History', Icon: HistoryIcon },
];

export default function Sidebar({
  activeView,
  onSelectView,
  isCollapsed,
  onToggleCollapse,
  isMobileOpen,
  onCloseMobile,
  closeBtnRef,
  theme = 'dark',
  onToggleTheme,
}) {
  const handleSelect = (viewId) => {
    onSelectView(viewId);
    onCloseMobile();
  };

  return (
    <>
      <div
        className={`cf-sidebar-backdrop ${isMobileOpen ? 'is-visible' : ''}`}
        onClick={onCloseMobile}
        aria-hidden="true"
      />
      <aside
        id="cf-primary-sidebar"
        className={`cf-sidebar ${isCollapsed ? 'is-collapsed' : ''} ${isMobileOpen ? 'is-mobile-open' : ''}`}
        aria-label="Primary navigation"
      >
        <div className="cf-sidebar-brand">
          <div className="cf-brand-identity">
            <span className="cf-brand-mark" aria-hidden="true">
              <BrandIcon size={16} />
            </span>
            {!isCollapsed && (
              <div className="cf-brand-text">
                <span className="cf-brand-name">CodeForge AI</span>
                <span className="cf-brand-meta">
                  <span className="cf-status-dot" aria-hidden="true" />
                  <span>Local studio</span>
                </span>
              </div>
            )}
          </div>
          <button
            type="button"
            className="cf-sidebar-collapse-btn"
            onClick={onToggleCollapse}
            aria-label={isCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={!isCollapsed}
            title={isCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            <SidebarToggleIcon size={15} />
          </button>
          <button
            ref={closeBtnRef}
            type="button"
            className="cf-sidebar-close-mobile"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
          >
            <CloseIcon size={15} />
          </button>
        </div>

        <nav className="cf-sidebar-nav">
          {!isCollapsed && <span className="cf-nav-group-label">Workspace</span>}
          {NAV_ITEMS.map(({ id, label, Icon }) => {
            const isActive = activeView === id;
            return (
              <button
                key={id}
                type="button"
                className={`cf-nav-item ${isActive ? 'is-active' : ''}`}
                onClick={() => handleSelect(id)}
                aria-current={isActive ? 'page' : undefined}
                title={isCollapsed ? label : undefined}
              >
                <Icon size={16} />
                {!isCollapsed && <span>{label}</span>}
              </button>
            );
          })}
        </nav>

        <div className="cf-sidebar-footer">
          {onToggleTheme && (
            <button
              type="button"
              className="cf-sidebar-theme-btn"
              onClick={onToggleTheme}
              aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
              title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            >
              <span className="cf-sidebar-theme-btn-inner">
                {theme === 'dark' ? <SunIcon size={14} /> : <MoonIcon size={14} />}
                {!isCollapsed && <span>{theme === 'dark' ? 'Light theme' : 'Dark theme'}</span>}
              </span>
              {!isCollapsed && <span className="cf-kbd">{theme === 'dark' ? 'DARK' : 'LIGHT'}</span>}
            </button>
          )}
          {!isCollapsed && (
            <div className="cf-sidebar-footer-meta">
              <span>CodeForge AI</span>
              <span>v1 local</span>
            </div>
          )}
        </div>
      </aside>
    </>
  );
}
