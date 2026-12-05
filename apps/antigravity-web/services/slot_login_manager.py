"""Per-slot concurrent OAuth Login Manager for Antigravity (zero-interruption background binding).

Features:
- Runs `agy acp --login --app-data-dir <slot>` per slot with that slot's exact country-locked proxy.
- Never restarts or logs out the active chatting ACP server when binding an inactive slot.
- PKCE Anti-Clobber Lock: reuses valid in-flight login sessions unless `force=True` is explicitly requested.
- Strict `(slotId, runId)` callback validation + authoritative `id_token_email` extraction + duplicate-email warning.
- Hard cap on concurrent flows (max 3) + 10-minute TTL auto-reaper + desensitized audit logging.
- Drop-in backward-compatible interface with legacy `LoginFlow`.
"""
try:
    import fcntl
except ImportError:
    fcntl = None
import os
try:
    import pty
except ImportError:
    pty = None
import re
import select
import struct
import subprocess
try:
    import termios
except ImportError:
    termios = None
import threading
import time
import urllib.request
from urllib.parse import parse_qs, urlparse

from services import acp_slots
from services.slot_vault import append_audit

_LOGIN_URL_TTL = 540.0  # 9 minutes (Google OAuth code/PKCE practical window)
_MAX_CONCURRENT_FLOWS = 3
_ANSI_CLEAN_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\r")
_OAUTH_URL_RE = re.compile(r"https://accounts\.google\.com/[^\s\"'<>]+")
_FALLBACK_AUTH_URL_RE = re.compile(r"https://[^\s\"'<>]*(?:oauth|auth|login)[^\s\"'<>]*")


