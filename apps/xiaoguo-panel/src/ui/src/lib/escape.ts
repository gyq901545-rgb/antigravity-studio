/** Strict HTML entity escaping (used by the single audited ECharts tooltip helper). */
export function escapeHtml(input: unknown): string {
  return String(input ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Validate `?return=` back-navigation target against open redirects.
 * Accepts ONLY same-origin root-relative paths starting with a single `/` (rejects `//evil.com`, `https://`, `javascript:`).
 */
export function safeReturnPath(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = String(raw).trim();
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || /^\/\\/.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed, 'http://localhost');
    if (parsed.origin !== 'http://localhost') return null;
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return null;
  }
}
