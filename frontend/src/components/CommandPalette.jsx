import { useEffect, useMemo, useRef, useState } from 'react';
import gsap from 'gsap';
import { useGSAP } from '@gsap/react';
import {
  AssistantIcon,
  CodeIcon,
  FolderIcon,
  HistoryIcon,
  NetworkIcon,
  OverviewIcon,
  SearchIcon,
  ShieldCheckIcon,
  SymbolIcon,
} from './Icons';

gsap.registerPlugin(useGSAP);

export default function CommandPalette({
  isOpen,
  onClose,
  onNavigate,
  projects,
  reviews,
  onSelectProject,
  onSelectReview,
}) {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const dialogRef = useRef(null);
  const inputRef = useRef(null);
  const previousFocusRef = useRef(null);

  const commands = useMemo(() => {
    const items = [
      {
        id: 'nav-overview',
        group: 'Navigation',
        label: 'Open Overview',
        meta: 'Workspace home and recent activity',
        Icon: OverviewIcon,
        run: () => onNavigate('overview'),
      },
      {
        id: 'nav-review',
        group: 'Navigation',
        label: 'New Code Review',
        meta: 'Open the code review editor',
        Icon: CodeIcon,
        run: () => onNavigate('review'),
      },
      {
        id: 'nav-grounded',
        group: 'Navigation',
        label: 'Open Grounded Review',
        meta: 'Review code against repository evidence and citations',
        Icon: ShieldCheckIcon,
        run: () => onNavigate('grounded'),
      },
      {
        id: 'nav-projects',
        group: 'Navigation',
        label: 'Open Projects',
        meta: 'Analyze local, ZIP, or GitHub sources',
        Icon: FolderIcon,
        run: () => onNavigate('projects'),
      },
      {
        id: 'nav-architecture',
        group: 'Navigation',
        label: 'Open Architecture Explorer',
        meta: 'Inspect symbols, imports, and dependency graph',
        Icon: NetworkIcon,
        run: () => onNavigate('architecture'),
      },
      {
        id: 'nav-symbols',
        group: 'Navigation',
        label: 'Open Symbols Workspace',
        meta: 'Search definitions, source previews, and references',
        Icon: SymbolIcon,
        run: () => onNavigate('symbols'),
      },
      {
        id: 'nav-assistant',
        group: 'Navigation',
        label: 'Open Repository Assistant',
        meta: 'Ask grounded questions on indexed code',
        Icon: AssistantIcon,
        run: () => onNavigate('assistant'),
      },
      {
        id: 'nav-history',
        group: 'Navigation',
        label: 'Open History',
        meta: 'Browse saved reviews and analyses',
        Icon: HistoryIcon,
        run: () => onNavigate('history'),
      },
    ];

    projects.slice(0, 6).forEach((proj) => {
      items.push({
        id: `project-${proj.id}`,
        group: 'Loaded projects',
        label: proj.project_name || `Analysis #${proj.id}`,
        meta: `${proj.source_type || 'local'} · #${proj.id}`,
        Icon: FolderIcon,
        run: () => onSelectProject(proj.id, 'projects'),
      });
    });

    reviews.slice(0, 5).forEach((rev) => {
      items.push({
        id: `review-${rev.id}`,
        group: 'Loaded reviews',
        label: `Review #${rev.id}`,
        meta: rev.language || 'unknown',
        Icon: CodeIcon,
        run: () => onSelectReview(rev),
      });
    });

    return items;
  }, [onNavigate, onSelectProject, onSelectReview, projects, reviews]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) {
      return commands;
    }
    return commands.filter(
      (cmd) =>
        cmd.label.toLowerCase().includes(q)
        || cmd.meta.toLowerCase().includes(q)
        || cmd.group.toLowerCase().includes(q),
    );
  }, [commands, query]);

  const safeActiveIndex = filtered.length === 0 ? -1 : Math.min(activeIndex, filtered.length - 1);

  useEffect(() => {
    if (!isOpen) {
      return undefined;
    }
    previousFocusRef.current = document.activeElement;
    const focusTimer = window.setTimeout(() => {
      inputRef.current?.focus();
    }, 0);

    return () => {
      window.clearTimeout(focusTimer);
      const prev = previousFocusRef.current;
      if (prev && typeof prev.focus === 'function') {
        prev.focus();
      }
    };
  }, [isOpen]);

  useGSAP(
    () => {
      if (!isOpen || !dialogRef.current) {
        return undefined;
      }
      const mm = gsap.matchMedia();
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap.fromTo(
          dialogRef.current,
          { opacity: 0, y: -8, scale: 0.985 },
          { opacity: 1, y: 0, scale: 1, duration: 0.16, ease: 'power2.out' },
        );
      });
      return () => mm.revert();
    },
    { scope: dialogRef, dependencies: [isOpen] },
  );

  if (!isOpen) {
    return null;
  }

  const executeItem = (item) => {
    if (!item) {
      return;
    }
    onClose();
    item.run();
  };

  const handleKeyDown = (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev + 1) % filtered.length);
      }
      return;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev - 1 + filtered.length) % filtered.length);
      }
      return;
    }
    if (event.key === 'Enter' && safeActiveIndex >= 0 && !event.nativeEvent?.isComposing) {
      event.preventDefault();
      executeItem(filtered[safeActiveIndex]);
      return;
    }
    // Simple focus trap inside the modal dialog.
    if (event.key === 'Tab' && dialogRef.current) {
      const focusable = dialogRef.current.querySelectorAll(
        'button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
      );
      if (focusable.length === 0) {
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  };

  return (
    <div
      className="cf-palette-backdrop"
      role="presentation"
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        className="cf-palette-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={handleKeyDown}
      >
        <div className="cf-palette-input-row">
          <SearchIcon size={16} />
          <input
            ref={inputRef}
            type="text"
            className="cf-palette-input"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActiveIndex(0);
            }}
            placeholder="Jump to workspace or loaded record..."
            aria-label="Filter commands and loaded records"
          />
          <button
            type="button"
            className="cf-btn cf-btn-ghost cf-btn-sm"
            onClick={onClose}
          >
            Esc
          </button>
        </div>

        <div className="cf-palette-results" role="listbox" aria-label="Available commands">
          {filtered.length === 0 ? (
            <div className="cf-palette-empty">
              No matching commands or loaded records.
            </div>
          ) : (
            filtered.map((item, idx) => {
              const Icon = item.Icon;
              const isSelected = idx === safeActiveIndex;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  className={`cf-palette-item ${isSelected ? 'is-active' : ''}`}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => executeItem(item)}
                >
                  <Icon size={15} />
                  <span className="cf-palette-item-main">
                    <span className="cf-palette-item-label">{item.label}</span>
                    <span className="cf-palette-item-meta">{item.meta}</span>
                  </span>
                  <span className="cf-badge">{item.group}</span>
                </button>
              );
            })
          )}
        </div>
        <div className="cf-palette-footer">
          <span>Searches local commands and currently loaded history records only.</span>
          <span>Arrow keys · Enter · Esc</span>
        </div>
      </div>
    </div>
  );
}
