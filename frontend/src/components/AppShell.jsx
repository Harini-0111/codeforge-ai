import { useEffect, useRef, useState } from 'react';
import gsap from 'gsap';
import { useGSAP } from '@gsap/react';
import Sidebar from './Sidebar';
import WorkspaceHeader from './WorkspaceHeader';

gsap.registerPlugin(useGSAP);

export default function AppShell({
  activeView,
  onSelectView,
  title,
  subtitle,
  activeAnalysis,
  onOpenCommandPalette,
  theme = 'dark',
  onToggleTheme,
  children,
}) {
  const [isCollapsed, setIsCollapsed] = useState(false);
  const [isMobileOpen, setIsMobileOpen] = useState(false);
  const contentRef = useRef(null);
  const mobileMenuBtnRef = useRef(null);
  const mobileCloseBtnRef = useRef(null);
  const wasMobileOpenRef = useRef(false);

  useEffect(() => {
    if (isMobileOpen) {
      wasMobileOpenRef.current = true;
      mobileCloseBtnRef.current?.focus();
    } else if (wasMobileOpenRef.current) {
      wasMobileOpenRef.current = false;
      mobileMenuBtnRef.current?.focus();
    }
  }, [isMobileOpen]);

  useEffect(() => {
    if (!isMobileOpen) {
      return undefined;
    }
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        setIsMobileOpen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isMobileOpen]);

  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
  }, [activeView]);

  useGSAP(
    () => {
      if (!contentRef.current) {
        return undefined;
      }
      const mm = gsap.matchMedia();
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap.fromTo(
          contentRef.current,
          { opacity: 0.78, y: 5 },
          { opacity: 1, y: 0, duration: 0.18, ease: 'power2.out', clearProps: 'transform,opacity' },
        );
      });
      return () => mm.revert();
    },
    { scope: contentRef, dependencies: [activeView] },
  );

  return (
    <div className="cf-shell">
      <Sidebar
        activeView={activeView}
        onSelectView={onSelectView}
        isCollapsed={isCollapsed}
        onToggleCollapse={() => setIsCollapsed((prev) => !prev)}
        isMobileOpen={isMobileOpen}
        onCloseMobile={() => setIsMobileOpen(false)}
        closeBtnRef={mobileCloseBtnRef}
        theme={theme}
        onToggleTheme={onToggleTheme}
      />
      <div className="cf-main">
        <WorkspaceHeader
          title={title}
          subtitle={subtitle}
          activeAnalysis={activeAnalysis}
          isMobileMenuOpen={isMobileOpen}
          onOpenMobileMenu={() => setIsMobileOpen(true)}
          mobileMenuBtnRef={mobileMenuBtnRef}
          onOpenProjects={() => onSelectView('projects')}
          onOpenCommandPalette={onOpenCommandPalette}
        />
        <main ref={contentRef} className="cf-content">
          {children}
        </main>
      </div>
    </div>
  );
}
