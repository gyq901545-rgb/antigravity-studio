"""历史滚动摘要：同源路由、完整原文归档；交接由调用端先做无截断预检。"""
import json
import hashlib
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request

from state_paths import resolve_state_dir as _resolve_state_dir

STATE = os.path.join(_resolve_state_dir(), "compress.json")
DEFAULT_ACP_SUMMARY_MODEL = os.environ.get("AGY_ACP_SUMMARY_MODEL") or "gemini-4-neon-medium"
DEFAULT_SUMMARY_MODEL = os.environ.get("AGY_SUMMARY_MODEL") or "gpt-6-astra"

# 256k 触发温和滚动压缩：始终保留近期 ~180k tokens 完整原文，仅将最早期超出部分做高密度摘要（400k -> ~200k，绝不压成 10k）。
TRIGGER_TOKENS = 256_000
TARGET_TOKENS = 200_000
KEEP_RECENT_TOKENS = 180_000
MANUAL_KEEP_RATIO = 0.65
SUMMARY_CHUNK_TOKENS = 40_000
KEEP_RECENT = 8
POLICY_VERSION = 3

_COMP_LOCK = threading.RLock()
_BG_INFLIGHT = set()
_SSL_CTX = ssl.create_default_context()
_TIKTOKEN_ENC = None
_B64_IMG_RE = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]{200,}")
_FENCE_BLOB_RE = re.compile(r"```[^\n]*\n([\s\S]{120,}?)\n```")
_BIN_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]")


def sanitize_binary_blobs(text):
    """清洗误贴进历史里的 APK/ZIP 等原始二进制乱码块，完整保留正常文本与代码。"""
    if not isinstance(text, str) or len(text) < 120:
        return text

    def _is_binary_garbage(s):
        if not s:
            return False
        if s.startswith(("PK\x03\x04", "\x7fELF", "\x89PNG", "%PDF-")):
            if len(_BIN_CTRL_RE.findall(s[:2000])) >= 4:
                return True
        sample = s[:4000]
        bad = len(_BIN_CTRL_RE.findall(sample))
        return bad >= 16 and (bad / max(1, len(sample))) >= 0.04

    def _repl_fence(m):
        body = m.group(1)
        if _is_binary_garbage(body):
            return "[二进制附件原始字节略]"
        return m.group(0)

    out = _FENCE_BLOB_RE.sub(_repl_fence, text)
    if _is_binary_garbage(out) and len(_BIN_CTRL_RE.findall(out[:4000])) >= 40:
        # 仅当无围栏包裹且通篇明显为二进制流时兜底替换
        out = _BIN_CTRL_RE.sub("", out)
        if len(out) < len(text) * 0.7:
            return "[二进制附件原始字节略]"
    return out


_ACP_SUMMARIZER = None
_LAST_SUMMARIZER_LABEL = [""]


def set_acp_summarizer(fn):
    """注册官方 ACP 摘要执行器（默认使用官方 Gemini 4 Neon，避免误扫无关第三方中转站）。"""
    global _ACP_SUMMARIZER
    _ACP_SUMMARIZER = fn


SYS = """你是高保真技术对话归档摘要器。把这段历史对话温和精简为详尽、高密度的工程上下文交接文档。摘要不是原始证据：保留原文归档索引，无法确认或不完整之处明确标记，不宣称绝对无损。

严格要求：
1. 【纯文本输出】严禁调用任何工具、严禁读写文件或执行命令，直接输出摘要正文，不要任何寒暄或元说明。
2. 【温和压缩、绝不粗暴概括】目标保留原有效信息量的 20%~35%（约 3~5 倍温和浓缩），宁可详尽也绝不把大段技术细节压成几句空泛提纲。
3. 【完整保留所有硬信息】所有具体数字（端口、IP、token 数、耗时、测试数、阈值、版本号、配额、磁盘/内存/金额）、文件路径、函数名、类名、行号、配置键名、URL、artifact_id 必须逐字保留。
4. 【保留因果与推理链】保留用户的明确需求、偏好、约束、否定过的方案，以及每个技术决策背后的完整根因分析、排查过程、反例和权衡理由。
5. 【保留关键代码/命令/报错】核心代码片段、Shell 命令、配置项与报错原文逐字保留；不确定的信息明确标注，不推断补全。
6. 【严格区分状态】明确区分：用户诉求 / 助手声称已改 / 工具证据实测通过 / 已否决推翻方案 / 推测或待验证 / 阻塞与下一步；绝不把未验证猜测升级为既定事实，也绝不把单项目临时状态混写成全局偏好。
7. 【完整保留安全与授权边界】用户设定的禁止事项、前置确认条件、目录/环境隔离边界、最新纠正意见与未解决分歧必须原样保留，严禁截掉句尾限制条件。
8. 【只删纯噪音】仅去除客套寒暄、重复确认、冗长无关刷屏；按时间阶段或专题清晰分段组织。"""


