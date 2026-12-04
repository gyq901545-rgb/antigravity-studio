/**
 * Suppress only Node's `ExperimentalWarning` for built-in `node:sqlite` while preserving all other warnings.
 * Imported first in CLI / worker entrypoints before any module loads `node:sqlite`.
 */
const origEmit = process.emit;
process.emit = function filteredEmit(event, ...args) {
  if (
    event === 'warning'
    && args[0]?.name === 'ExperimentalWarning'
    && /SQLite/i.test(String(args[0]?.message || ''))
  ) {
    return false;
  }
  return origEmit.apply(this, [event, ...args]);
};
