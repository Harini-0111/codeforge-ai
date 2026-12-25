import { MenuIcon, SearchIcon } from './Icons';
import { formatSourceTypeBadge } from '../utils/format';

export default function WorkspaceHeader({
  title,
  subtitle,
  activeAnalysis,
  onOpenMobileMenu,
  isMobileMenuOpen,
  mobileMenuBtnRef,
  onOpenProjects,
  onOpenCommandPalette,
}) {
  return (
    <header className="cf-header">
      <div className="cf-header-left">
        <button
          ref={mobileMenuBtnRef}
          type="button"
          className="cf-mobile-menu-btn"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          aria-expanded={isMobileMenuOpen}
          aria-controls="cf-primary-sidebar"
        >
          <MenuIcon size={18} />
        </button>
        <div className="cf-header-titles">
          <div className="cf-header-title-row">
            <span className="cf-header-crumb">Workspace</span>
            <span className="cf-header-crumb-sep" aria-hidden="true">/</span>
            <h1 className="cf-header-title">{title}</h1>
          </div>
          {subtitle && <p className="cf-header-subtitle">{subtitle}</p>}
        </div>
      </div>

      <div className="cf-header-context">
        {onOpenCommandPalette && (
          <button
            type="button"
            className="cf-header-search-btn cf-btn-jump-mobile"
            onClick={onOpenCommandPalette}
            aria-label="Open command palette"
            title="Jump to workspace or record (Ctrl+K)"
          >
            <span className="cf-header-search-left">
              <SearchIcon size={13} />
              <span className="cf-header-jump-label">Search or jump...</span>
            </span>
            <kbd className="cf-kbd cf-header-jump-kbd">Ctrl K</kbd>
          </button>
        )}
        {activeAnalysis ? (
          <button
            type="button"
            className="cf-btn cf-btn-secondary cf-btn-sm cf-header-repo-btn"
            onClick={onOpenProjects}
            title={`Selected repository: ${activeAnalysis.project_name}`}
          >
            <span className="cf-status-dot" aria-hidden="true" />
            <span className="cf-repo-pill-name">{activeAnalysis.project_name}</span>
            <span className="cf-badge">
              {formatSourceTypeBadge(activeAnalysis.source_type)}
            </span>
          </button>
        ) : (
          <span className="cf-badge cf-header-empty-badge">No repository selected</span>
        )}
      </div>
    </header>
  );
}