def _resolve_summarizers():
    """按优先级返回全部可用的摘要上游候选列表（支持故障自动顺延回退，绝不硬编码明文 API Key）。"""
    cands = []
    seen = set()

    def _add(item):
        k = (item.get("api") or "chat", item.get("base"), item.get("model"), item.get("key"))
        if k not in seen and item.get("base") and item.get("key") and item.get("model"):
            seen.add(k)
            cands.append(item)

    env_key = (os.environ.get("AGY_SUMMARY_KEY") or "").strip()
    env_base = (os.environ.get("AGY_SUMMARY_BASE") or "").strip()
    if env_key and env_base:
        _add({"id": "env", "api": "chat", "base": env_base.rstrip("/"), "key": env_key, "model": DEFAULT_SUMMARY_MODEL, "trust": "trusted"})

    try:
        import providers as P
        provs = P.load_providers()
    except Exception:
        return cands

    # 优先将 trusted 上游排在 untrusted 之前，减少跨信任域概率
    provs_sorted = sorted(provs, key=lambda p: 0 if p.get("trust") == "trusted" else 1)

    # 1. 优先：原生 chat 协议且含默认轻量模型（非 gemini-bridge）
    for p in provs_sorted:
        if (p.get("kind") or "openai") != "openai" or (p.get("api") or "chat") != "chat":
            continue
        base = P._norm_base(p.get("base") or "")
        key = (p.get("key") or "").strip()
        models = p.get("models") or []
        if key and base and DEFAULT_SUMMARY_MODEL in models and "gemini-bridge" not in base and "127.0.0.1:3020" not in base:
            _add({"id": p.get("id") or "chat", "api": "chat", "base": base, "key": key, "model": DEFAULT_SUMMARY_MODEL, "trust": p.get("trust") or "untrusted"})

    # 2. 次优：其余原生 chat 协议上游（优先非 claude 独享模型，兼容 kuaiapi 等）
    for p in provs_sorted:
        if (p.get("kind") or "openai") != "openai" or (p.get("api") or "chat") != "chat":
            continue
        base = P._norm_base(p.get("base") or "")
        key = (p.get("key") or "").strip()
        models = p.get("models") or []
        if not (key and base and models) or "gemini-bridge" in base or "127.0.0.1:3020" in base:
            continue
        picked = next((m for m in models if "claude" not in m.lower()), models[0])
        _add({"id": p.get("id") or "chat", "api": "chat", "base": base, "key": key, "model": picked, "trust": p.get("trust") or "untrusted"})

    # 3. 备选：Responses 协议上游
    for p in provs_sorted:
        if (p.get("kind") or "openai") != "openai" or (p.get("api") or "chat") != "responses":
            continue
        base = P._norm_base(p.get("base") or "")
        key = (p.get("key") or "").strip()
        models = p.get("models") or []
        if key and base and models:
            m = DEFAULT_SUMMARY_MODEL if DEFAULT_SUMMARY_MODEL in models else models[0]
            _add({"id": p.get("id") or "resp", "api": "responses", "base": base, "key": key, "model": m, "trust": p.get("trust") or "untrusted"})

    # 4. 免费兜底：Gemini Bridge（即使所有付费中转余额用光也能正常高保真压缩）
    for p in provs_sorted:
        if (p.get("kind") or "openai") != "openai":
            continue
        base = P._norm_base(p.get("base") or "")
        key = (p.get("key") or "").strip()
        models = p.get("models") or []
        if key and base and models and ("gemini-bridge" in base or "127.0.0.1:3020" not in base and p.get("bridgeStats") or "127.0.0.1:3020" in base):
            _add({"id": p.get("id") or "bridge", "api": "chat", "base": base, "key": key, "model": models[0], "is_bridge": True, "trust": p.get("trust") or "trusted"})

    return cands


def _resolve_summarizer():
    """兼容旧接口：返回首选摘要配置。"""
    cands = _resolve_summarizers()
    return cands[0] if cands else None


_LAST_OK_LOCK = threading.Lock()
_LAST_OK_CAND = {"cand": None, "at": 0.0}
_BAD_CANDS = {}  # cand_key -> expire_ts
_LAST_CALL_ERR = [""]


def _load():
    with _COMP_LOCK:
        try:
            with open(STATE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}


