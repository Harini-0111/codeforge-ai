/**
 * SpotlightCard — adapted from React Bits (https://github.com/DavidHDev/react-bits)
 * License: MIT + Commons Clause (see frontend/docs/DESIGN_SOURCES.md).
 *
 * Restrained neutral radial hover highlight for light/dark developer surfaces.
 * Automatically disabled when prefers-reduced-motion: reduce is active.
 */
import { useRef } from 'react';
import '../styles/SpotlightCard.css';

export default function SpotlightCard({
  children,
  className = '',
  spotlightColor = 'rgba(37, 99, 235, 0.08)',
  ...props
}) {
  const cardRef = useRef(null);

  const handleMouseMove = (event) => {
    const node = cardRef.current;
    if (!node) {
      return;
    }
    const rect = node.getBoundingClientRect();
    node.style.setProperty('--spotlight-x', `${event.clientX - rect.left}px`);
    node.style.setProperty('--spotlight-y', `${event.clientY - rect.top}px`);
    node.style.setProperty('--spotlight-color', spotlightColor);
  };

  return (
    <div
      ref={cardRef}
      onMouseMove={handleMouseMove}
      className={`cf-spotlight-card ${className}`.trim()}
      {...props}
    >
      <div className="cf-spotlight-content">{children}</div>
    </div>
  );
}
