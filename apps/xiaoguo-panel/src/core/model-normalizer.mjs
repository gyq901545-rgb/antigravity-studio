/**
 * Model name normalization & pricing resolution.
 * Strips internal A/B test suffixes (`-tiered`, `-trial`, `-safety-le`, `-c/-d/-w`)
 * and normalizes Relay provider prefixes (e.g. `wanjia · gpt-6.1-sol`).
 */

import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const DEFAULT_CATALOG_PATH = join(HERE, '..', '..', 'pricing-catalog.json');

let cachedCatalog = null;

export function loadPricingCatalog(catalogPath = DEFAULT_CATALOG_PATH) {
  if (cachedCatalog && catalogPath === DEFAULT_CATALOG_PATH) return cachedCatalog;
  try {
    const raw = JSON.parse(readFileSync(catalogPath, 'utf8'));
    if (catalogPath === DEFAULT_CATALOG_PATH) cachedCatalog = raw;
    return raw;
  } catch {
    return { models: {}, familyDefaults: {} };
  }
}

/**
 * Normalize model ID & optional display name into canonical ID, short label, provider, and family.
 * @param {string} rawModel
 * @param {string} [displayName='']
 * @returns {{ canonicalId: string, label: string, family: string, provider: string, effort: string }}
 */
export function normalizeModel(rawModel, displayName = '') {
  const original = String(rawModel || displayName || '').trim();
  if (!original) {
    return { canonicalId: 'unknown', label: 'Unknown Model', family: 'Other', provider: '', effort: '' };
  }

  let provider = '';
  let core = original;
  // Relay models often carry a provider prefix like "wanjia · gpt-6.1-sol" or "provider/model"
  const dotIdx = core.indexOf('·');
  if (dotIdx !== -1) {
    provider = core.slice(0, dotIdx).trim();
    core = core.slice(dotIdx + 1).trim();
  } else if (core.includes('/') && !core.startsWith('MODEL_')) {
    const slashIdx = core.indexOf('/');
    provider = core.slice(0, slashIdx).trim();
    core = core.slice(slashIdx + 1).trim();
  }

  let effort = '';
  const effortMatch = (displayName || core).match(/\((XHigh|High|Medium|Low|Thinking)\)/i);
  if (effortMatch) effort = effortMatch[1];

  const lower = core.toLowerCase();
  let family = 'Other';
  if (lower.includes('claude') || lower.includes('opus') || lower.includes('sonnet') || lower.includes('haiku')) {
    family = 'Claude';
  } else if (lower.includes('gpt') || lower.includes('openai') || lower.includes('o1') || lower.includes('o3') || lower.includes('o4')) {
    family = 'GPT';
  } else if (lower.includes('deepseek')) {
    family = 'DeepSeek';
  } else if (lower.includes('gemini') || lower.includes('orchestrator') || lower.includes('hydrogen') || lower.includes('neon') || lower.includes('argon') || lower.includes('carbon') || lower.includes('flash')) {
    family = 'Gemini';
  }

  let cleaned = lower
    .replace(/\s*\((?:xhigh|high|medium|low|thinking)\)\s*/gi, '')
    .replace(/[_\s]+/g, '-')
    .replace(/-(?:tiered-high|tiered-low|tiered|safety-le|trial|high-control|disabled|b|f|c|d|w)$/i, '')
    .replace(/-(?:xhigh|high|medium|low|thinking)$/i, '')
    .replace(/-(\d+)-(\d+)(?=-|$)/g, '-$1.$2')
    .replace(/-+/g, '-')
    .replace(/^-|-$/g, '');

  if (cleaned.startsWith('gemini-flash-')) {
    cleaned = cleaned.replace('gemini-flash-', 'gemini-') + '-flash';
  }

  // Handle known placeholder names gracefully
  if (/^model-placeholder-m532$/i.test(cleaned)) {
    cleaned = 'gemini-4-neon';
    family = 'Gemini';
  }

  const label = formatModelLabel(cleaned, displayName, provider);
  return {
    canonicalId: cleaned || 'unknown',
    label,
    family,
    provider,
    effort,
  };
}

function formatModelLabel(canonicalId, displayName, provider) {
  if (canonicalId.includes('worker')) return 'Flash Worker';
  if (canonicalId.includes('orchestrator')) {
    if (canonicalId.includes('argon')) return 'Orchestrator (Argon)';
    if (canonicalId.includes('carbon')) return 'Orchestrator (Carbon)';
    if (canonicalId.includes('neon')) return 'Orchestrator (Neon)';
    if (canonicalId.includes('opus')) return 'Orchestrator (Opus)';
    return 'Orchestrator';
  }

  let baseLabel = '';
  if (displayName && !/^MODEL_PLACEHOLDER_/i.test(displayName)) {
    baseLabel = displayName
      .replace(/^[^·]+·\s*/, '')
      .replace(/\s*\((?:XHigh|High|Medium|Low|Thinking)\)\s*/gi, '')
      .trim();
  }
  if (!baseLabel) {
    baseLabel = canonicalId
      .split('-')
      .filter((p) => p && p !== 'agy')
      .map((p) => {
        if (p === 'gpt' || p === 'oss') return p.toUpperCase();
        if (/\d/.test(p)) return p;
        return p.charAt(0).toUpperCase() + p.slice(1);
      })
      .join(' ');
  }

  return provider ? `${provider} · ${baseLabel}` : baseLabel;
}

/**
 * Resolve per-1M pricing and default compaction limit for a model.
 * @param {string} rawModel
 * @param {string} [displayName='']
 * @param {object} [catalog]
 */
export function resolveModelPricing(rawModel, displayName = '', catalog = loadPricingCatalog()) {
  const norm = normalizeModel(rawModel, displayName);
  const models = catalog.models || {};
  let entry = models[norm.canonicalId];

  if (!entry) {
    for (const [key, val] of Object.entries(models)) {
      if (norm.canonicalId.includes(key) || key.includes(norm.canonicalId)) {
        entry = val;
        break;
      }
    }
  }

  if (!entry) {
    const familyDefaults = catalog.familyDefaults || {};
    entry = familyDefaults[norm.family] || familyDefaults.Other || { input: 1.5, cache: 0.15, output: 7.5, compactionLimit: 256000 };
  }

  return {
    ...norm,
    inputPer1M: Number(entry.input) || 0,
    cachePer1M: Number(entry.cache) || 0,
    outputPer1M: Number(entry.output) || 0,
    defaultCompactionLimit: Number(entry.compactionLimit) || 256000,
  };
}

/**
 * Compute USD cost and prompt-cache savings for a token bundle.
 */
export function computeTokenCost({ inputUncached = 0, cacheRead = 0, output = 0 }, pricing) {
  const inCost = (inputUncached / 1e6) * pricing.inputPer1M;
  const cacheCost = (cacheRead / 1e6) * pricing.cachePer1M;
  const outCost = (output / 1e6) * pricing.outputPer1M;
  const totalUsd = inCost + cacheCost + outCost;
  const uncachedBaseline = ((inputUncached + cacheRead) / 1e6) * pricing.inputPer1M + outCost;
  const savedUsd = Math.max(0, uncachedBaseline - totalUsd);
  return { totalUsd, savedUsd };
}