def _save(d):
    with _COMP_LOCK:
        try:
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            tmp = STATE + ".tmp.%d" % threading.get_ident()
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, STATE)
        except Exception:
            try:
                os.unlink(tmp)
            except (OSError, UnboundLocalError):
                pass
            raise


def _call_one(cfg, messages, timeout=90):
    api = cfg.get("api") or "chat"
    headers = {
        "content-type": "application/json",
        "authorization": "Bearer " + cfg["key"],
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    if api == "responses":
        sys_txt = "\n".join(m.get("content", "") for m in messages if m.get("role") == "system")
        inp = [
            {"role": m.get("role") or "user", "content": [{"type": "input_text", "text": str(m.get("content") or "")}]}
            for m in messages if m.get("role") != "system"
        ]
        body = {"model": cfg["model"], "instructions": sys_txt, "input": inp,
                "max_output_tokens": 16384, "store": False}
        if cfg.get("effort"):
            body["reasoning"] = {"effort": "none" if cfg["effort"] in ("standard", "off") else cfg["effort"]}
        url = cfg["base"].rstrip("/") + "/v1/responses"
    else:
        body = {"model": cfg["model"], "messages": messages, "max_tokens": 16384}
        if cfg.get("effort"):
            body["reasoning_effort"] = "none" if cfg["effort"] in ("standard", "off") else cfg["effort"]
        if cfg.get("is_bridge"):
            body.pop("temperature", None)
            headers["X-Gpro-Compat"] = "lenient"
        url = cfg["base"].rstrip("/") + "/v1/chat/completions"

    def _post_json(payload_body):
        try:
            import providers as P
            client = P._get_httpx_client()
        except Exception:
            client = None
        if client is not None and getattr(urllib.request.urlopen, "__module__", "") == "urllib.request":
            import httpx as _hx
            tm = _hx.Timeout(connect=8.0, read=float(timeout), write=20.0, pool=8.0)
            r = client.post(url, headers=headers, json=payload_body, timeout=tm)
            if r.status_code >= 400:
                err_txt = r.text[:200]
                raise urllib.error.HTTPError(url, r.status_code, err_txt, r.headers, None)
            return r.json()
        req = urllib.request.Request(url, data=json.dumps(payload_body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=min(timeout, 45), context=_SSL_CTX) as r:
            return json.loads(r.read(2 * 1024 * 1024))

    # 拒绝参数即保留原文，不静默撤掉思考档位再重试。
    d = _post_json(body)
    if not isinstance(d, dict) or d.get("error") or d.get("errors"):
        raise RuntimeError("摘要上游返回错误状态，已保留原文")
    if api == "responses":
        if d.get("status") not in (None, "completed"):
            raise RuntimeError("status=%s" % d.get("status"))
        parts = []
        for it in (d.get("output") or []):
            for c in (it.get("content") or []):
                if c.get("type") in ("output_text", "text") and c.get("text"):
                    parts.append(c["text"])
        return _require_summary("".join(parts))
    choice = (d.get("choices") or [{}])[0]
    fr = choice.get("finish_reason")
    if fr not in (None, "stop", "end_turn"):
        raise RuntimeError("finish_reason=%s" % fr)
    return _require_summary((choice.get("message") or {}).get("content", ""))


def summary_route(model_value="", effort=""):
    """仅选择会话原上游；路由不含密钥，不按额度/信任标签自动跨供应商。"""
    value = (model_value or "").strip()
    if value.startswith("relay:"):
        parts = value.split(":", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            raise ValueError("摘要路由缺少原供应商或模型，已保留原文")
        return {"kind": "relay", "provider": parts[1], "model": parts[2], "effort": effort or ""}
    return {"kind": "official"}


_CALL_LOCAL = threading.local()


def _call_status(label="", error=""):
    _CALL_LOCAL.label = label
    _CALL_LOCAL.error = error
    # 兼容旧调用方；后台摘要归账使用线程局部值，不借用其他会话的状态。
    _LAST_SUMMARIZER_LABEL[0] = label
    _LAST_CALL_ERR[0] = error


def summary_error_reason(text):
    """识别作为整个响应返回的服务报错，不删除正常摘要中引用的报错证据。"""
    if not isinstance(text, str) or not text.strip():
        return "empty"
    body = re.sub(r"^原始历史归档：[^\n]*\n*", "", text.strip())
    # 只判断正文开头；“故障分析：HTTP 401 ...”等正常历史总结不能被误杀。
    lead = re.sub(r"^[\s\ufeff⚠️❌🚫>]*", "", body).strip()
    patterns = (
        r"(?:individual\s+quota\s+(?:reached|exceeded)|quota\s+(?:exceeded|exhausted)|"
        r"resource[_ ]exhausted|rate[_ ]limit[_ ]exceeded)\b",
        r"(?:invalid[_ ]api[_ ]key|unauthorized|authentication[_ ]error|"
        r"insufficient[_ ]quota|service\s+unavailable|bad\s+gateway)\b",
        r"(?:error\s*[:：]\s*|HTTP\s+)(?:401|403|429|500|502|503|504)\b",
        r"(?:请求失败|请求未完成|上游错误|认证失败|配额已耗尽|额度已耗尽|服务暂时不可用)[:：。\s]",
        r"(?:<!doctype\s+html|<html\b)",
    )
    if any(re.match(p, lead, re.I) for p in patterns):
        return "upstream_error_text"
    if lead.startswith("{"):
        try:
            obj = json.loads(lead)
            if isinstance(obj, dict) and (obj.get("error") or obj.get("errors")):
                return "upstream_error_object"
        except (ValueError, TypeError):
            pass
    return ""


def _require_summary(text):
    reason = summary_error_reason(text)
    if reason:
        raise ValueError("无效摘要响应(%s)，已保留原文" % reason)
    return text.strip()


def quarantine_invalid_records():
    """仅隔离明确无效的旧摘要；先受限备份，不删正文/归档，不自动发起模型重建。"""
    with _COMP_LOCK:
        st = _load()
        bad = {sid: rec for sid, rec in st.items() if isinstance(rec, dict)
               and rec.get("summary") and not rec.get("quarantined")
               and summary_error_reason(rec["summary"])}
        if not bad:
            return 0
        folder = os.path.join(os.path.dirname(STATE), "compress_quarantine")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        backup = os.path.join(folder, "invalid-%d-%s.json" % (
            time.time_ns(), hashlib.sha256(json.dumps(bad, sort_keys=True).encode()).hexdigest()[:12]))
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(bad, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        for sid, rec in bad.items():
            st[sid] = {**rec, "quarantined": True, "quarantinedAt": time.time(),
                       "quarantineBackup": os.path.basename(backup),
                       "generation": int(rec.get("generation") or 0) + 1,
                       "lastError": "旧摘要为服务报错，已隔离并备份；保留原文与归档，未自动重建",
                       "retryAfter": time.time() + 300}
        _save(st)
        return len(bad)


def _call(messages, timeout=180, route=None, usage_context=None):
    """同源摘要；失败保留原文，绝不探测其他供应商或消耗另一类账单。"""
    route = dict(route or {"kind": "official"})
    _call_status()
    if route.get("kind") == "official":
        try:
            if _ACP_SUMMARIZER is None:
                raise RuntimeError("官方 ACP 未就绪；未授权跨站摘要")
            call_kwargs = {"model": DEFAULT_ACP_SUMMARY_MODEL, "timeout": timeout}
            if usage_context is not None:
                call_kwargs["usage_context"] = usage_context
            res = _ACP_SUMMARIZER(messages, **call_kwargs)
            txt, used_model = res if isinstance(res, tuple) else (res, DEFAULT_ACP_SUMMARY_MODEL)
            txt = _require_summary(txt)
            _call_status("官方 " + (used_model or DEFAULT_ACP_SUMMARY_MODEL))
            return txt
        except Exception as exc:
            _call_status(error="官方摘要失败(%s)，已保留原文；未切换供应商" % type(exc).__name__)
            return ""
    if route.get("kind") != "relay":
        _call_status(error="摘要路由无效，已阻止外发")
        return ""
    try:
        import providers as P
        pr = P.get_provider(route.get("provider") or "")
        model = route.get("model") or ""
        if not pr or model not in (pr.get("models") or []):
            raise ValueError("原摘要供应商/模型已不可用，禁止自动替换")
        api = pr.get("api") or "chat"
        if (pr.get("kind") or "openai") != "openai" or api not in ("chat", "responses"):
            raise ValueError("原上游摘要协议暂未适配，禁止改用其他供应商")
        cfg = {"id": pr["id"], "base": P._norm_base(pr.get("base") or ""),
               "key": pr.get("key") or "", "model": model, "api": api,
               "effort": route.get("effort") or ""}
        if not cfg["key"] or not cfg["base"]:
            raise ValueError("原摘要上游未配置完整")
        settings = {}
        try:
            with open(os.path.join(_resolve_state_dir(), "settings.json"), encoding="utf-8") as f:
                settings = json.load(f)
        except FileNotFoundError:
            pass
        pv = None
        send_msgs = messages
        if pr.get("trust") != "trusted" and settings.get("privacyShield", True):
            import privacy_vault as PV
            pv = PV.PrivacyVault(session_id="summary", provider_id=pr["id"],
                                 watchlist=settings.get("privacyWatchlist") or [], persist=False)
            send_msgs = pv.mask_obj(messages)
        res = _require_summary(_call_one(cfg, send_msgs, timeout=timeout))
        if pv is not None:
            res = pv.unmask_text(res)
        _call_status("%s/%s（原会话中转账单）" % (pr["id"], model))
        return _require_summary(res)
    except Exception as exc:
        # 不保存 HTTP 原始异常，避免响应正文/带凭据 URL 泄漏到摘要状态。
        _call_status(error="同源中转摘要失败(%s)，已保留原文；未使用官方额度或其他供应商" % type(exc).__name__)
        return ""


def _fmt(msgs):
    out = []
    for m in msgs:
        role = "用户" if m.get("role") == "user" else "助手"
        t = sanitize_binary_blobs((m.get("text") or "").strip())
        if t:
            out.append("%s: %s" % (role, t))
    return "\n".join(out)


def _get_enc():
    global _TIKTOKEN_ENC
    if _TIKTOKEN_ENC is None:
        import tiktoken
        _TIKTOKEN_ENC = tiktoken.get_encoding("o200k_base")
    return _TIKTOKEN_ENC


def count_tokens(value):
    """可用 tokenizer 的精确文本计数（清洗二进制乱码并按固定视觉预算估算内联图片，避免误算数十万假 token）。"""
    enc = _get_enc()
    text = sanitize_binary_blobs(value) if isinstance(value, str) else sanitize_binary_blobs(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    )
    img_cnt = 0
    if "data:image/" in text and ";base64," in text:
        def _repl(_m):
            nonlocal img_cnt
            img_cnt += 1
            return "[image]"
        text = _B64_IMG_RE.sub(_repl, text)
    return len(enc.encode(text, disallowed_special=())) + img_cnt * 1000


def _fingerprint(msgs):
    return hashlib.sha256(json.dumps(msgs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _split_utf8_blocks(text, max_bytes=80_000):
    """兼顾 ACP 单次字节上限；所有分块拼回原文，不丢多字节字符。"""
    if max_bytes < 4:
        raise ValueError("UTF-8 分块上限过小")
    raw = text.encode("utf-8")
    pos = 0
    while pos < len(raw):
        end = min(pos + max_bytes, len(raw))
        try:
            block = raw[pos:end].decode("utf-8")
        except UnicodeDecodeError as exc:
            end = pos + exc.start
            block = raw[pos:end].decode("utf-8")
        yield block
        pos = end


def _summarize_head(head, prev_summary="", prev_covered=0, route=None, usage_context=None):
    """分块全量归档并生成高保真详尽摘要（每块 28k tokens 防细节丢失），支持增量复用已有前缀摘要。"""
    import codecs
    from concurrent.futures import ThreadPoolExecutor
    import agent_tools as AT
    if prev_summary:
        _require_summary(prev_summary)
    archive, _ = AT.save_artifact(json.dumps(head, ensure_ascii=False), prefix="context_")
    if not archive:
        raise RuntimeError("历史归档失败，禁止替换原文")
    target_slice = head[prev_covered:] if (prev_summary and 0 < prev_covered < len(head)) else head
    if not target_slice and prev_summary:
        return prev_summary, archive
    enc = _get_enc()
    raw = _fmt(target_slice)
    ids = enc.encode(raw, disallowed_special=())
    decoder = codecs.getincrementaldecoder("utf-8")()
    chunk_size = SUMMARY_CHUNK_TOKENS
    blocks = []
    for pos in range(0, len(ids), chunk_size):
        token_block = decoder.decode(enc.decode_bytes(ids[pos:pos + chunk_size]), final=pos + chunk_size >= len(ids))
        blocks.extend(_split_utf8_blocks(token_block))

    def _run_block(block):
        block_context = dict(usage_context or {})
        if block_context:
            block_context["role"] = "summary"
        s = _call([{"role": "system", "content": SYS}, {"role": "user", "content": block}],
                 timeout=180, route=route, usage_context=block_context or None)
        if not s:
            err = getattr(_CALL_LOCAL, "error", "")
            detail = ("（%s）" % err) if err else ""
            raise RuntimeError("摘要模型未返回有效结果%s，已保留原文" % detail)
        return _require_summary(s), getattr(_CALL_LOCAL, "label", "")

    if len(blocks) <= 1:
        chunks = [_run_block(b) for b in blocks]
    elif (route or {}).get("kind", "official") == "official" and _ACP_SUMMARIZER is not None:
        # 官方 ACP 无需先探测中转站，直接 4 路并发一波出完，大幅缩短等待时间
        with ThreadPoolExecutor(max_workers=min(4, len(blocks))) as ex:
            chunks = list(ex.map(_run_block, blocks))
    else:
        # 中转通道先用第 1 块探测并缓存健康上游，后续块 4 路并发提速
        first = _run_block(blocks[0])
        with ThreadPoolExecutor(max_workers=min(4, len(blocks) - 1)) as ex:
            rest = list(ex.map(_run_block, blocks[1:]))
        chunks = [first] + rest
    _call_status("; ".join(dict.fromkeys(label for _, label in chunks if label)))
    chunks = [text for text, _ in chunks]
    body_parts = []
    if prev_summary and 0 < prev_covered < len(head):
        # 去掉旧的归档头行，替换为覆盖完整 head 的新归档 ID（绝不做二次摘要以免衰变）
        prev_body = re.sub(r"^原始历史归档：artifact_id=[^\n]+\n*", "", prev_summary.strip())
        if prev_body:
            body_parts.append(prev_body)
    body_parts.extend(chunks)
    summary = "原始历史归档：artifact_id=" + archive + "（需要精确原文时 read_artifact）\n\n" + "\n\n".join(body_parts)
    if count_tokens(summary) >= count_tokens(head):
        raise RuntimeError("摘要没有减少上下文，已保留原文")
    return summary, archive


def _bg_summarize(sid, head, generation, prev_summary="", prev_covered=0, route=None, usage_context=None):
    """分块全量输入并增量复用前缀摘要，不截消息、不二次压缩旧摘要；失败保持原文。"""
    try:
        summary, archive = _summarize_head(head, prev_summary=prev_summary, prev_covered=prev_covered,
                                           route=route, usage_context=usage_context)
        with _COMP_LOCK:
            st = _load()
            cur = st.get(sid) or {}
            if cur.get("generation", 0) != generation:
                return
            st[sid] = {"summary": summary, "covered": len(head), "at": time.time(),
                       "policy": POLICY_VERSION, "fingerprint": _fingerprint(head),
                       "archive": archive, "generation": generation,
                       "route": dict(route or {"kind": "official"}),
                       "summarizer": getattr(_CALL_LOCAL, "label", "")}
            _save(st)
    except Exception as exc:
        with _COMP_LOCK:
            st = _load()
            cur = st.get(sid) or {}
            if cur.get("generation", 0) == generation:
                cur.update({"lastError": str(exc)[:300], "retryAfter": time.time() + 300})
                st[sid] = cur
                _save(st)
    finally:
        with _COMP_LOCK:
            _BG_INFLIGHT.discard(sid)


def get_valid_record(sid, msgs):
    """若该会话存在与当前历史前缀指纹完全匹配的有效高保真摘要记录，则返回该记录。"""
    rec = _load().get(sid) or {}
    cov = int(rec.get("covered") or 0)
    if (not rec.get("quarantined") and not summary_error_reason(rec.get("summary"))
            and rec.get("policy") == POLICY_VERSION and 0 < cov <= len(msgs)
            and rec.get("fingerprint") == _fingerprint(msgs[:cov])):
        return rec
    return None


def _compute_rolling_cut(msgs, keep_recent=KEEP_RECENT, prev_covered=0, effective_tokens=None,
                         target_tokens=TARGET_TOKENS, keep_recent_tokens=KEEP_RECENT_TOKENS):
    """温和滚动切割：
    - 长对话（> target_tokens）：始终保留最近 ~180k tokens 完整原文，仅将最早期超出部分折叠为详尽摘要；
    - 中短对话（手动触发且 <= target_tokens）：保留最近至少 65% 原文，最多折叠最老 ~35%，绝不一刀切到只剩 8 轮。
    """
    limit = max(0, len(msgs) - max(1, int(keep_recent)) * 2)
    if limit <= prev_covered:
        return 0
    total_eff = effective_tokens if effective_tokens is not None else count_tokens(msgs[prev_covered:])
    if total_eff > target_tokens:
        # 只释放超出 keep_recent_tokens 的最早期部分，让压缩后水位落在 ~195k-220k
        need = max(1, total_eff - keep_recent_tokens)
    else:
        # 手动压缩中短会话时温和瘦身：仅折最老 ~35%，保留最近 ~65% 完整原文
        msg_toks = [count_tokens(m) for m in msgs[prev_covered:]]
        need = max(1, int(sum(msg_toks) * (1.0 - MANUAL_KEEP_RATIO)))
    cut = 0
    released = 0
    for i in range(prev_covered, limit):
        released += count_tokens(msgs[i])
        if released >= need and i + 1 < len(msgs) and msgs[i + 1].get("role") == "user":
            cut = i + 1
            break
    if not cut:
        cut = limit
        while cut > prev_covered and msgs[cut].get("role") != "user":
            cut -= 1
    return cut if cut > prev_covered else 0


def trigger_threshold(context_window=0):
    cw = max(0, int(context_window or 0))
    return max(24_000, int(cw * 0.75)) if 0 < cw < int(TRIGGER_TOKENS * 1.15) else TRIGGER_TOKENS


def _defer(sid, reason):
    with _COMP_LOCK:
        st = _load()
        rec = st.get(sid) or {}
        if rec.get("deferredReason") != reason:
            rec["deferredReason"] = reason
            st[sid] = rec
            _save(st)


def trigger_async(sid, msgs, keep_recent=KEEP_RECENT, *, effective_tokens=None,
                  context_window=0, route=None, handoff_max_bytes=0, usage_context=None):
    """真实原生水位负责触发；切分仍按可见正文预算，禁止把工具膨胀量当成可删正文。"""
    rec = _load().get(sid) or {}
    if rec.get("quarantined"):
        _defer(sid, "旧摘要无效已隔离：保留原文；请手动重新压缩，未自动调用模型")
        return False
    prev = get_valid_record(sid, msgs)
    prev_summary = (prev.get("summary") or "") if prev else ""
    prev_cov = int(prev.get("covered") or 0) if prev else 0
    local_tokens = count_tokens(msgs[prev_cov:]) + count_tokens(prev_summary)
    native_tokens = max(0, int(effective_tokens or 0))
    if effective_tokens is not None and max(local_tokens, native_tokens) < trigger_threshold(context_window):
        return False
    # 可见历史短、原生工具上下文很大时，也允许温和折叠最早部分；至少保留最近完整一轮。
    if native_tokens >= trigger_threshold(context_window):
        keep_recent = min(keep_recent, max(1, len(msgs) // 4))
    cut = _compute_rolling_cut(msgs, keep_recent=keep_recent, prev_covered=prev_cov,
                               effective_tokens=local_tokens)
    if cut <= prev_cov:
        _defer(sid, "近期原文保护：没有可安全折叠的历史，保持原会话")
        return False
    # 近期原文本身已超过传输上限时，先暂缓，避免付费生成无法使用的摘要。
    if handoff_max_bytes and len(_fmt(msgs[cut:]).encode("utf-8")) + 4096 > handoff_max_bytes:
        _defer(sid, "近期原文超出完整交接上限：未截断、未生成摘要、保持原会话")
        return False
    rec = _load().get(sid) or {}
    cov = int(rec.get("covered") or 0)
    if (get_valid_record(sid, msgs) and cov >= cut):
        return True
    with _COMP_LOCK:
        if sid not in _BG_INFLIGHT and time.time() >= rec.get("retryAfter", 0):
            _BG_INFLIGHT.add(sid)
            threading.Thread(
                target=_bg_summarize,
                args=(sid, list(msgs[:cut]), rec.get("generation", 0), prev_summary, prev_cov,
                      dict(route or {"kind": "official"})),
                kwargs={"usage_context": dict(usage_context or {})},
                daemon=True,
            ).start()
            return True
    return False


def _compact_now_inner(sid, msgs, keep_recent=KEEP_RECENT, route=None, usage_context=None):
    """立即执行一次温和滚动高保真归档+摘要（保留近期 ~180k 原文，增量复用前缀摘要，默认走官方 Gemini 4 Neon）。"""
    before_tok = count_tokens(msgs)
    prev = get_valid_record(sid, msgs)
    prev_summary = (prev.get("summary") or "") if prev else ""
    prev_cov = int(prev.get("covered") or 0) if prev else 0
    eff_tok = count_tokens(msgs[prev_cov:]) + count_tokens(prev_summary)
    cut = _compute_rolling_cut(msgs, keep_recent=keep_recent, prev_covered=prev_cov, effective_tokens=eff_tok)
    if cut <= 0:
        if prev and prev_cov > 0:
            # 已有温和滚动摘要且当前有效上下文未继续超标，直接复用
            summary = prev_summary
            archive = prev.get("archive") or ""
            head = list(msgs[:prev_cov])
            kept = list(msgs[prev_cov:])
            after_tok = count_tokens(summary) + count_tokens(kept)
            return {
                "summary": summary,
                "archive": archive,
                "covered": len(head),
                "kept": len(kept),
                "chars": len(summary),
                "beforeTokens": before_tok,
                "afterTokens": after_tok,
                "generation": int(prev.get("generation") or 0),
                "summarizer": prev.get("summarizer") or _LAST_SUMMARIZER_LABEL[0],
            }
        raise ValueError("当前对话不足 %d 轮，无需压缩" % keep_recent)
    head = list(msgs[:cut])
    kept = list(msgs[cut:])
    start_generation = int((_load().get(sid) or {}).get("generation") or 0)
    summary, archive = _summarize_head(head, prev_summary=prev_summary, prev_covered=prev_cov,
                                       route=route, usage_context=usage_context)
    after_tok = count_tokens(summary) + count_tokens(kept)
    with _COMP_LOCK:
        st = _load()
        cur = st.get(sid) or {}
        gen = int(cur.get("generation") or 0)
        if gen != start_generation:
            raise ValueError("摘要期间历史已撤回或重置，丢弃过期结果并保留原文")
        st[sid] = {
            "summary": summary,
            "covered": len(head),
            "at": time.time(),
            "policy": POLICY_VERSION,
            "fingerprint": _fingerprint(head),
            "archive": archive,
            "generation": gen,
            "route": dict(route or {"kind": "official"}),
            "summarizer": getattr(_CALL_LOCAL, "label", ""),
        }
        _save(st)
    return {
        "summary": summary,
        "archive": archive,
        "covered": len(head),
        "kept": len(kept),
        "chars": len(summary),
        "beforeTokens": before_tok,
        "afterTokens": after_tok,
        "generation": gen,
        "summarizer": getattr(_CALL_LOCAL, "label", ""),
    }


def compact_now(sid, msgs, keep_recent=KEEP_RECENT, route=None, usage_context=None):
    """同会话手动/自动摘要互斥，防止重复付费；失败不替换原文。"""
    with _COMP_LOCK:
        if sid in _BG_INFLIGHT:
            raise ValueError("该会话摘要正在生成，请勿重复提交；原文仍保留")
        _BG_INFLIGHT.add(sid)
    try:
        return _compact_now_inner(sid, msgs, keep_recent=keep_recent, route=route,
                                  usage_context=usage_context)
    finally:
        with _COMP_LOCK:
            _BG_INFLIGHT.discard(sid)


def build(sid, msgs, request_overhead=None, context_window=0, route=None):
    """在有效上下文达到触发水位时后台温和滚动压缩；支持按小窗口模型自适应下调安全触发水位。

    request_overhead 包括实际 system/tools/附件描述；None 时仅计历史。
    首次后台压缩尚未就绪时不丢历史，容量保护由调用端明确报错。
    """
    rec = _load().get(sid) or {}
    if rec.get("quarantined"):
        return "", msgs, False
    cov = int(rec.get("covered") or 0)
    valid = bool(get_valid_record(sid, msgs))
    summary = rec.get("summary", "") if valid else ""
    effective = msgs[cov:] if summary else msgs
    tokens = count_tokens(effective) + count_tokens(summary) + count_tokens(request_overhead or "")

    eff_trigger = TRIGGER_TOKENS
    eff_target = TARGET_TOKENS
    eff_keep_toks = KEEP_RECENT_TOKENS
    cw = int(context_window or 0)
    if 0 < cw < int(TRIGGER_TOKENS * 1.15):
        eff_trigger = max(24_000, int(cw * 0.75))
        eff_target = max(18_000, int(cw * 0.58))
        eff_keep_toks = max(14_000, int(cw * 0.50))

    if tokens < eff_trigger:
        return summary, effective, bool(summary)
    prev_cov = cov if summary else 0
    cut = _compute_rolling_cut(
        msgs,
        keep_recent=KEEP_RECENT,
        prev_covered=prev_cov,
        effective_tokens=tokens,
        target_tokens=eff_target,
        keep_recent_tokens=eff_keep_toks,
    )
    if cut <= prev_cov:
        return summary, effective, bool(summary)
    with _COMP_LOCK:
        if sid not in _BG_INFLIGHT and time.time() >= rec.get("retryAfter", 0):
            _BG_INFLIGHT.add(sid)
            threading.Thread(
                target=_bg_summarize,
                args=(sid, list(msgs[:cut]), rec.get("generation", 0), summary, prev_cov, dict(route or {"kind": "official"})),
                daemon=True,
            ).start()
    return summary, effective, bool(summary)


def info(sid):
    st = _load()
    return st.get(sid) or {}


def reset(sid):
    with _COMP_LOCK:
        st = _load()
        st[sid] = {"resetAt": time.time(), "summary": "", "covered": 0,
                   "generation": (st.get(sid) or {}).get("generation", 0) + 1}
        _save(st)
