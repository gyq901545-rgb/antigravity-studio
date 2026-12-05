"""Application composition root for Antigravity Web (Phase 3a).

Provides ``AppConfig``, ``AppServices``, and ``build_application(config=...) -> AppServices``
with explicit, idempotent ``start()`` / ``close()`` lifecycle and strictly zero import-time
side effects. Never imports ``server``.
"""
from dataclasses import dataclass, field
import os
import shutil
import threading
import uuid

import compress as compress_mod
import peer_sync as peer_sync_mod
import providers as providers_mod
import quota_dashboard as quota_dashboard_mod
import runtime_ctl as rtctl
import scheduler as sched
from services import (
    acp_client,
    acp_slots,
    slot_login_manager,
    colab_status,
    event_hub,
    interaction_service,
    observers,
    session_service,
    transcript_repo,
    workbench_service,
)
from state_paths import resolve_state_dir as _resolve_state_dir
import task_spaces as task_spaces_mod

HERE = os.path.dirname(os.path.abspath(__file__))


def default_sync_workspace(workdir=None):
    wd = workdir or os.environ.get("AGY_WORKDIR") or "/root"
    env_ws = (os.environ.get("AGY_SYNC_WORKSPACE") or "").strip()
    if env_ws and os.path.isdir(env_ws):
        return env_ws
    if wd and wd != "/root" and os.path.isdir(wd):
        return wd
    dsh_ws = "/root/Documents/deepseek-harness/default-workspace"
    if os.path.isdir(dsh_ws):
        return dsh_ws
    return wd


@dataclass
class AppConfig:
    here: str = field(default_factory=lambda: HERE)
    state_dir: str = field(default_factory=_resolve_state_dir)
    workdir: str = field(default_factory=lambda: os.environ.get("AGY_WORKDIR") or "/root")
    agy_bin: str = field(
        default_factory=lambda: os.environ.get("AGY_BIN") or shutil.which("agy") or "/root/.local/bin/agy"
    )
    port: int = field(default_factory=lambda: int(os.environ.get("PORT") or 4099))
    agy_brain_dir: str = "/root/.gemini/antigravity-cli/brain"
    agy_conv_dir: str = "/root/.gemini/antigravity-cli/conversations"
    boot_id: str = field(default_factory=lambda: "%d-%s" % (os.getpid(), uuid.uuid4().hex[:8]))
    upload_dir: str = ""
    trans_dir: str = ""
    ckpt_dir: str = ""
    settings_file: str = ""
    meta_file: str = ""
    runtime_file: str = ""
    agy_slots_file: str = ""
    watch_ui_files: tuple = field(default_factory=lambda: observers._WATCH_UI_FILES)
    poll_interval: float = 2.0
    start_acp: bool = True
    start_observers: bool = True
    start_scheduler: bool = False
    start_peer_sync: bool = False
    colab_default_sessions_path: str | None = None
    colab_pool_root: str | None = None

    def __post_init__(self):
        if not self.upload_dir:
            self.upload_dir = os.path.join(self.state_dir, "uploads")
        if not self.trans_dir:
            self.trans_dir = os.path.join(self.state_dir, "transcripts")
        if not self.ckpt_dir:
            self.ckpt_dir = os.path.join(self.state_dir, "checkpoints")
        if not self.settings_file:
            self.settings_file = os.path.join(self.state_dir, "settings.json")
        if not self.meta_file:
            self.meta_file = os.path.join(self.state_dir, "session_meta.json")
        if not self.runtime_file:
            self.runtime_file = os.path.join(self.state_dir, "runtime.json")
        if not self.agy_slots_file:
            self.agy_slots_file = os.path.join(self.state_dir, "agy_slots.json")


