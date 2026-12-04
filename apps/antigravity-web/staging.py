"""staging.py — 分块安全写盘（begin_write / append_chunk / commit_write / abort_write）。

设计铁律（见 ContinuationEngine 蓝图 §交锋4）：
  1. 任何 chunk 只落 staging 目录，绝不触碰目标路径；
  2. seq 幂等：同 seq 同内容重复提交忽略，同 seq 不同内容报错；
  3. commit 必须 seq 连续 0..n-1，可选 sha256 校验，临时文件 + fsync + os.replace 原子生效；
  4. 绝不自动 commit。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid

from state_paths import resolve_state_dir as _resolve_state_dir

STAGING_ROOT = os.environ.get(
    "AGWEB_STAGING_ROOT",
    os.path.join(_resolve_state_dir(), "staging"),
)
MAX_CHUNK_BYTES = 12 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
STALE_SECONDS = 48 * 3600

_LOCK = threading.RLock()


def _dir(handle: str) -> str:
    safe = "".join(c for c in str(handle or "") if c.isalnum())[:32]
    if not safe:
        raise ValueError("无效的暂存句柄")
    return os.path.join(STAGING_ROOT, safe)


def _meta_path(handle: str) -> str:
    return os.path.join(_dir(handle), "meta.json")


def _load(handle: str):
    try:
        with open(_meta_path(handle), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _save(handle: str, meta: dict) -> None:
    tmp = _meta_path(handle) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    os.replace(tmp, _meta_path(handle))


def _cleanup_stale() -> None:
    try:
        now = time.time()
        for name in os.listdir(STAGING_ROOT):
            p = os.path.join(STAGING_ROOT, name)
            try:
                if now - os.path.getmtime(p) > STALE_SECONDS:
                    shutil.rmtree(p, ignore_errors=True)
            except Exception:
                pass
    except Exception:
        pass


def begin(abs_path: str, session: str = "") -> dict:
    """新建 staging 句柄。abs_path 必须是已解析（且已过风控）的绝对路径。"""
    with _LOCK:
        os.makedirs(STAGING_ROOT, exist_ok=True)
        _cleanup_stale()
        handle = uuid.uuid4().hex[:10]
        os.makedirs(_dir(handle), exist_ok=True)
        meta = {"path": abs_path, "created": time.time(), "session": session,
                "chunks": {}, "committed": False}
        _save(handle, meta)
        return {"ok": True, "handle": handle, "path": abs_path}


def append(handle: str, seq: int, content: str) -> dict:
    with _LOCK:
        meta = _load(handle)
        if not meta or meta.get("committed"):
            return {"ok": False, "error": "句柄不存在或已提交/中止：%s" % handle}
        try:
            seq = int(seq)
        except Exception:
            return {"ok": False, "error": "seq 必须是整数（从 0 开始连续递增）"}
        if seq < 0:
            return {"ok": False, "error": "seq 不能为负"}
        try:
            data = (content or "").encode("utf-8")
        except UnicodeEncodeError:
            return {"ok": False, "error": "content 含非法 Unicode 代理字符，无法按 UTF-8 编码"}
        if len(data) > MAX_CHUNK_BYTES:
            return {"ok": False,
                    "error": "单块 %d 字节超过上限 %d，请拆小后重发" % (len(data), MAX_CHUNK_BYTES)}
        sha = hashlib.sha256(data).hexdigest()
        key = str(seq)
        prev = meta["chunks"].get(key)
        if prev is not None:
            if prev.get("sha") == sha:
                return {"ok": True, "dup": True, "seq": seq,
                        "total_bytes": sum(c["size"] for c in meta["chunks"].values())}
            return {"ok": False, "error": "seq=%d 已存在且内容不同；如需重写请 abort_write 后重新 begin_write" % seq}
        total = sum(c["size"] for c in meta["chunks"].values()) + len(data)
        if total > MAX_TOTAL_BYTES:
            return {"ok": False, "error": "累计超过 %d 字节上限" % MAX_TOTAL_BYTES}
        fp = os.path.join(_dir(handle), "c%06d.part" % seq)
        with open(fp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        meta["chunks"][key] = {"sha": sha, "size": len(data)}
        _save(handle, meta)
        return {"ok": True, "dup": False, "seq": seq, "total_bytes": total}


def status(handle: str) -> dict:
    meta = _load(handle)
    if not meta:
        return {"ok": False, "error": "句柄不存在：%s" % handle}
    seqs = sorted(int(k) for k in meta["chunks"])
    nxt = 0
    for s in seqs:
        if s == nxt:
            nxt += 1
        else:
            break
    return {"ok": True, "path": meta["path"], "chunks": seqs, "next_seq": nxt,
            "total_bytes": sum(c["size"] for c in meta["chunks"].values()),
            "committed": bool(meta.get("committed"))}


def tail_preview(handle: str, n: int = 200) -> str:
    meta = _load(handle)
    if not meta or not meta["chunks"]:
        return ""
    last = max(int(k) for k in meta["chunks"])
    try:
        with open(os.path.join(_dir(handle), "c%06d.part" % last), "rb") as f:
            raw = f.read()
        return raw.decode("utf-8", "ignore")[-n:]
    except Exception:
        return ""


def commit(handle: str, sha256: str | None = None) -> dict:
    with _LOCK:
        meta = _load(handle)
        if not meta or meta.get("committed"):
            return {"ok": False, "error": "句柄不存在或已提交：%s" % handle}
        seqs = sorted(int(k) for k in meta["chunks"])
        if not seqs:
            return {"ok": False, "error": "没有任何 chunk，拒绝提交空文件（如需清空请直接 write_file）"}
        if seqs != list(range(len(seqs))):
            missing = [i for i in range(seqs[-1] + 1) if i not in seqs]
            return {"ok": False, "error": "chunk 序号不连续，缺少 seq=%s；请补齐后再 commit_write" % missing[:10]}
        h = hashlib.sha256()
        parts = []
        for s in seqs:
            with open(os.path.join(_dir(handle), "c%06d.part" % s), "rb") as f:
                b = f.read()
            parts.append(b)
            h.update(b)
        digest = h.hexdigest()
        if sha256 and sha256.strip().lower() != digest:
            return {"ok": False, "error": "sha256 校验不一致（期望 %s，实际 %s），未写入目标文件" % (sha256[:16], digest[:16])}
        target = meta["path"]
        d = os.path.dirname(target)
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d or ".", ".%s.%s.tmp" % (os.path.basename(target), handle))
        try:
            mode = None
            if os.path.exists(target):
                mode = os.stat(target).st_mode & 0o777
            with open(tmp, "wb") as f:
                for b in parts:
                    f.write(b)
                f.flush()
                os.fsync(f.fileno())
            if mode is not None:
                os.chmod(tmp, mode)
            os.replace(tmp, target)
        except Exception as e:
            try:
                os.unlink(tmp)
            except Exception:
                pass
            return {"ok": False, "error": "原子提交失败：%s" % str(e)[:160]}
        meta["committed"] = True
        _save(handle, meta)
        shutil.rmtree(_dir(handle), ignore_errors=True)
        return {"ok": True, "path": target, "bytes": sum(len(b) for b in parts),
                "chunks": len(parts), "sha256": digest}


def abort(handle: str) -> dict:
    with _LOCK:
        try:
            d = _dir(handle)
        except ValueError:
            return {"ok": False, "error": "句柄无效：%s" % handle}
        root_real = os.path.realpath(STAGING_ROOT)
        d_real = os.path.realpath(d)
        if not os.path.isdir(d) or d_real == root_real or not d_real.startswith(root_real + os.sep):
            return {"ok": False, "error": "句柄不存在：%s" % handle}
        shutil.rmtree(d, ignore_errors=True)
        return {"ok": True}


def seed_chunk0(abs_path: str, text: str, session: str = "") -> dict | None:
    """截断恢复：把已完整的字符串前缀写成 chunk-0（可能需要拆成多块）。"""
    if not text:
        return None
    r = begin(abs_path, session)
    handle = r["handle"]
    data = text.encode("utf-8")
    seq = 0
    pos = 0
    while pos < len(data):
        end = min(pos + MAX_CHUNK_BYTES, len(data))
        # 回退到 UTF-8 字符边界
        while end < len(data) and (data[end] & 0xC0) == 0x80:
            end -= 1
        piece = data[pos:end].decode("utf-8")
        ar = append(handle, seq, piece)
        if not ar.get("ok"):
            abort(handle)
            return None
        seq += 1
        pos = end
    st = status(handle)
    return {"handle": handle, "path": abs_path, "next_seq": st.get("next_seq", seq),
            "bytes": st.get("total_bytes", len(data)), "tail": tail_preview(handle, 200)}
