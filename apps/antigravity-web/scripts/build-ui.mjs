#!/usr/bin/env node
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import * as esbuild from 'esbuild';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, '..');

const BUNDLE_NAME_RE = /^app-studio\.[0-9a-f]{8}\.js$/;
const HTML_BUNDLE_SRC_RE = /(<script\b[^>]*\bsrc=["'])\/static\/app-studio(?:\.[0-9a-f]{8}|\.__AGY_STUDIO_HASH__|\.bundle)\.js(?:\?v=[A-Za-z0-9_.-]+)?(["'][^>]*><\/script>)/;

function parseArgs(argv) {
  const opts = {
    watch: false,
    watchOnce: false,
    entry: path.join(REPO_ROOT, 'frontend/src/boot.js'),
    staticDir: path.join(REPO_ROOT, 'static'),
    htmlPath: path.join(REPO_ROOT, 'index.html'),
    syncHtml: true,
    keep: 5, // keep current + up to 4 previous hashed bundles
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--watch') opts.watch = true;
    else if (a === '--watch-once') { opts.watch = true; opts.watchOnce = true; }
    else if (a === '--no-sync-html') opts.syncHtml = false;
    else if (a === '--entry' && argv[i + 1]) opts.entry = path.resolve(argv[++i]);
    else if (a === '--static-dir' && argv[i + 1]) opts.staticDir = path.resolve(argv[++i]);
    else if (a === '--html' && argv[i + 1]) opts.htmlPath = path.resolve(argv[++i]);
    else if (a === '--keep' && argv[i + 1]) opts.keep = Math.max(1, parseInt(argv[++i], 10) || 5);
  }
  return opts;
}

function sha256Hex(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex');
}

function atomicWrite(stagingDir, targetPath, content) {
  fs.mkdirSync(stagingDir, { recursive: true });
  fs.mkdirSync(path.dirname(targetPath), { recursive: true });
  const base = path.basename(targetPath);
  const tmpPath = path.join(
    stagingDir,
    `${base}.${process.pid}.${Date.now()}.${crypto.randomBytes(4).toString('hex')}.tmp`,
  );
  const buf = Buffer.isBuffer(content) ? content : Buffer.from(content, 'utf8');
  const expectedHash = sha256Hex(buf);
  fs.writeFileSync(tmpPath, buf);
  const written = fs.readFileSync(tmpPath);
  if (written.length !== buf.length || sha256Hex(written) !== expectedHash) {
    try { fs.unlinkSync(tmpPath); } catch {}
    throw new Error(`Staging verification failed for ${targetPath}`);
  }
  fs.renameSync(tmpPath, targetPath);
}

function buildOptions(entry) {
  return {
    entryPoints: [entry],
    bundle: true,
    minify: false,
    format: 'iife',
    target: ['es2020', 'safari15'],
    charset: 'utf8',
    sourcemap: false,
    write: false,
    logLevel: 'silent',
  };
}

function pruneOldBundles(staticDir, currentFilename, keepTotal) {
  const entries = fs.readdirSync(staticDir)
    .filter((name) => BUNDLE_NAME_RE.test(name) && name !== currentFilename)
    .map((name) => {
      const fullPath = path.join(staticDir, name);
      const st = fs.statSync(fullPath);
      return { name, fullPath, mtimeMs: st.mtimeMs };
    })
    .sort((a, b) => b.mtimeMs - a.mtimeMs);

  const keepOlder = Math.max(0, keepTotal - 1);
  const removed = [];
  for (const old of entries.slice(keepOlder)) {
    try {
      fs.unlinkSync(old.fullPath);
      removed.push(old.name);
    } catch {}
  }
  return removed;
}

function syncIndexHtml(htmlPath, stagingDir, bundleUrl) {
  if (!htmlPath || !fs.existsSync(htmlPath)) return false;
  const orig = fs.readFileSync(htmlPath, 'utf8');
  if (!HTML_BUNDLE_SRC_RE.test(orig)) return false;
  const next = orig.replace(HTML_BUNDLE_SRC_RE, `$1${bundleUrl}$2`);
  if (next === orig) return false;
  atomicWrite(stagingDir, htmlPath, next);
  return true;
}

async function runProdBuild(opts) {
  if (!fs.existsSync(opts.entry)) {
    throw new Error(`Entry file not found: ${opts.entry}`);
  }
  const result = await esbuild.build(buildOptions(opts.entry));
  if (!result.outputFiles || !result.outputFiles.length) {
    throw new Error('esbuild produced no output files');
  }
  const buf = Buffer.from(result.outputFiles[0].contents);
  if (!buf.length) {
    throw new Error('esbuild produced empty output');
  }

  const hash = sha256Hex(buf).slice(0, 8);
  const filename = `app-studio.${hash}.js`;
  const relFile = `static/${filename}`;
  const url = `/${relFile}`;
  const stagingDir = path.join(opts.staticDir, '.staging');
  const finalBundlePath = path.join(opts.staticDir, filename);
  const manifestPath = path.join(opts.staticDir, 'app-studio.manifest.json');

  // 1. Atomic write hashed bundle via staging dir
  atomicWrite(stagingDir, finalBundlePath, buf);

  // 2. Atomic update manifest pointer after bundle is safely in place
  const manifest = {
    entry: path.relative(REPO_ROOT, opts.entry).split(path.sep).join('/'),
    file: relFile,
    filename,
    url,
    hash,
    bytes: buf.length,
    builtAt: new Date().toISOString(),
  };
  atomicWrite(stagingDir, manifestPath, JSON.stringify(manifest, null, 2) + '\n');

  // 3. Optionally keep index.html pointer aligned for direct static/test reads
  const htmlSynced = opts.syncHtml ? syncIndexHtml(opts.htmlPath, stagingDir, url) : false;

  // 4. Prune expired older hashed bundles while retaining recent ones for open tabs
  const removed = pruneOldBundles(opts.staticDir, filename, opts.keep);

  // Clean up empty staging dir if possible
  try {
    if (fs.existsSync(stagingDir) && fs.readdirSync(stagingDir).length === 0) {
      fs.rmdirSync(stagingDir);
    }
  } catch {}

  console.log(JSON.stringify({
    mode: 'build',
    file: relFile,
    hash,
    bytes: buf.length,
    htmlSynced,
    pruned: removed,
  }));
}

async function runDevWatch(opts) {
  if (!fs.existsSync(opts.entry)) {
    throw new Error(`Entry file not found: ${opts.entry}`);
  }
  const devDir = path.join(opts.staticDir, '.dev');
  fs.mkdirSync(devDir, { recursive: true });
  const devOutFile = path.join(devDir, 'app-studio.dev.js');
  const devManifestFile = path.join(devDir, 'app-studio.dev.manifest.json');

  const writeDevManifest = (buildResult) => {
    if (!buildResult || (buildResult.errors && buildResult.errors.length)) return;
    if (!fs.existsSync(devOutFile)) return;
    const buf = fs.readFileSync(devOutFile);
    const hash = sha256Hex(buf).slice(0, 8);
    const meta = {
      mode: 'dev',
      file: 'static/.dev/app-studio.dev.js',
      url: '/static/.dev/app-studio.dev.js',
      hash,
      bytes: buf.length,
      builtAt: new Date().toISOString(),
    };
    fs.writeFileSync(devManifestFile, JSON.stringify(meta, null, 2) + '\n');
    console.log(`[watch] rebuilt static/.dev/app-studio.dev.js (${hash}, ${buf.length} bytes)`);
  };

  const devOpts = {
    ...buildOptions(opts.entry),
    write: true,
    outfile: devOutFile,
    logLevel: 'info',
    plugins: [{
      name: 'agweb-dev-manifest',
      setup(build) {
        build.onEnd((result) => writeDevManifest(result));
      },
    }],
  };

  if (opts.watchOnce) {
    await esbuild.build(devOpts);
    return;
  }

  const ctx = await esbuild.context(devOpts);
  await ctx.watch();
  console.log(`[watch] watching ${opts.entry} -> ${devOutFile} (production bundles untouched)`);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.watch) {
    await runDevWatch(opts);
  } else {
    await runProdBuild(opts);
  }
}

main().catch((err) => {
  console.error('[build-ui] ERROR:', err && err.stack ? err.stack : err);
  process.exit(1);
});