class AppServices:
    """Explicit lifecycle container for all backend services."""

    def __init__(
        self,
        *,
        config: AppConfig,
        events: event_hub.EventBus,
        acp: acp_client.AcpClient,
        login_flow: acp_client.LoginFlow,
        checkpoints: session_service.CheckpointManager,
        quota_dashboard: quota_dashboard_mod.QuotaDashboard,
        task_spaces: task_spaces_mod.TaskSpaces,
        colab_tracker: colab_status.ColabStatusTracker,
        runtime_observers: observers.RuntimeObservers,
        bind_globals: bool = False,
    ):
        self.config = config
        self.events = events
        self.acp = acp
        self.login_flow = login_flow
        self.checkpoints = checkpoints
        self.quota_dashboard = quota_dashboard
        self.task_spaces = task_spaces
        self.colab_status = colab_tracker
        self.observers = runtime_observers
        self._bind_globals = bool(bind_globals)

        # Service module references (unidirectional, never server)
        self.event_hub = event_hub
        self.acp_slots = acp_slots
        self.acp_client = acp_client
        self.transcript_repo = transcript_repo
        self.session_service = session_service
        self.interaction_service = interaction_service
        self.workbench_service = workbench_service
        self.colab_status_mod = colab_status
        self.observers_mod = observers

        self._lifecycle_lock = threading.RLock()
        self._peer_sync_lock = threading.Lock()
        self._peer_sync_inst = None
        self._started = False
        self._closed = False
        self._scheduler_started = False
        self._admission_lock = threading.Lock()
        self._accepting_chats = True
        self._reload_pending = False
        self._reload_cancel_ev = threading.Event()

    @property
    def started(self):
        return self._started

    @property
    def closed(self):
        return self._closed

    def is_accepting_chats(self):
        with self._admission_lock:
            return bool(self._accepting_chats)

    def is_reload_pending(self):
        with self._admission_lock:
            return bool(self._reload_pending)

    def check_chat_admission(self):
        with self._admission_lock:
            if self._accepting_chats:
                return True, ""
            return False, "服务正在平滑排空准备重载，暂不接收新对话，请稍后重试"

    def begin_reload_drain(self, *, scheduler_mod=None):
        """Atomically close new chat admission and pause scheduler dispatch.

        Returns True if this call entered drain state, False if already draining.
        """
        sm = scheduler_mod if scheduler_mod is not None else sched
        with self._admission_lock:
            already = bool(self._reload_pending)
            self._accepting_chats = False
            self._reload_pending = True
            self._reload_cancel_ev.clear()
            if hasattr(sm, "pause_dispatch"):
                sm.pause_dispatch()
            return not already

    def abort_reload_drain(self, *, scheduler_mod=None):
        """Cancel/abort reload drain and atomically restore chat admission and scheduler dispatch."""
        sm = scheduler_mod if scheduler_mod is not None else sched
        with self._admission_lock:
            was_pending = bool(self._reload_pending or not self._accepting_chats)
            self._reload_cancel_ev.set()
            self._accepting_chats = True
            self._reload_pending = False
            if hasattr(sm, "resume_dispatch"):
                sm.resume_dispatch()
            return was_pending

    def is_reload_cancelled(self):
        return self._reload_cancel_ev.is_set()

    def wait_reload_cancel(self, timeout=0.5):
        return self._reload_cancel_ev.wait(timeout)

    def get_peer_sync(self):
        if self._peer_sync_inst is not None:
            return self._peer_sync_inst
        with self._peer_sync_lock:
            if self._peer_sync_inst is not None:
                return self._peer_sync_inst

            def _on_sess_upd(sid):
                transcript_repo.invalidate_ui_cache(sid)
                try:
                    self.events.publish({"syncUpdated": {"session": sid}})
                except Exception:
                    pass

            def _on_meta_upd():
                try:
                    self.events.publish({"syncUpdated": {"meta": True}})
                except Exception:
                    pass

            self._peer_sync_inst = peer_sync_mod.PeerSyncManager(
                state_dir=self.config.state_dir,
                workspace_root=default_sync_workspace(self.config.workdir),
                upload_dir=self.config.upload_dir,
                meta_file=self.config.meta_file,
                memory_jsonl_path=workbench_service._resolve_memory_jsonl_path(),
                get_trans_db=transcript_repo._get_trans_db,
                trans_load_fn=transcript_repo.trans_load,
                trans_save_fn=transcript_repo.trans_save,
                on_session_updated=_on_sess_upd,
                on_meta_updated=_on_meta_upd,
            )
            return self._peer_sync_inst

    def notify_peer_sync(self):
        try:
            ps = self._peer_sync_inst
            if ps is not None:
                ps.notify_local_change()
        except Exception:
            pass

    def start(
        self,
        *,
        start_acp=None,
        start_observers=None,
        start_scheduler=None,
        start_peer_sync=None,
        run_startup_maintenance=False,
    ):
        """Explicitly start service directories, ACP subprocess, observers, and optional daemons (idempotent)."""
        with self._lifecycle_lock:
            if self._started:
                return self
            self._closed = False
            for d in (self.config.state_dir, self.config.upload_dir, self.config.trans_dir, self.config.ckpt_dir):
                if d:
                    os.makedirs(d, exist_ok=True)
            do_acp = self.config.start_acp if start_acp is None else bool(start_acp)
            do_obs = self.config.start_observers if start_observers is None else bool(start_observers)
            do_sched = self.config.start_scheduler if start_scheduler is None else bool(start_scheduler)
            do_sync = self.config.start_peer_sync if start_peer_sync is None else bool(start_peer_sync)

            if do_acp:
                self.acp.start()
            if self._bind_globals:
                compress_mod.set_acp_summarizer(self.acp.summarize_text)
            if run_startup_maintenance:
                try:
                    quarantined = compress_mod.quarantine_invalid_records()
                    if quarantined:
                        print("已备份隔离 %d 份无效摘要；未删历史、未自动重建" % quarantined, flush=True)
                except Exception as exc:
                    print("无效摘要隔离未完成(%s)；读取端仍拒绝无效摘要" % type(exc).__name__, flush=True)
                try:
                    salvaged_cnt = interaction_service._salvage_interrupted_checkpoints(
                        ckpt_dir=os.path.join(self.config.state_dir, "live_checkpoints"),
                        current_boot_id=self.config.boot_id,
                    )
                    if salvaged_cnt:
                        print("已自动抢救 %d 条中断前思考进度检查点" % salvaged_cnt, flush=True)
                except Exception:
                    pass
                if do_acp:
                    self.observers.warm_acp_models()
            if do_obs:
                self.observers.start()
            if do_sync:
                try:
                    ps = self.get_peer_sync()
                    if ps.cfg.get("enabled") and ps.cfg.get("peerUrl") and ps.cfg.get("peerToken"):
                        ps.start()
                        print("双端实时全同步已启动 -> %s (files=%s)" % (
                            ps.cfg.get("peerUrl"), bool(ps.cfg.get("syncFiles", True))), flush=True)
                except Exception:
                    pass
            if do_sched:
                try:
                    if hasattr(sched, "resume_dispatch"):
                        sched.resume_dispatch()
                    sched.start()
                    self._scheduler_started = True
                except Exception:
                    pass
            with self._admission_lock:
                self._accepting_chats = True
                self._reload_pending = False
                self._reload_cancel_ev.clear()
            self._started = True
            return self

    def close(self):
        """Explicitly stop observers, login flow, ACP subprocess, pending interactions, and DB handles (idempotent)."""
        with self._lifecycle_lock:
            try:
                self.observers.stop()
            except Exception:
                pass
            try:
                self.login_flow.cancel()
            except Exception:
                pass
            try:
                self.acp.close()
            except Exception:
                pass
            try:
                ps = self._peer_sync_inst
                if ps is not None and hasattr(ps, "stop"):
                    ps.stop()
            except Exception:
                pass
            if self._scheduler_started:
                try:
                    if hasattr(sched, "pause_dispatch"):
                        sched.pause_dispatch()
                except Exception:
                    pass
                self._scheduler_started = False
            try:
                self.events.clear()
            except Exception:
                pass
            if self._bind_globals:
                try:
                    interaction_service.cancel_all_pending()
                except Exception:
                    pass
                try:
                    transcript_repo.close_all_dbs()
                except Exception:
                    pass
            self._started = False
            self._closed = True
            return self

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _task_space_active_for(acp_getter):
    def _is_active(sid):
        acp = acp_getter()
        return any(r.get("sid") == sid for r in rtctl.list_running()) or sid in getattr(acp, "active_prompts", set())
    return _is_active


