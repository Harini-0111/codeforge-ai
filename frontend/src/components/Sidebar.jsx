import {
  AssistantIcon,
  BrandIcon,
  CloseIcon,
  CodeIcon,
  FolderIcon,
  HistoryIcon,
  OverviewIcon,
  SidebarToggleIcon,
} from './Icons';

const NAV_ITEMS = [
  { id: 'overview', label: 'Overview', Icon: OverviewIcon },
  { id: 'review', label: 'Code Review', Icon: CodeIcon },
  { id: 'projects', label: 'Projects', Icon: FolderIcon },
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
                <span className="cf-brand-meta">Local workspace</span>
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

        {!isCollapsed && (
          <div className="cf-sidebar-footer">
            <span>CodeForge AI</span>
            <span>Evidence-grounded tooling</span>
          </div>
        )}
      </aside>
    </>
  );
}