class _SlotLoginSession:
    """Single isolated `agy acp --login` PTY process bound to one slot."""

    def __init__(self, slot, run_id, acp_getter, state_getter):
        self.slot = dict(slot)
        self.slot_id = slot["id"]
        self.run_id = run_id
        self._acp_getter = acp_getter
        self._state_getter = state_getter
        self.lock = threading.Lock()
        self.proc = None
        self.master_fd = None
        self.active = False
        self.done = False
        self.auth_url = ""
        self.email = ""
        self.error = ""
        self.buf = ""
        self.started_at = 0.0
        self.duplicate_slots = []

    def _acp(self):
        return self._acp_getter() if callable(self._acp_getter) else None

    def _state(self):
        return self._state_getter() if callable(self._state_getter) else acp_slots.STATE

    @staticmethod
    def _close_fd(fd):
        if fd is not None:
            try:
                os.close(fd)
            except Exception:
                pass

    def is_reusable(self):
        with self.lock:
            return bool(
                self.active
                and not self.done
                and self.auth_url
                and self.started_at > 0
                and (time.time() - self.started_at) < _LOGIN_URL_TTL
            )

    def is_expired(self):
        with self.lock:
            if not self.active or not self.started_at:
                return False
            return (time.time() - self.started_at) >= (_LOGIN_URL_TTL + 60.0)

    def cancel(self, reason="cancelled"):
        with self.lock:
            was_active = self.active
            proc, fd = self.proc, self.master_fd
            self.proc = None
            self.master_fd = None
            self.active = False
            self.auth_url = ""
            if not self.done:
                self.error = ""
            self.started_at = 0.0
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._close_fd(fd)
        if was_active:
            append_audit(
                self._state(),
                "login_cancel",
                slot_id=self.slot_id,
                status="ok",
                detail="登录会话 #%d 已取消（%s）" % (self.run_id, reason),
            )

    def spawn(self, logout_first=False):
        acp = self._acp()
        active_slot_id = acp_slots.get_active_agy_slot().get("id")
        is_active_slot = (self.slot_id == active_slot_id)
        if logout_first and is_active_slot and acp is not None and not getattr(acp, "logged_out", False):
            try:
                acp.logout()
            except Exception:
                pass
        elif logout_first and not is_active_slot:
            # Clear target inactive slot's token file without touching active ACP
            tp = os.path.join(acp_slots._slot_abs_dir(self.slot.get("appDataDir")), "antigravity-oauth-token")
            if os.path.isfile(tp):
                try:
                    os.unlink(tp)
                except OSError:
                    pass

        acp_slots._ensure_slot_dir(self.slot)
        if pty is None:
            with self.lock:
                self.error = "原生 Windows 不支持内置 PTY 终端 OAuth 授权，请在终端登录或使用 WSL2 / Docker / 中转站模式"
            return self.status()
        master_fd, slave_fd = pty.openpty()
        try:
            if fcntl is not None and termios is not None:
                fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 1024, 0, 0))
        except Exception:
            pass

        login_argv = [acp_slots.AGY, "acp", "--login"]
        if (self.slot.get("appDataDir") or "antigravity-cli") != "antigravity-cli":
            login_argv += ["--app-data-dir", self.slot["appDataDir"]]

        env = acp_slots._agy_subprocess_env(
            {"BROWSER": "true", "NO_COLOR": "1"},
            slot_override=self.slot,
        )
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)

        try:
            proc = subprocess.Popen(
                login_argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                close_fds=True,
            )
        except Exception as exc:
            self._close_fd(slave_fd)
            self._close_fd(master_fd)
            raise RuntimeError("无法启动 agy acp --login: %s" % exc)
        self._close_fd(slave_fd)

        with self.lock:
            self.proc = proc
            self.master_fd = master_fd
            self.active = True
            self.done = False
            self.auth_url = ""
            self.email = ""
            self.error = ""
            self.buf = ""
            self.duplicate_slots = []
            self.started_at = time.time()

        append_audit(
            self._state(),
            "login_start",
            slot_id=self.slot_id,
            status="ok",
            detail="启动%s登录会话 #%d（%s）" % (
                "当前槽位" if is_active_slot else "后台零打断",
                self.run_id,
                self.slot.get("lockedCountry") or "",
            ),
        )

        threading.Thread(
            target=self._reader,
            args=(proc, master_fd),
            daemon=True,
            name="slot-login-%s-%d" % (self.slot_id, self.run_id),
        ).start()

        deadline = time.time() + 8.0
        while time.time() < deadline:
            with self.lock:
                if self.auth_url or self.done or not self.active:
                    break
            time.sleep(0.15)

    def _reader(self, proc, fd):
        t0 = time.monotonic()
        deadline = time.time() + 600.0
        try:
            while time.time() < deadline:
                with self.lock:
                    if not self.active or self.proc is not proc:
                        return
                try:
                    rlist, _, _ = select.select([fd], [], [], 0.25)
                except Exception:
                    break
                if rlist:
                    try:
                        chunk = os.read(fd, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    txt = _ANSI_CLEAN_RE.sub("", chunk.decode("utf-8", errors="ignore"))
                    with self.lock:
                        if not self.active or self.proc is not proc:
                            return
                        self.buf = (self.buf + txt)[-16384:]
                        if not self.auth_url:
                            m = _OAUTH_URL_RE.search(self.buf) or _FALLBACK_AUTH_URL_RE.search(self.buf)
                            if m:
                                self.auth_url = m.group(0).rstrip(").,;\"'")
                if proc.poll() is not None:
                    try:
                        while select.select([fd], [], [], 0.05)[0]:
                            chunk = os.read(fd, 8192)
                            if not chunk:
                                break
                            txt = _ANSI_CLEAN_RE.sub("", chunk.decode("utf-8", errors="ignore"))
                            with self.lock:
                                self.buf = (self.buf + txt)[-16384:]
                    except Exception:
                        pass
                    break
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            rc = proc.poll()
            with self.lock:
                if self.proc is not proc:
                    return
                self.proc = None
                self.master_fd = None

            elapsed_ms = int(round((time.monotonic() - t0) * 1000))
            if rc == 0:
                restart_err = ""
                active_slot_id = acp_slots.get_active_agy_slot().get("id")
                is_active_slot = (self.slot_id == active_slot_id)
                acp = self._acp()
                # Only restart live ACP when binding the currently active slot!
                if is_active_slot and acp is not None:
                    try:
                        acp.restart()
                        acp.ensure_models()
                    except Exception as exc:
                        restart_err = str(exc)[:180]
                time.sleep(0.25)
                em = acp_slots._slot_token_email(self.slot.get("appDataDir"))
                dups = acp_slots.find_duplicate_email_slots(em, exclude_slot_id=self.slot_id) if em else []
                with self.lock:
                    self.email = em
                    self.duplicate_slots = dups
                    self.done = True
                    self.active = False
                    self.auth_url = ""
                    self.error = restart_err
                append_audit(
                    self._state(),
                    "login_success",
                    slot_id=self.slot_id,
                    email=em,
                    status="warn" if dups else "ok",
                    detail=(
                        "登录完成（注意：同邮箱已存在于 %s）" % ", ".join(d["id"] for d in dups)
                        if dups else
                        ("登录完成（%s）" % ("已平滑重启当前 ACP" if is_active_slot else "后台绑定完成，当前聊天零打断"))
                    ),
                    duration_ms=elapsed_ms,
                )
            else:
                with self.lock:
                    lines = [ln.strip() for ln in self.buf.splitlines() if ln.strip()]
                    tail = lines[-1][:200] if lines else ("登录未完成（退出码 %s）" % rc)
                    if "invalid_grant" in tail:
                        tail += "（授权码已失效或与当前批次链接不匹配，请使用最新生成的链接重新授权）"
                    self.error = tail
                    self.auth_url = ""
                    self.active = False
                append_audit(
                    self._state(),
                    "login_error",
                    slot_id=self.slot_id,
                    status="error",
                    detail=tail,
                    duration_ms=elapsed_ms,
                )
        except Exception as exc:
            with self.lock:
                self.error = "登录后台异常：%s" % str(exc)[:180]
                self.auth_url = ""
                self.active = False
            append_audit(
                self._state(),
                "login_error",
                slot_id=self.slot_id,
                status="error",
                detail=str(exc)[:180],
            )
        finally:
            self._close_fd(fd)

    @staticmethod
    def _validate_local_callback_url(raw_url):
        u = urlparse(raw_url)
        if u.scheme != "http":
            raise ValueError("安全限制：仅允许提交 http://localhost:<端口>/... 本机回调地址")
        if u.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("安全限制：仅允许 localhost 或 127.0.0.1 回调地址")
        if not u.port or not (1024 <= u.port <= 65535):
            raise ValueError("回调地址缺少有效的本地监听端口")
        path = u.path or "/"
        return "http://127.0.0.1:%d%s%s" % (u.port, path, ("?" + u.query) if u.query else "")

    def submit(self, raw_input, expected_run_id=None):
        s = (raw_input or "").strip()
        if not s:
            raise ValueError("请粘贴 Google 页面显示的授权码（以 4/ 开头）或完整回调网址")
        with self.lock:
            active = self.active
            fd = self.master_fd
            cur_rid = self.run_id
        if not active:
            raise RuntimeError("该槽位（%s）的登录会话已结束，请重新生成授权链接" % self.slot_id)
        if expected_run_id and int(expected_run_id) != cur_rid:
            raise RuntimeError(
                "批次号不匹配：你提交的是 #%s，但 %s 当前有效链接是 #%d，请使用当前链接重新授权"
                % (expected_run_id, self.slot_id, cur_rid)
            )

        detail = ""
        if s.startswith("https://antigravity.google/oauth-callback"):
            parsed = urlparse(s)
            if parsed.hostname != "antigravity.google" or parsed.path != "/oauth-callback":
                raise ValueError("不是官方授权回调页面")
            code = re.sub(r"\s+", "", (parse_qs(parsed.query).get("code") or [""])[0])
            if not code or fd is None:
                raise ValueError("官方回调网址中缺少授权码")
            os.write(fd, (code + "\n").encode("utf-8"))
            detail = "已提交官方授权码"
        elif s.startswith(("http://", "https://")):
            local_url = self._validate_local_callback_url(s)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(
                local_url, headers={"User-Agent": "antigravity-web-local-callback"}
            )
            try:
                with opener.open(req, timeout=15) as resp:
                    detail = "本机回调已送达（HTTP %s）" % resp.status
            except Exception as exc:
                qs = parse_qs(urlparse(s).query)
                code = re.sub(r"\s+", "", (qs.get("code") or [""])[0])
                if code and fd is not None:
                    os.write(fd, (code + "\n").encode("utf-8"))
                    detail = "已提取授权码提交到登录终端"
                else:
                    raise RuntimeError("无法连接到本机回调端口：%s" % str(exc)[:180])
        else:
            if fd is None:
                raise RuntimeError("登录终端已关闭，请重新发起登录")
            clean_code = re.sub(r"\s+", "", s)
            os.write(fd, (clean_code + "\n").encode("utf-8"))
            detail = "已提交授权码，正在验证…"

        deadline = time.time() + 25.0
        while time.time() < deadline:
            with self.lock:
                if self.done or not self.active:
                    break
            time.sleep(0.2)
        return detail

    def snapshot_brief(self):
        with self.lock:
            exp = max(0, int(_LOGIN_URL_TTL - (time.time() - self.started_at))) if (self.active and self.started_at) else 0
            return {
                "slotId": self.slot_id,
                "slotName": self.slot.get("name") or self.slot_id,
                "lockedCountry": self.slot.get("lockedCountry") or "",
                "active": self.active,
                "done": self.done,
                "runId": self.run_id if self.active else 0,
                "authUrl": self.auth_url if self.active else "",
                "email": self.email,
                "error": self.error,
                "expiresIn": exp,
                "startedAt": int(self.started_at) if self.started_at else 0,
                "duplicateSlots": list(self.duplicate_slots),
            }


class SlotLoginManager:
    """Multi-slot OAuth login orchestrator (backward-compatible drop-in for LoginFlow)."""

    def __init__(self, acp_getter=None, state_getter=None):
        self._acp_getter = acp_getter
        self._state_getter = state_getter
        self._lock = threading.Lock()
        self._start_lock = threading.Lock()
        self._flows = {}  # slot_id -> _SlotLoginSession
        self._next_run_id = 0

    def _acp(self):
        return self._acp_getter() if callable(self._acp_getter) else None

    def _active_slot_id(self):
        try:
            return acp_slots.get_active_agy_slot().get("id") or "slot-1"
        except Exception:
            return "slot-1"

    def _reap_expired_unlocked(self):
        expired = [sid for sid, sess in self._flows.items() if sess.is_expired()]
        for sid in expired:
            sess = self._flows.pop(sid, None)
            if sess:
                threading.Thread(target=sess.cancel, args=("expired",), daemon=True).start()

    # --- Backward-compatible properties (mirror active slot's flow) ---
    @property
    def active(self):
        sess = self._flows.get(self._active_slot_id())
        return bool(sess and sess.active)

    @property
    def run_id(self):
        sess = self._flows.get(self._active_slot_id())
        return sess.run_id if (sess and sess.active) else 0

    @property
    def auth_url(self):
        sess = self._flows.get(self._active_slot_id())
        return sess.auth_url if (sess and sess.active) else ""

    @property
    def error(self):
        sess = self._flows.get(self._active_slot_id())
        return sess.error if (sess and not sess.active) else ""

    def active_flows_summary(self):
        with self._lock:
            self._reap_expired_unlocked()
            items = list(self._flows.items())
        out = {}
        for sid, sess in items:
            brief = sess.snapshot_brief()
            if brief["active"]:
                out[sid] = brief
        return out

    def start(self, logout_first=False, force=False, slot_id=None):
        with self._start_lock:
            target_id = str(slot_id or "").strip() or self._active_slot_id()
            data = acp_slots.load_agy_slots()
            slot = next((s for s in data["slots"] if s["id"] == target_id), None)
            if slot is None:
                raise ValueError("槽位不存在：%s" % target_id)

            alert = acp_slots._evaluate_slot_country_health(slot)
            if alert and alert.get("level") == "error":
                raise RuntimeError(alert.get("message") or "该槽位出口保护阻断登录，请先检查代理")

            with self._lock:
                self._reap_expired_unlocked()
                existing = self._flows.get(target_id)
                if existing and not force and not logout_first and existing.is_reusable():
                    reused_sess = existing
                else:
                    reused_sess = None

            if reused_sess is not None:
                st = self.status(slot_id=target_id)
                st["reused"] = True
                return st

            # Enforce max concurrent active login processes (cancel oldest non-target if exceeded)
            to_cancel = []
            with self._lock:
                if target_id in self._flows:
                    to_cancel.append((self._flows.pop(target_id), "replaced"))
                active_others = [
                    (sid, sess) for sid, sess in self._flows.items()
                    if sess.active
                ]
                active_others.sort(key=lambda kv: kv[1].started_at)
                while len(active_others) >= _MAX_CONCURRENT_FLOWS:
                    old_sid, old_sess = active_others.pop(0)
                    self._flows.pop(old_sid, None)
                    to_cancel.append((old_sess, "concurrency_limit"))
                self._next_run_id += 1
                rid = self._next_run_id
                sess = _SlotLoginSession(slot, rid, self._acp_getter, self._state_getter)
                self._flows[target_id] = sess

            for old_sess, reason in to_cancel:
                old_sess.cancel(reason=reason)

            sess.spawn(logout_first=logout_first)
            return self.status(slot_id=target_id)

    def submit_callback(self, raw_input, expected_run_id=None, slot_id=None):
        target_id = str(slot_id or "").strip()
        with self._lock:
            if target_id:
                sess = self._flows.get(target_id)
            elif expected_run_id:
                # Match by exact run_id across all slots if caller didn't pass slotId
                sess = next(
                    (s for s in self._flows.values() if s.active and s.run_id == int(expected_run_id)),
                    self._flows.get(self._active_slot_id()),
                )
            else:
                sess = self._flows.get(self._active_slot_id())
                if not (sess and sess.active):
                    # If only one background slot has an active login, route to it safely
                    actives = [s for s in self._flows.values() if s.active]
                    if len(actives) == 1:
                        sess = actives[0]
        if sess is None:
            raise RuntimeError("当前没有进行中的登录会话，请先点击「后台绑定账号」生成授权链接")
        detail = sess.submit(raw_input, expected_run_id=expected_run_id)
        st = self.status(slot_id=sess.slot_id)
        st["detail"] = detail
        return st

    def cancel(self, slot_id=None):
        if slot_id:
            with self._lock:
                sess = self._flows.pop(str(slot_id).strip(), None)
            if sess:
                sess.cancel(reason="user_cancel")
            return
        # Legacy cancel() without slot_id cancels the active slot's flow only
        active_id = self._active_slot_id()
        with self._lock:
            sess = self._flows.pop(active_id, None)
        if sess:
            sess.cancel(reason="user_cancel")

    def cancel_all(self):
        with self._lock:
            sessions = list(self._flows.values())
            self._flows.clear()
        for sess in sessions:
            sess.cancel(reason="shutdown")

    def status(self, slot_id=None):
        target_id = str(slot_id or "").strip() or self._active_slot_id()
        with self._lock:
            self._reap_expired_unlocked()
            sess = self._flows.get(target_id)
        brief = sess.snapshot_brief() if sess else {
            "slotId": target_id,
            "slotName": target_id,
            "lockedCountry": "",
            "active": False,
            "done": False,
            "runId": 0,
            "authUrl": "",
            "email": "",
            "error": "",
            "expiresIn": 0,
            "startedAt": 0,
            "duplicateSlots": [],
        }
        acp = self._acp()
        is_active_slot = (target_id == self._active_slot_id())
        email = brief["email"]
        if not email:
            data = acp_slots.load_agy_slots()
            slot = next((s for s in data["slots"] if s["id"] == target_id), None)
            if slot and acp_slots._slot_has_token(slot.get("appDataDir")):
                email = acp_slots._slot_token_email(slot.get("appDataDir"))
        return {
            "slotId": target_id,
            "isBackgroundSlot": not is_active_slot,
            "active": brief["active"],
            "done": brief["done"],
            "runId": brief["runId"],
            "authUrl": brief["authUrl"],
            "email": email,
            "verifyUrl": "",
            "tier": getattr(acp, "tier", {}) if (is_active_slot and acp is not None) else {},
            "projectId": "",
            "models": getattr(acp, "models", None) if (is_active_slot and brief["done"] and acp is not None) else None,
            "error": brief["error"],
            "expiresIn": brief["expiresIn"],
            "duplicateSlots": brief["duplicateSlots"],
            "activeFlows": self.active_flows_summary(),
            "slotsInfo": acp_slots.get_agy_slots_public(),
        }
