/**
 * Auto-discovery for Antigravity multi-slot directories (`~/.gemini/antigravity-cli*`,
 * `~/.gemini/antigravity`, `~/.gemini/antigravity-ide`) and optional Relay gateway (`~/.antigravity-web`).
 * Zero credential files are ever opened or read.
 */

import { existsSync, readdirSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { basename, join, resolve } from 'node:path';

/**
 * Discover all available Antigravity slots and optional Relay data source.
 * @param {object} [opts]
 * @param {string} [opts.geminiRoot]
 * @param {string} [opts.relayDir]
 * @param {boolean} [opts.disableRelay]
 * @returns {{ slots: Array<{ id: string, dir: string, surface: string, hasConversations: boolean, hasBrain: boolean, isCurrentHost: boolean }>, relay: { id: string, dir: string, hasTranscriptsDb: boolean, hasOfficialUsageDb: boolean } | null }}
 */
export function discoverSources(opts = {}) {
  const geminiRoot = resolve(opts.geminiRoot || process.env.AGY_GEMINI_ROOT || join(homedir(), '.gemini'));
  const hostAppDir = resolveCurrentHostAppDir();
  const hostReal = hostAppDir && existsSync(hostAppDir) ? safeRealPath(hostAppDir) : '';

  const slots = [];
  const seenDirs = new Set();

  if (existsSync(geminiRoot)) {
    const entries = readdirSync(geminiRoot, { withFileTypes: true })
      .filter((d) => d.isDirectory() && isAntigravityDirName(d.name))
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));

    for (const ent of entries) {
      const fullDir = join(geminiRoot, ent.name);
      const real = safeRealPath(fullDir);
      if (seenDirs.has(real)) continue;
      seenDirs.add(real);

      const hasConversations = existsSync(join(fullDir, 'conversations'));
      const hasBrain = existsSync(join(fullDir, 'brain'));
      if (!hasConversations && !hasBrain) continue;

      slots.push({
        id: formatSlotId(ent.name),
        dir: fullDir,
        surface: ent.name,
        hasConversations,
        hasBrain,
        isCurrentHost: Boolean(hostReal && real === hostReal),
      });
    }
  }

  let relay = null;
  const disableRelay = Boolean(opts.disableRelay ?? (process.env.XIAOGUO_DISABLE_RELAY === '1'));
  if (!disableRelay) {
    const relayDir = resolve(opts.relayDir || process.env.XIAOGUO_RELAY_DIR || join(homedir(), '.antigravity-web'));
    if (existsSync(relayDir)) {
      const transcriptsDb = join(relayDir, 'transcripts.db');
      const officialUsageDb = join(relayDir, 'official_usage.db');
      const hasTranscriptsDb = existsSync(transcriptsDb);
      const hasOfficialUsageDb = existsSync(officialUsageDb);
      if (hasTranscriptsDb || hasOfficialUsageDb) {
        relay = {
          id: 'relay',
          dir: relayDir,
          transcriptsDb: hasTranscriptsDb ? transcriptsDb : '',
          officialUsageDb: hasOfficialUsageDb ? officialUsageDb : '',
          hasTranscriptsDb,
          hasOfficialUsageDb,
        };
      }
    }
  }

  return { slots, relay };
}

function isAntigravityDirName(name) {
  return name === 'antigravity' || name === 'antigravity-ide' || name === 'antigravity-cli' || /^antigravity-cli-slot\d+$/i.test(name);
}

function formatSlotId(dirName) {
  if (dirName === 'antigravity-cli') return 'slot-1';
  const m = dirName.match(/^antigravity-cli-slot(\d+)$/i);
  if (m) return `slot-${m[1]}`;
  if (dirName === 'antigravity') return 'desktop';
  if (dirName === 'antigravity-ide') return 'ide';
  return dirName;
}

function resolveCurrentHostAppDir() {
  const explicit = process.env.ANTIGRAVITY_APP_DATA_DIR;
  if (explicit) return explicit;
  const execDir = process.env.ANTIGRAVITY_EXECUTABLE_DATA_DIR;
  if (execDir) {
    let cur = execDir;
    for (let i = 0; i < 6; i++) {
      if (basename(cur) === 'sidecar_data') {
        return resolve(cur, '..');
      }
      const parent = resolve(cur, '..');
      if (parent === cur) break;
      cur = parent;
    }
  }
  return '';
}

function safeRealPath(p) {
  try {
    return realpathSync(p);
  } catch {
    return resolve(p);
  }
}
