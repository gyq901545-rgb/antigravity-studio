"""Pure SSE EventBus for pub/sub distribution and delivery deduplication.

Zero import-time side effects; never spawns background threads on import or construction.
Background observation loops live in ``services/observers.py`` and are started/stopped explicitly.
"""
import hashlib
import queue
import threading
import time


class EventBus:
    """常驻 SSE 事件总线：纯订阅分发与已投递去重状态管理。"""

    def __init__(self, *, load_transcript_fn=None, on_first_subscribe=None):
        self.lock = threading.Lock()
        self.subs = []
        self._seen = {}
        self._delivered = {}       # sid -> list[str] 最近已通过 SSE 投递的 assistant 文本哈希（防重复推送）
        self._last_prompt_end = {} # sid -> float 最近 prompt 结束时间（防 transcript 落盘延迟触发假 asyncReply）
        self._started = False
        self._load_transcript_fn = load_transcript_fn
        self._on_first_subscribe = on_first_subscribe

    def set_hooks(self, *, load_transcript_fn=None, on_first_subscribe=None):
        with self.lock:
            if load_transcript_fn is not None:
                self._load_transcript_fn = load_transcript_fn
            if on_first_subscribe is not None:
                self._on_first_subscribe = on_first_subscribe

    @staticmethod
    def _text_hash(text):
        norm = " ".join((text or "").split()).strip()
        if not norm:
            return ""
        return hashlib.sha256(norm.encode("utf-8", "ignore")).hexdigest()[:24]

    def mark_delivered(self, sid, text=""):
        """在 /api/prompt 或 /api/relay/prompt 结束前记录已投递正文与最新 transcript 签名，彻底杜绝重复回复气泡。"""
        if not sid:
            return
        h = self._text_hash(text)
        sig = None
        loader = self._load_transcript_fn
        if callable(loader):
            try:
                msgs = loader(sid)
                if msgs:
                    tail = msgs[-1]
                    sig = (len(msgs), (tail.get("ts"), len(tail.get("text") or "")))
            except Exception:
                pass
        with self.lock:
            self._last_prompt_end[sid] = time.time()
            if sig is not None:
                self._seen[sid] = sig
            if h:
                arr = self._delivered.setdefault(sid, [])
                if h not in arr:
                    arr.append(h)
                    if len(arr) > 30:
                        del arr[:-30]

    def subscribe(self, sid=""):
        q = queue.Queue(maxsize=64)
        cb = None
        with self.lock:
            self.subs.append((sid or "", q))
            if not self._started and callable(self._on_first_subscribe):
                self._started = True
                cb = self._on_first_subscribe
        if cb is not None:
            try:
                cb()
            except Exception:
                with self.lock:
                    self._started = False
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.subs = [(s, x) for s, x in self.subs if x is not q]

    def snapshot_subscribers(self):
        with self.lock:
            return list(self.subs)

    def publish(self, ev, sid=None):
        with self.lock:
            targets = list(self.subs)
        for s_filter, q in targets:
            if sid and s_filter and s_filter != sid:
                continue
            try:
                q.put_nowait(ev)
            except Exception:
                pass

    def update_seen(self, sid, sig):
        if not sid:
            return
        with self.lock:
            self._seen[sid] = sig

    def evaluate_transcript_tail(self, sid, sig, tail, *, now=None):
        """Record latest transcript signature and decide whether to emit an asyncReply.

        Returns True iff ``tail`` represents a genuinely new assistant reply that was not
        already delivered through a live prompt stream.
        """
        txt = (tail.get("text") or "").strip()
        h = self._text_hash(txt)
        now_ts = time.time() if now is None else float(now)
        with self.lock:
            prev = self._seen.get(sid)
            self._seen[sid] = sig
            delivered = list(self._delivered.get(sid) or ())
            ended_at = self._last_prompt_end.get(sid, 0.0)
            if prev is None:
                if h:
                    arr = self._delivered.setdefault(sid, [])
                    if h not in arr:
                        arr.append(h)
                return False
            if sig != prev and tail.get("role") == "assistant" and txt:
                # 跳过已通过 /api/prompt 实时流推送过的相同内容，以及 prompt 刚结束 5s 内 transcript 延迟刷盘
                if (h and h in delivered) or (now_ts - ended_at < 5.0):
                    if h:
                        arr = self._delivered.setdefault(sid, [])
                        if h not in arr:
                            arr.append(h)
                    return False
                if h:
                    arr = self._delivered.setdefault(sid, [])
                    arr.append(h)
                    if len(arr) > 30:
                        del arr[:-30]
                return True
            return False

    def clear(self):
        with self.lock:
            self.subs.clear()
            self._started = False
