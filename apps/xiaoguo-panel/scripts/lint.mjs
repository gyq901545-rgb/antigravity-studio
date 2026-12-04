#!/usr/bin/env node
/**
 * Zero-dependency static linter & security invariant checker for xiaoguo-panel.
 * Validates: JS/MJS syntax (`node --check`), JSON syntax, zero DOM XSS sinks (`innerHTML` / `dangerouslySetInnerHTML`),
 * audited ECharts tooltip HTML boundary, and zero credential file references (`providers.json`, `token.txt`, OAuth tokens).
 */

import { spawnSync } from 'node:child_process';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { extname, join, relative } from 'node:path';

const ROOT = process.cwd();
const IGNORE_DIRS = new Set(['.git', 'node_modules', 'coverage', 'dist', '.vite', 'playwright-report', 'test-results']);

function walkFiles(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (IGNORE_DIRS.has(name)) continue;
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) walkFiles(full, out);
    else out.push(full);
  }
  return out;
}

const files = walkFiles(ROOT);
const errors = [];

const jsFiles = files.filter((f) => ['.mjs', '.js'].includes(extname(f)));
for (const file of jsFiles) {
  const res = spawnSync(process.execPath, ['--check', file], { encoding: 'utf8' });
  if (res.status !== 0) {
    errors.push(`Syntax check failed in ${relative(ROOT, file)}: ${res.stderr.trim()}`);
  }
}

const tsFiles = files.filter((f) => ['.ts', '.tsx'].includes(extname(f)));
const jsonFiles = files.filter((f) => extname(f) === '.json' && !f.endsWith('package-lock.json'));
for (const file of jsonFiles) {
  try {
    JSON.parse(readFileSync(file, 'utf8'));
  } catch (err) {
    errors.push(`Invalid JSON in ${relative(ROOT, file)}: ${err.message}`);
  }
}

const codeFiles = [...jsFiles, ...tsFiles].filter((f) => !relative(ROOT, f).startsWith('scripts/'));
const FORBIDDEN_PATTERNS = [
  { re: /\.(?:innerHTML|outerHTML)\s*=/, msg: 'Unsafe DOM HTML assignment (use DOM textNode / Preact JSX)' },
  { re: /\.insertAdjacentHTML\s*\(/, msg: 'Unsafe insertAdjacentHTML usage' },
  { re: /dangerouslySetInnerHTML/, msg: 'Forbidden dangerouslySetInnerHTML usage' },
  { re: /\beval\s*\(/, msg: 'Forbidden eval() call' },
  { re: /new\s+Function\s*\(/, msg: 'Forbidden dynamic Function() constructor' },
  { re: /providers\.json|token\.txt|antigravity-oauth-token/, msg: 'Forbidden credential filename reference in source' },
];

for (const file of codeFiles) {
  const rel = relative(ROOT, file);
  const lines = readFileSync(file, 'utf8').split('\n');
  lines.forEach((line, idx) => {
    const trimmed = line.trim();
    if (trimmed.startsWith('//') || trimmed.startsWith('*') || trimmed.startsWith('/*')) return;
    for (const rule of FORBIDDEN_PATTERNS) {
      if (rule.re.test(line)) {
        errors.push(`${rel}:${idx + 1} - ${rule.msg}`);
      }
    }
    // Enforce that raw HTML string templates for ECharts tooltips live ONLY in charts/tooltip.ts
    if (rel.startsWith('src/ui/src/') && rel !== 'src/ui/src/charts/tooltip.ts' && !rel.endsWith('.test.ts') && !rel.endsWith('.test.tsx')) {
      if (/`[^`]*<(?:div|span|table|tr|td|b|strong|br)\b/i.test(line)) {
        errors.push(`${rel}:${idx + 1} - Raw HTML string template outside audited charts/tooltip.ts`);
      }
    }
  });
}

if (errors.length > 0) {
  for (const e of errors) console.error(`[lint] FAIL: ${e}`);
  process.exit(1);
}

console.log(`[lint] PASS (${jsFiles.length} JS/MJS, ${tsFiles.length} TS/TSX, ${jsonFiles.length} JSON verified; zero XSS sinks or credential references)`);