def _task_space_allowed_file(fp):
    import agent_tools
    if workbench_service._is_sensitive_abs_path(os.path.realpath(fp)) or workbench_service._SENSITIVE_NAME_RE.search(os.path.basename(fp)):
        return False
    if os.path.exists(fp):
        return workbench_service._is_allowed_attachment_path(fp)
    return os.path.isdir(os.path.dirname(fp)) and (
        not agent_tools._broker_enforced() or workbench_service._is_under_dir(fp, workbench_service.WORKDIR)
    )


def _task_space_save(sid, data):
    # Fail visibly instead of the best-effort legacy transcript fallback.
    with transcript_repo._TRANS_LOCK:
        transcript_repo._get_trans_db().save_transcript(sid, data)
        with transcript_repo._UI_TRANS_CACHE_LOCK:
            transcript_repo._UI_TRANS_CACHE.pop(sid, None)


def build_application(config=None, *, bind_globals=False) -> AppServices:
    """Assemble all backend services cleanly with zero import/construction side effects.

    - When ``bind_globals=False`` (default, ideal for isolated tests): does not mutate
      module-level singletons on ``services.*``.
    - When ``bind_globals=True`` (used by ``server.py`` entrypoint): binds shared module
      configs and cross-service hooks so legacy callers and tests stay 100% compatible.
    """
    if isinstance(config, dict):
        cfg = AppConfig(**config)
    elif isinstance(config, AppConfig):
        cfg = config
    else:
        cfg = AppConfig()

    if bind_globals:
        # Synchronize shared configuration across canonical service owners
        acp_slots.STATE = cfg.state_dir
        acp_slots.AGY = cfg.agy_bin
        acp_slots.AGY_SLOTS_FILE = cfg.agy_slots_file

        transcript_repo.STATE = cfg.state_dir
        transcript_repo.TRANS_DIR = cfg.trans_dir
        transcript_repo.META_FILE = cfg.meta_file
        transcript_repo.AGY_BRAIN_DIR = cfg.agy_brain_dir
        transcript_repo.AGY_CONV_DIR = cfg.agy_conv_dir

        interaction_service.STATE = cfg.state_dir
        interaction_service._BOOT_ID = cfg.boot_id

        workbench_service.HERE = cfg.here
        workbench_service.STATE = cfg.state_dir
        workbench_service.WORKDIR = cfg.workdir
        workbench_service.UPLOAD_DIR = cfg.upload_dir
        workbench_service.AGY = cfg.agy_bin
        workbench_service.AGY_BRAIN_DIR = cfg.agy_brain_dir

        acp_client.STATE = cfg.state_dir
        acp_client.WORKDIR = cfg.workdir
        acp_client.AGY = cfg.agy_bin
        acp_client._BOOT_ID = cfg.boot_id
        acp_client.RUNTIME_FILE = cfg.runtime_file

        session_service.HERE = cfg.here
        session_service.STATE = cfg.state_dir
        session_service.WORKDIR = cfg.workdir
        session_service.AGY_BRAIN_DIR = cfg.agy_brain_dir
        session_service.AGY_CONV_DIR = cfg.agy_conv_dir
        session_service.CKPT_DIR = cfg.ckpt_dir

    events = event_hub.EventBus(load_transcript_fn=transcript_repo._load_agy_transcript)
    acp = acp_client.AcpClient(auto_start=False, events=events)
    login_flow = slot_login_manager.SlotLoginManager(
        acp_getter=lambda: acp_client.ACP if bind_globals else acp,
        state_getter=lambda: cfg.state_dir,
    )
    checkpoints = session_service.CheckpointManager(
        roots=[
            cfg.here,
            cfg.workdir,
            "/root/.gemini/config/plugins/personal-profile",
            "/root/.gemini/config/plugins/relay-agents",
        ],
        store_dir=cfg.ckpt_dir,
    )
    quota_dashboard = quota_dashboard_mod.QuotaDashboard(
        cfg.state_dir,
        acp_slots._quota_dashboard_slots,
        acp_slots._query_dashboard_slot,
    )
    task_spaces = task_spaces_mod.TaskSpaces(
        os.path.join(cfg.state_dir, "task_spaces"),
        transcript_repo.trans_load,
        _task_space_save,
        providers_mod.get_provider,
        _task_space_active_for(lambda: acp_client.ACP if bind_globals else acp),
        _task_space_allowed_file,
    )
    colab_tracker = colab_status.ColabStatusTracker(
        default_sessions_path=cfg.colab_default_sessions_path,
        pool_root=cfg.colab_pool_root,
    )
    runtime_observers = observers.RuntimeObservers(
        events=events,
        acp=acp,
        base_dir=cfg.here,
        watch_ui_files=cfg.watch_ui_files,
        poll_interval=cfg.poll_interval,
    )
    events.set_hooks(on_first_subscribe=runtime_observers.start)

    app = AppServices(
        config=cfg,
        events=events,
        acp=acp,
        login_flow=login_flow,
        checkpoints=checkpoints,
        quota_dashboard=quota_dashboard,
        task_spaces=task_spaces,
        colab_tracker=colab_tracker,
        runtime_observers=runtime_observers,
        bind_globals=bind_globals,
    )

    if bind_globals:
        acp_client.EVENTS = events
        acp_client.ACP = acp
        interaction_service.set_event_bus(events)
        session_service.ACP = acp
        workbench_service.ACP = acp
        acp_slots.set_acp_logged_out_checker(lambda: bool(getattr(acp_client.ACP, "logged_out", False)))
        transcript_repo._clean_history_for_compact = session_service._clean_history_for_compact
        transcript_repo._trim_live_tail_for_ui = interaction_service._trim_live_tail_for_ui
        transcript_repo._strip_relay_sync_prefix = session_service._strip_relay_sync_prefix
        transcript_repo._notify_peer_sync = app.notify_peer_sync
        compress_mod.set_acp_summarizer(acp.summarize_text)

    return app
