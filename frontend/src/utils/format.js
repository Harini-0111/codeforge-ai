export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000';

export function buildSnippet(text, maxLength = 80) {
  if (!text) {
    return '';
  }
  const trimmed = text.replace(/\s+/g, ' ').trim();
  if (trimmed.length <= maxLength) {
    return trimmed;
  }
  return `${trimmed.slice(0, maxLength - 3)}...`;
}

export function formatTimestamp(value) {
  if (!value) {
    return '';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString();
}

export function parseProjectReview(raw) {
  if (!raw) {
    return null;
  }
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function formatConfidence(value) {
  if (typeof value !== 'number') {
    return '';
  }
  return `${Math.round(value * 100)}%`;
}

export function extractActiveAnalysis(data) {
  if (!data || typeof data.id !== 'number') {
    return null;
  }
  return {
    id: data.id,
    project_name: data.project_map?.project_name || data.project_name || `Analysis #${data.id}`,
    source_type: data.source_type || null,
    source_locator: data.source_locator || null,
    source_ref: data.source_ref || null,
    source_commit: data.source_commit || null,
  };
}

export function formatSourceLabel(item) {
  if (!item) {
    return 'Local';
  }
  if (item.source_type === 'github') {
    const commit = item.source_commit ? ` · ${item.source_commit.substring(0, 7)}` : '';
    const ref = item.source_ref ? ` · ${item.source_ref}` : '';
    return `${item.source_locator || 'GitHub'}${ref}${commit}`;
  }
  if (item.source_type === 'zip') {
    return item.source_locator || 'ZIP archive';
  }
  return 'Local directory';
}

export function formatSourceTypeBadge(sourceType) {
  if (sourceType === 'github') {
    return 'GitHub';
  }
  if (sourceType === 'zip') {
    return 'ZIP';
  }
  return 'Local';
}

export function splitSubmittedLines(code) {
  if (!code) {
    return [];
  }
  let normalized = code.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  if (normalized.endsWith('\n')) {
    normalized = normalized.slice(0, -1);
  }
  return normalized ? normalized.split('\n') : [''];
}
