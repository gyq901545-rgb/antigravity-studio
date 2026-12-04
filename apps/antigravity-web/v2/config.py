"""Central configuration for Antigravity Web v2 (A1B2 user decisions)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

V2_ROOT = Path(__file__).resolve().parent
LEGACY_ROOT = V2_ROOT.parent
_DEFAULT_DATA_DIR = (
    os.environ.get("AGWEB_DATA_DIR")
    or os.environ.get("AGY_STATE_DIR")
    or os.environ.get("STATE_DIRECTORY")
    or "/root/.antigravity-web"
)
DATA_DIR = Path(_DEFAULT_DATA_DIR)
LEDGER_DB_PATH = Path(os.environ.get("AGWEB_V2_LEDGER_DB", str(DATA_DIR / "ledger_v2.db")))

# User-approved architecture policies (A1B2)
NETWORK_MODE = os.environ.get("AGWEB_NETWORK_MODE", "A1_VPS_HTTPS_WEBPUSH")
# Legacy callers retain this name, but per-run B1/B2 settings no longer override
# the owner-managed operation_permissions.json shared by every runtime.
UNATTENDED_POLICY = "OWNER_STANDING_AUTHORIZATION"

# Memory & I/O safety caps for 1.4-2.0G available RAM mobile container
WRITER_QUEUE_MAXSIZE = 256
DELTA_COALESCE_MS = 50
DELTA_MAX_BYTES_PER_FLUSH = 32 * 1024
TOOL_OUTPUT_INLINE_MAX_BYTES = 16 * 1024
WAL_CHECKPOINT_EVENT_THRESHOLD = 128

# Shadow Git forbidden roots (prevent accidental full-home scan)
SHADOW_GIT_BLACKLIST = frozenset({
    "/",
    "/root",
    str(Path.home().resolve()),
})


def ensure_legacy_kernel_on_path() -> Path:
    """Expose the battle-tested 18k-line sync kernel without copying or modifying r15."""
    s = str(LEGACY_ROOT)
    if s not in sys.path:
        sys.path.insert(0, s)
    return LEGACY_ROOT
