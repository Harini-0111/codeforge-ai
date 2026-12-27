import { useMemo, useState } from 'react';

const COLUMN_DEFS = [
  { id: 'entry', label: 'Entry / UI', roles: new Set(['entrypoint', 'component', 'template']) },
  { id: 'route', label: 'Routes', roles: new Set(['route']) },
  { id: 'service', label: 'Services', roles: new Set(['service']) },
  { id: 'data', label: 'Models / DB', roles: new Set(['model', 'database']) },
  { id: 'other', label: 'Utils / Config', roles: new Set(['utility', 'config', 'source', 'documentation', 'style', 'test']) },
];

const NODE_W = 164;
const NODE_H = 44;
const COL_GAP = 48;
const ROW_GAP = 14;
const PAD_X = 18;
const PAD_TOP = 38;
const PAD_BOTTOM = 22;

function truncateLabel(label, max = 20) {
  if (!label || label.length <= max) {
    return label;
  }
  return `${label.slice(0, max - 1)}…`;
}

export default function ArchitectureGraph({
  nodes,
  edges,
  truncated,
  selectedFileId,
  onSelectFile,
  searchQuery,
  roleFilter,
  impactData = null,
}) {
  const [zoom, setZoom] = useState(1);
  const [connectedOnly, setConnectedOnly] = useState(true);

  const impactMeta = useMemo(() => {
    if (!impactData) return null;
    const directIds = new Set((impactData.direct_dependents || []).map((d) => d.file_id));
    const indirectIds = new Set((impactData.indirect_dependents || []).map((d) => d.file_id));
    const testIds = new Set(
      (impactData.related_tests || [])
        .filter((t) => t.match_type === 'dependency_connected')
        .map((t) => t.file_id),
    );
    const edgeKeys = new Set(
      (impactData.impact_edges || []).map((e) => `${e.source}->${e.target}`),
    );
    return {
      selectedId: impactData.selected_file?.file_id ?? selectedFileId,
      directIds,
      indirectIds,
      testIds,
      edgeKeys,
    };
  }, [impactData, selectedFileId]);

  const layout = useMemo(() => {
    const q = (searchQuery || '').trim().toLowerCase();
    const visibleIds = new Set();

    const matchesFilter = (n) => {
      if (roleFilter && roleFilter !== 'all' && n.file_role !== roleFilter) {
        return false;
      }
      if (q && !n.file_path.toLowerCase().includes(q) && !n.label.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    };

    const edgeConnected = new Set();
    for (const e of edges) {
      edgeConnected.add(e.source);
      edgeConnected.add(e.target);
    }

    const filteredNodes = nodes.filter((n) => {
      if (!matchesFilter(n)) {
        return false;
      }
      if (connectedOnly && edgeConnected.size > 0 && !edgeConnected.has(n.id) && n.id !== selectedFileId) {
        return false;
      }
      return true;
    });

    for (const n of filteredNodes) {
      visibleIds.add(n.id);
    }

    const columns = COLUMN_DEFS.map((col) => ({
      ...col,
      items: [],
    }));
    for (const n of filteredNodes) {
      const col = columns.find((c) => c.roles.has(n.file_role)) || columns[columns.length - 1];
      col.items.push(n);
    }
    const activeColumns = columns.filter((c) => c.items.length > 0);
    for (const col of activeColumns) {
      col.items.sort((a, b) => {
        if (a.is_entry_point !== b.is_entry_point) return a.is_entry_point ? -1 : 1;
        const degDiff = (b.incoming_count + b.outgoing_count) - (a.incoming_count + a.outgoing_count);
        if (degDiff !== 0) return degDiff;
        return a.file_path.localeCompare(b.file_path);
      });
    }

    const posById = new Map();
    let maxRows = 0;
    activeColumns.forEach((col, colIdx) => {
      const x = PAD_X + colIdx * (NODE_W + COL_GAP);
      col.items.forEach((node, rowIdx) => {
        const y = PAD_TOP + rowIdx * (NODE_H + ROW_GAP);
        posById.set(node.id, { x, y, colIdx });
      });
      if (col.items.length > maxRows) {
        maxRows = col.items.length;
      }
    });

    const visibleEdges = edges.filter((e) => visibleIds.has(e.source) && visibleIds.has(e.target));
    const width = Math.max(480, PAD_X * 2 + activeColumns.length * NODE_W + Math.max(0, activeColumns.length - 1) * COL_GAP);
    const height = Math.max(220, PAD_TOP + PAD_BOTTOM + maxRows * NODE_H + Math.max(0, maxRows - 1) * ROW_GAP);

    const incomingSet = new Set();
    const outgoingSet = new Set();
    if (selectedFileId) {
      for (const e of visibleEdges) {
        if (e.source === selectedFileId) outgoingSet.add(e.target);
        if (e.target === selectedFileId) incomingSet.add(e.source);
      }
    }

    return {
      activeColumns,
      posById,
      visibleNodes: filteredNodes,
      visibleEdges,
      width,
      height,
      incomingSet,
      outgoingSet,
    };
  }, [nodes, edges, searchQuery, roleFilter, connectedOnly, selectedFileId]);

  const edgePath = (e) => {
    const src = layout.posById.get(e.source);
    const tgt = layout.posById.get(e.target);
    if (!src || !tgt) return '';
    const sameCol = src.colIdx === tgt.colIdx;
    if (sameCol) {
      const x = src.x + NODE_W;
      const y1 = src.y + NODE_H / 2;
      const y2 = tgt.y + NODE_H / 2;
      const bend = 28 + Math.min(40, Math.abs(y2 - y1) * 0.14);
      return `M ${x} ${y1} C ${x + bend} ${y1}, ${x + bend} ${y2}, ${x} ${y2}`;
    }
    const goingRight = tgt.x > src.x;
    const x1 = goingRight ? src.x + NODE_W : src.x;
    const x2 = goingRight ? tgt.x : tgt.x + NODE_W;
    const y1 = src.y + NODE_H / 2;
    const y2 = tgt.y + NODE_H / 2;
    const dx = Math.max(36, Math.abs(x2 - x1) * 0.45);
    const cx1 = goingRight ? x1 + dx : x1 - dx;
    const cx2 = goingRight ? x2 - dx : x2 + dx;
    return `M ${x1} ${y1} C ${cx1} ${y1}, ${cx2} ${y2}, ${x2} ${y2}`;
  };

  return (
    <div className="cf-stack" style={{ gap: 'var(--space-3)' }}>
      <div className="cf-graph-toolbar">
        <div className="cf-graph-legend">
          {impactMeta ? (
            <>
              <span className="cf-graph-legend-item">
                <span className="cf-legend-swatch is-direct" /> Direct dependent (d=1)
              </span>
              <span className="cf-graph-legend-item">
                <span className="cf-legend-swatch is-indirect" /> Indirect dependent (d≥2)
              </span>
              <span className="cf-graph-legend-item">
                <span className="cf-legend-swatch is-test" /> Connected test
              </span>
              <span className="cf-graph-legend-item">
                <span className="cf-legend-swatch is-entry" /> Selected / entry
              </span>
            </>
          ) : (
            <>
              <span className="cf-graph-legend-item">
                <span className="cf-legend-swatch is-out" /> Outgoing import
              </span>
              <span className="cf-graph-legend-item">
                <span className="cf-legend-swatch is-in" /> Incoming importer
              </span>
              <span className="cf-graph-legend-item">
                <span className="cf-legend-swatch is-entry" /> Entry point
              </span>
            </>
          )}
        </div>

        <div className="cf-graph-controls">
          <button
            type="button"
            className={`cf-btn cf-btn-sm ${connectedOnly ? 'cf-btn-secondary' : 'cf-btn-ghost'}`}
            onClick={() => setConnectedOnly((prev) => !prev)}
            aria-pressed={connectedOnly}
          >
            {connectedOnly ? 'Connected only' : 'Showing all files'}
          </button>
          <button
            type="button"
            className="cf-btn cf-btn-secondary cf-btn-sm"
            onClick={() => setZoom((z) => Math.max(0.65, Number((z - 0.15).toFixed(2))))}
            aria-label="Zoom out dependency graph"
          >
            −
          </button>
          <span className="cf-editor-meta">{Math.round(zoom * 100)}%</span>
          <button
            type="button"
            className="cf-btn cf-btn-secondary cf-btn-sm"
            onClick={() => setZoom((z) => Math.min(1.6, Number((z + 0.15).toFixed(2))))}
            aria-label="Zoom in dependency graph"
          >
            +
          </button>
          {zoom !== 1 && (
            <button
              type="button"
              className="cf-btn cf-btn-ghost cf-btn-sm"
              onClick={() => setZoom(1)}
            >
              Reset
            </button>
          )}
        </div>
      </div>

      {truncated && (
        <div className="cf-alert cf-alert-warning" role="status">
          Graph limited to the highest-degree modules to keep rendering readable. Use the file explorer below to inspect every indexed file.
        </div>
      )}

      {layout.visibleNodes.length === 0 ? (
        <div className="cf-empty">
          <p className="cf-empty-title">No matching nodes</p>
          <p>
            {edges.length === 0 && connectedOnly
              ? 'No internal dependencies were resolved. Toggle "Connected only" off to show standalone files.'
              : 'Adjust the search query or role filter to view dependency nodes.'}
          </p>
        </div>
      ) : (
        <div className="cf-graph-viewport" role="region" aria-label="Interactive repository dependency graph">
          <svg
            className="cf-graph-svg"
            width={Math.round(layout.width * zoom)}
            height={Math.round(layout.height * zoom)}
            viewBox={`0 0 ${layout.width} ${layout.height}`}
          >
            <defs>
              <marker id="cf-arrow-default" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="var(--border-strong)" />
              </marker>
              <marker id="cf-arrow-out" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="var(--signal-blue)" />
              </marker>
              <marker id="cf-arrow-in" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="var(--success-dot)" />
              </marker>
              <marker id="cf-arrow-direct" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="var(--warning-text)" />
              </marker>
            </defs>

            {layout.activeColumns.map((col, idx) => (
              <text
                key={col.id}
                x={PAD_X + idx * (NODE_W + COL_GAP)}
                y={22}
                className="cf-graph-col-label"
              >
                {col.label} ({col.items.length})
              </text>
            ))}

            {layout.visibleEdges.map((edge) => {
              if (impactMeta) {
                const key = `${edge.source}->${edge.target}`;
                const inImpact = impactMeta.edgeKeys.has(key);
                const isDirectEdge = inImpact && edge.target === impactMeta.selectedId;
                const cls = `cf-graph-edge ${isDirectEdge ? 'is-impact-direct' : inImpact ? 'is-impact-indirect' : 'is-dimmed'}`;
                const marker = isDirectEdge
                  ? 'url(#cf-arrow-direct)'
                  : inImpact
                    ? 'url(#cf-arrow-out)'
                    : 'url(#cf-arrow-default)';
                return (
                  <path
                    key={edge.id}
                    d={edgePath(edge)}
                    className={cls}
                    markerEnd={marker}
                  >
                    <title>{edge.import_raw}</title>
                  </path>
                );
              }
              const isOut = Boolean(selectedFileId && edge.source === selectedFileId);
              const isIn = Boolean(selectedFileId && edge.target === selectedFileId);
              const isDim = Boolean(selectedFileId && !isOut && !isIn);
              const cls = `cf-graph-edge ${isOut ? 'is-outgoing' : ''} ${isIn ? 'is-incoming' : ''} ${isDim ? 'is-dimmed' : ''}`;
              const marker = isOut
                ? 'url(#cf-arrow-out)'
                : isIn
                  ? 'url(#cf-arrow-in)'
                  : 'url(#cf-arrow-default)';
              return (
                <path
                  key={edge.id}
                  d={edgePath(edge)}
                  className={cls}
                  markerEnd={marker}
                >
                  <title>{edge.import_raw}</title>
                </path>
              );
            })}

            {layout.visibleNodes.map((node) => {
              const pos = layout.posById.get(node.id);
              if (!pos) return null;
              const isSelected = impactMeta ? node.id === impactMeta.selectedId : node.id === selectedFileId;
              const isDirect = Boolean(impactMeta?.directIds.has(node.id));
              const isIndirect = Boolean(impactMeta?.indirectIds.has(node.id));
              const isConnectedTest = Boolean(impactMeta?.testIds.has(node.id));
              const isOut = !impactMeta && layout.outgoingSet.has(node.id);
              const isIn = !impactMeta && layout.incomingSet.has(node.id);
              const isDim = impactMeta
                ? (!isSelected && !isDirect && !isIndirect)
                : Boolean(selectedFileId && !isSelected && !isOut && !isIn);
              const cls = [
                'cf-graph-node',
                isSelected ? 'is-selected' : '',
                isDirect ? 'is-impact-direct' : '',
                isIndirect ? 'is-impact-indirect' : '',
                isConnectedTest ? 'is-impact-test' : '',
                isOut ? 'is-outgoing' : '',
                isIn ? 'is-incoming' : '',
                isDim ? 'is-dimmed' : '',
              ].filter(Boolean).join(' ');

              return (
                <g
                  key={node.id}
                  className={cls}
                  transform={`translate(${pos.x}, ${pos.y})`}
                  role="button"
                  tabIndex={0}
                  aria-label={`${node.file_path} (${node.file_role}, ${node.incoming_count} incoming, ${node.outgoing_count} outgoing${isDirect ? ', direct dependent' : isIndirect ? ', indirect dependent' : ''}${isConnectedTest ? ', dependency-connected test' : ''})`}
                  aria-pressed={isSelected}
                  onClick={() => onSelectFile(node.id)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      onSelectFile(node.id);
                    }
                  }}
                >
                  <title>{node.file_path}</title>
                  <rect width={NODE_W} height={NODE_H} rx={8} className="cf-graph-node-rect" />
                  {isConnectedTest ? (
                    <circle cx={NODE_W - 10} cy={10} r={3.5} className="cf-graph-test-dot" />
                  ) : node.is_entry_point ? (
                    <circle cx={NODE_W - 10} cy={10} r={3} className="cf-graph-entry-dot" />
                  ) : null}
                  <text x={10} y={19} className="cf-graph-node-label">
                    {truncateLabel(node.label, 21)}
                  </text>
                  <text x={10} y={34} className="cf-graph-node-meta">
                    {node.file_role} · ↓{node.incoming_count} ↑{node.outgoing_count}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      )}
    </div>
  );
}
