"""Explicitly started/stopped background observers for transcripts, code/UI versions, and ACP warmup.

Zero import-time side effects: no background threads are created on import or construction.
Never imports ``server``.
"""
import os
import threading

from services import acp_client, event_hub, session_service, transcript_repo

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_WATCH_UI_FILES = (
    "index.html", "index_classic.html", "static/base.css", "static/themes.css", "static/math-render.js",
    "static/usage-ledger.js", "static/task-spaces.js", "static/model-dispatch.js",
    "static/model-selection.js", "static/account-quota.js",
    "static/artifact-preview.js", "static/sw.js",
    "static/app-studio.manifest.json",
    "static/studio/studio.css", "static/studio/studio-ui.js",
)


def _discover_watch_srv_files(base_dir=HERE):
    found = []
    try:
        for entry in sorted(os.listdir(base_dir)):
            if entry.endswith(".py") and not entry.startswith("."):
                fp = os.path.join(base_dir, entry)
                if os.path.isfile(fp):
                    found.append(entry)
    except OSError:
        pass
    if os.path.isfile(os.path.join(base_dir, "operation_permissions.json")):
        found.append("operation_permissions.json")
    for sub in ("relay", "services", "routes", "v2/engine"):
        sub_dir = os.path.join(base_dir, sub)
        if not os.path.isdir(sub_dir):
            continue
        try:
            for entry in sorted(os.listdir(sub_dir)):
                if entry.endswith(".py") and not entry.startswith("."):
                    fp = os.path.join(sub_dir, entry)
                    if os.path.isfile(fp):
                        found.append(f"{sub}/{entry}")
        except OSError:
            pass
    handoff_rel = "v2/ledger/handoff.py"
    if os.path.isfile(os.path.join(base_dir, handoff_rel)):
        found.append(handoff_rel)
    return tuple(sorted(set(found)))


def _max_mtime(names, base_dir=HERE):
    best = 0
    for nm in names:
        fp = os.path.join(base_dir, nm)
        try:
            mt = int(os.path.getmtime(fp))
            if mt > best:
                best = mt
        except Exception:
            pass
    return best


def _files_signature(names, base_dir=HERE):
    sig = []
    for nm in sorted(set(names)):
        fp = os.path.join(base_dir, nm)
        try:
            st = os.stat(fp)
            sig.append((nm, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((nm, None, None))
    return tuple(sig)


class RuntimeObservers:
    """Explicitly managed background observer threads for version drift, async transcripts, and ACP warmup."""

    def __init__(
        self,
        events,
        acp=None,
        *,
        base_dir=HERE,
        watch_ui_files=_WATCH_UI_FILES,
        boot_srv_sig=None,
        boot_ui_sig=None,
        poll_interval=2.0,
    ):
        self._events = events
        self._acp = acp
        self._base_dir = base_dir
        self._watch_ui_files = tuple(watch_ui_files)
        self._boot_srv_sig = boot_srv_sig
        self._boot_ui_sig = boot_ui_sig
        self._poll_interval = max(0.05, float(poll_interval))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = None
        self._last_reload_pushed = False

    def is_running(self):
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self):
        """Start background version & transcript observer thread (idempotent)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            if self._boot_srv_sig is None:
                self._boot_srv_sig = _files_signature(
                    _discover_watch_srv_files(self._base_dir), self._base_dir
                )
            if self._boot_ui_sig is None:
                self._boot_ui_sig = _files_signature(self._watch_ui_files, self._base_dir)
            self._stop_event.clear()
            th = threading.Thread(
                target=self._watch_loop,
                name="agweb-runtime-observer",
                daemon=True,
            )
            self._thread = th
            th.start()
            return True

    def stop(self, timeout=3.0):
        """Stop background observer thread cleanly (idempotent)."""
        with self._lock:
            self._stop_event.set()
            th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=timeout)
        with self._lock:
            if self._thread is th and (th is None or not th.is_alive()):
                self._thread = None
        return True

    def warm_acp_models(self):
        acp = self._acp if self._acp is not None else acp_client.ACP
        if acp is None:
            return False
        try:
            if getattr(acp, "ready", False) and not getattr(acp, "logged_out", False) and not getattr(acp, "models", None):
                acp.ensure_models_async()
                return True
        except Exception:
            pass
        return False

    def poll_once(self):
        """Run a single observation pass (useful for deterministic testing)."""
        cur_subs = self._events.snapshot_subscribers()
        if not cur_subs:
            return
        if not self._last_reload_pushed:
            try:
                cur_srv_sig = _files_signature(
                    _discover_watch_srv_files(self._base_dir), self._base_dir
                )
                cur_ui_sig = _files_signature(self._watch_ui_files, self._base_dir)
                if cur_srv_sig != self._boot_srv_sig or cur_ui_sig != self._boot_ui_sig:
                    self._last_reload_pushed = True
                    self._events.publish({
                        "needsReload": cur_srv_sig != self._boot_srv_sig,
                        "uiUpdated": cur_ui_sig != self._boot_ui_sig,
                    })
            except Exception:
                pass
        acp = self._acp if self._acp is not None else acp_client.ACP
        sids = {s for s, _ in cur_subs if s}
        for sid in sids:
            try:
                acp_sid = session_service._resolve_acp_sid(sid)
                is_active = bool(
                    acp is not None
                    and (acp.is_prompt_active(sid) or acp.is_prompt_active(acp_sid))
                )
                msgs = transcript_repo._load_agy_transcript(acp_sid)
                if not msgs:
                    continue
                tail = msgs[-1]
                sig = (len(msgs), (tail.get("ts"), len(tail.get("text") or "")))
                if is_active:
                    self._events.update_seen(sid, sig)
                    continue
                if self._events.evaluate_transcript_tail(sid, sig, tail):
                    self._events.publish({"asyncReply": {"session": sid, "message": tail}}, sid=sid)
            except Exception:
                continue

    def _watch_loop(self):
        while not self._stop_event.wait(self._poll_interval):
            try:
                self.poll_once()
            except Exception:
                continue
