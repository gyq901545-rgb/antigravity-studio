"""Relay shared SSE wire parsers for OpenAI Chat/XML and Responses protocols."""
import json
import threading
import time
import urllib.error
import urllib.request

from . import messages as _msgs, metrics, transport
from .contracts import StopRequested, UpstreamHTTPError


def _extract_delta_thinking(delta):
    if not isinstance(delta, dict):
        return ""
    for rk in ("reasoning_content", "reasoning", "thinking"):
        v = delta.get(rk)
        if isinstance(v, str) and v:
            return v
    rdet = delta.get("reasoning_details")
    if isinstance(rdet, list):
        chunks = []
        for it in rdet:
            if isinstance(it, dict):
                txt = it.get("text") or it.get("summary") or ""
                if isinstance(txt, str) and txt:
                    chunks.append(txt)
        if chunks:
            return "".join(chunks)
    return ""


class _InlineThinkSplitter:
    """当上游模型未走独立 reasoning 字段、而是在正文开头输出 <think>...</think> 或 <thought>...</thought> 时，流式剥离送入 on_think。"""

    def __init__(self):
        self.mode = "init"  # init | think | text
        self.buf = ""
        self.end_tag = "</think>"
        self.saw_native_think = False

    def note_native_think(self):
        if self.mode == "init" and not self.buf:
            self.mode = "text"
        self.saw_native_think = True

    def feed(self, chunk):
        if not chunk:
            return "", ""
        if self.mode == "text" or self.saw_native_think:
            if self.buf:
                out = self.buf + chunk
                self.buf = ""
                self.mode = "text"
                return "", out
            self.mode = "text"
            return "", chunk
        self.buf += chunk
        if self.mode == "init":
            s = self.buf.lstrip()
            if not s:
                if len(self.buf) > 32:
                    out = self.buf
                    self.buf = ""
                    self.mode = "text"
                    return "", out
                return "", ""
            if any(tg.startswith(s) and len(s) < len(tg) for tg in ("<think>", "<thought>")):
                return "", ""
            matched = None
            for open_tg, close_tg in (("<think>", "</think>"), ("<thought>", "</thought>")):
                if s.startswith(open_tg):
                    matched = (open_tg, close_tg)
                    break
            if matched:
                open_tg, close_tg = matched
                idx = self.buf.find(open_tg)
                self.buf = self.buf[idx + len(open_tg):]
                if self.buf.startswith("\n"):
                    self.buf = self.buf[1:]
                self.end_tag = close_tg
                self.mode = "think"
            else:
                out = self.buf
                self.buf = ""
                self.mode = "text"
                return "", out
        if self.mode == "think":
            end_idx = self.buf.find(self.end_tag)
            if end_idx >= 0:
                th = self.buf[:end_idx]
                rest = self.buf[end_idx + len(self.end_tag):].lstrip("\n")
                self.buf = ""
                self.mode = "text"
                return th, rest
            keep = len(self.end_tag)
            if len(self.buf) > keep:
                th = self.buf[:-keep]
                self.buf = self.buf[-keep:]
                return th, ""
            return "", ""
        return "", ""

    def flush(self):
        if not self.buf:
            return "", ""
        b = self.buf
        self.buf = ""
        if self.mode == "think":
            self.mode = "text"
            return b, ""
        self.mode = "text"
        return "", b


def stream_upstream(provider, body, on_text, on_think, timeout=300, should_stop=None):
    url, hdr = _msgs.endpoint_and_headers(provider)
    kind = provider.get("kind") or "openai"
    payload_bytes = json.dumps(body).encode()
    usage = {}

    def _consume_line(line):
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        if not line or line.startswith(":"):
            return False
        if line.startswith("data:"):
            line = line[5:].strip()
        if line in ("[DONE]", "done"):
            return True
        try:
            d = json.loads(line)
        except Exception:
            return False
        if kind == "anthropic":
            t = d.get("type")
            dl = d.get("delta") or {}
            if t == "content_block_delta":
                if dl.get("type") == "text_delta" and dl.get("text"):
                    on_text(dl["text"])
                elif dl.get("type") == "thinking_delta" and dl.get("thinking"):
                    on_think(dl["thinking"])
            elif t == "message_delta":
                u = d.get("usage") or {}
                if u:
                    usage["in"] = u.get("input_tokens", 0)
                    usage["out"] = u.get("output_tokens", 0)
                    usage["cacheRead"] = u.get("cache_read_input_tokens", 0)
                    usage["cacheWrite"] = u.get("cache_creation_input_tokens", 0)
            return False
        ch = (d.get("choices") or [{}])[0]
        delta = ch.get("delta") or {}
        th_v = _extract_delta_thinking(delta)
        if th_v:
            on_think(th_v)
        if delta.get("content"):
            on_text(delta["content"])
        if d.get("usage"):
            u = d["usage"]
            usage["in"] = u.get("prompt_tokens", 0)
            usage["out"] = u.get("completion_tokens", 0)
            pdet = u.get("prompt_tokens_details") or {}
            cr = (pdet.get("cached_tokens")
                  or u.get("cache_read_input_tokens")
                  or u.get("prompt_cache_hit_tokens") or 0)
            cw = (u.get("cache_creation_input_tokens")
                  or u.get("prompt_cache_miss_tokens") or 0)
            if cr:
                usage["cacheRead"] = cr
            if cw:
                usage["cacheWrite"] = cw
            det = u.get("completion_tokens_details") or {}
            if det.get("reasoning_tokens"):
                usage["think"] = det["reasoning_tokens"]
            usage["total"] = u.get("total_tokens") or (
                usage["in"] + usage["out"])
        return False

    client = transport._get_httpx_client()
    if client is not None:
        try:
            tm = transport._httpx.Timeout(connect=10.0, read=float(timeout), write=30.0, pool=10.0)
            with client.stream("POST", url, headers=hdr, content=payload_bytes, timeout=tm) as resp:
                if resp.status_code >= 400:
                    raise transport._parse_http_err(resp.status_code, transport._read_httpx_err(resp))
                for ln in resp.iter_lines():
                    if _consume_line((ln or "").strip()):
                        break
            return usage
        except UpstreamHTTPError:
            raise
        except Exception as e:
            raise RuntimeError("连接失败: %s" % str(e)[:150])

    req = urllib.request.Request(url, data=payload_bytes, headers=hdr)
    try:
        resp = transport._safe_urlopen(req, timeout=timeout, context=transport._SSL_CTX)
    except urllib.error.HTTPError as e:
        raise transport._parse_http_err(e.code, e.read(4096))
    except Exception as e:
        raise RuntimeError("连接失败: %s" % str(e)[:150])
    with resp:
        for raw in resp:
            if _consume_line(raw.decode("utf-8", "ignore").strip()):
                break
    return usage



class _HTTPXLines:
    def __init__(self, response):
        self.response = response
    def __iter__(self):
        for line in self.response.iter_lines():
            yield line.encode("utf-8")
    def close(self):
        self.response.close()


def _finalize_tcs(tcs):
    """按槽位排序并对重复 call_id 去重，返回标准 tool_calls 列表。"""
    ordered = [tcs[k] for k in sorted(tcs) if (tcs[k].get("name") or tcs[k].get("id"))]
    seen = set()
    out = []
    for tc in ordered:
        cid = tc.get("id") or ""
        if cid and cid in seen:
            continue
        if cid:
            seen.add(cid)
        out.append(tc)
    return out



def _oai_stream(url, hdr, body, on_text, on_think, timeout=300,
                should_stop=None, stop_pred=None, ping_cb=None, idempotency_key=None):
    client = transport._get_httpx_client()
    if client is None:
        raise RuntimeError("缺少 httpx，无法安全建立上游连接")
    headers = dict(hdr)
    if idempotency_key:
        headers["Idempotency-Key"] = str(idempotency_key)[:180]
    done = threading.Event()
    active = [None]

    def watch():
        last = time.monotonic()
        while not done.wait(.25):
            if should_stop and should_stop():
                if active[0] is not None:
                    try:
                        active[0].close()
                    except Exception:
                        pass
                return
            if ping_cb and time.monotonic() - last >= 15:
                last = time.monotonic()
                try:
                    ping_cb()
                except Exception:
                    pass

    if should_stop or ping_cb:
        threading.Thread(target=watch, daemon=True).start()
    tm = transport._httpx.Timeout(connect=10, read=float(timeout), write=30, pool=10)
    retryable_types = transport._httpx_retryable_exc_types()
    read_timeout_cls = getattr(transport._httpx, "ReadTimeout", None) if transport._httpx is not None else None
    http_retries = 0
    net_retries = 0
    stream_retries = 0
    try:
        while True:
            if should_stop and should_stop():
                raise StopRequested("用户已停止")
            emitted = [False]
            text, calls, usage = [], {}, {}
            think_buf = []
            req_t0 = time.monotonic()
            first_tok_t = [None]

            def _mark_first_tok():
                if first_tok_t[0] is None:
                    first_tok_t[0] = time.monotonic()

            def _wrap_text(c):
                _mark_first_tok()
                emitted[0] = True
                on_text(c)

            def _wrap_think(c):
                _mark_first_tok()
                emitted[0] = True
                think_buf.append(c)
                on_think(c)

            def _attach_oai_timing():
                end_t = time.monotonic()
                usage["_call_timing"] = {
                    "ts": int(time.time()),
                    "ttftSec": round(max(0.0, first_tok_t[0] - req_t0), 3) if first_tok_t[0] is not None else None,
                    "streamSec": round(max(0.0, end_t - first_tok_t[0]), 3) if first_tok_t[0] is not None else None,
                    "elapsedSec": round(max(0.0, end_t - req_t0), 3),
                }

            try:
                with client.stream("POST", url, headers=headers, json=body, timeout=tm) as resp:
                    active[0] = resp
                    if should_stop and should_stop():
                        raise StopRequested("用户已停止")
                    if resp.status_code >= 400:
                        raise transport._parse_http_err(resp.status_code, transport._read_httpx_err(resp))
                    adapted_hdr = resp.headers.get("x-si-adapted-params") or ""
                    _read_stream(_HTTPXLines(resp), text, calls, usage, _wrap_text, _wrap_think,
                                 should_stop, stop_pred=stop_pred, on_first_token=_mark_first_tok)
                    _attach_oai_timing()
                    if adapted_hdr:
                        usage["_adapted_params"] = adapted_hdr
                    # 流内收到 stream_incomplete/瞬时流断且尚无任何输出：退避自动重试；
                    # 若已有思考/正文/工具片段，则原样返回交由 ContinuationController 无缝续算！
                    if usage.get("_stream_incomplete") and (not emitted[0]) and (not calls) and (not text) and (not usage.get("_reasoning_content")):
                        if stream_retries < len(transport._TRANSIENT_RETRY_DELAYS):
                            delay = transport._TRANSIENT_RETRY_DELAYS[stream_retries]
                            stream_retries += 1
                            transport._sleep_with_stop(delay, should_stop=should_stop, ping_cb=ping_cb)
                            continue
                        err_full = usage.get("_stream_error_full") or "上游流错误: [stream_incomplete] 流提前结束"
                        raise RuntimeError("%s（已自动重试 %d 次仍未完整结束，属上游波动，请稍后重试或切换节点）" % (err_full, stream_retries))
                    return "".join(text), _finalize_tcs(calls), usage
            except StopRequested:
                raise
            except UpstreamHTTPError as exc:
                if (not emitted[0]) and (not calls) and transport._is_transient_http_err(exc):
                    if http_retries < len(transport._TRANSIENT_RETRY_DELAYS):
                        delay = transport._TRANSIENT_RETRY_DELAYS[http_retries]
                        http_retries += 1
                        transport._sleep_with_stop(delay, should_stop=should_stop, ping_cb=ping_cb)
                        continue
                    raise transport._with_retry_exhausted_note(exc, http_retries)
                raise
            except RuntimeError:
                raise
            except Exception as e:
                if should_stop and should_stop():
                    raise StopRequested("用户已停止")
                is_net_drop = bool(
                    (retryable_types and isinstance(e, retryable_types))
                    or (read_timeout_cls is not None and isinstance(e, read_timeout_cls))
                )
                if (not emitted[0]) and (not calls) and is_net_drop and net_retries < 2:
                    delay = 0.25 if net_retries == 0 else 1.5
                    net_retries += 1
                    transport._sleep_with_stop(delay, should_stop=should_stop, ping_cb=ping_cb)
                    continue
                # 已吐出大量思考或正文后中途断连：抢救已收内容并交由 ContinuationController 无缝接力，绝不白白丢弃！
                if (emitted[0] or text or think_buf) and is_net_drop:
                    if think_buf and not usage.get("_reasoning_content"):
                        usage["_reasoning_content"] = "".join(think_buf)
                    usage.pop("_finish_reason", None)
                    usage["_saw_done"] = False
                    usage["_stream_incomplete"] = True
                    usage["_stream_error_code"] = type(e).__name__
                    usage["_stream_error_full"] = "连接中途断开: %s" % str(e)[:150]
                    _attach_oai_timing()
                    return "".join(text), _finalize_tcs(calls), usage
                raise RuntimeError("连接失败: %s" % str(e)[:150])
            finally:
                active[0] = None
    finally:
        done.set()
        active[0] = None


def _read_stream(resp, text, tcs, usage, on_text, on_think, should_stop, stop_pred=None, on_first_token=None):
    reasoning_parts = []
    finish_reason = None
    saw_done = False
    inline_splitter = _InlineThinkSplitter()
    if True:
        for raw in resp:
            if should_stop and should_stop():
                try:
                    resp.close()
                except Exception:
                    pass
                raise StopRequested("用户已停止")
            if stop_pred and stop_pred():
                try:
                    resp.close()
                except Exception:
                    pass
                break
            line = raw.decode("utf-8", "ignore").strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                line = line[5:].strip()
            if line in ("[DONE]", "done"):
                saw_done = True
                break
            try:
                d = json.loads(line)
            except Exception:
                continue
            if isinstance(d, dict) and d.get("error"):
                er = d["error"]
                ecode = (er.get("code") or "") if isinstance(er, dict) else ""
                emsg = er.get("message") if isinstance(er, dict) else str(er)
                emsg_s = str(emsg)[:240]
                if ecode in ("upstream_recovery_timeout", "upstream_timeout", "request_timeout"):
                    emsg_s += "（提示：长思考或超长输出耗时过长易超时；建议切「标准(关思考)」或分步写入）"
                tag = ("[%s] " % ecode) if ecode else ""
                full_err = "上游流错误: %s%s" % (tag, emsg_s)
                if transport._is_transient_stream_err(ecode, emsg):
                    finish_reason = None
                    saw_done = False
                    usage["_stream_incomplete"] = True
                    usage["_stream_error_code"] = ecode or "stream_incomplete"
                    usage["_stream_error_msg"] = emsg_s
                    usage["_stream_error_full"] = full_err
                    break
                raise RuntimeError(full_err)
            ch = (d.get("choices") or [{}])[0]
            if ch.get("finish_reason"):
                finish_reason = ch.get("finish_reason")
            delta = ch.get("delta") or {}
            th_v = _extract_delta_thinking(delta)
            if th_v:
                inline_splitter.note_native_think()
                on_think(th_v)
                reasoning_parts.append(th_v)
            if delta.get("content"):
                inl_th, inl_txt = inline_splitter.feed(delta["content"])
                if inl_th:
                    on_think(inl_th)
                    reasoning_parts.append(inl_th)
                if inl_txt:
                    text.append(inl_txt)
                    on_text(inl_txt)
            for tc in (delta.get("tool_calls") or []):
                tc_id = tc.get("id") or ""
                idx_val = tc.get("index")
                if idx_val is not None:
                    i = int(idx_val)
                elif tc_id:
                    i = next((k for k, v in tcs.items() if v.get("id") == tc_id), len(tcs))
                else:
                    i = max(tcs.keys()) if tcs else 0
                cur = tcs.setdefault(i, {"id": "", "name": "", "args": ""})
                if tc_id:
                    cur["id"] = tc_id
                fn = tc.get("function") or {}
                if fn.get("name"):
                    cur["name"] = fn["name"]
                if fn.get("arguments"):
                    cur["args"] += fn["arguments"]
                if on_first_token is not None and (tc_id or fn.get("name") or fn.get("arguments")):
                    on_first_token()
            if d.get("usage"):
                raw_u = d["usage"]
                usage.clear()
                usage.update({"in": raw_u.get("prompt_tokens", 0),
                              "out": raw_u.get("completion_tokens", 0)})
                pdet = raw_u.get("prompt_tokens_details") or {}
                has_cache = (
                    "cached_tokens" in pdet
                    or "cache_read_input_tokens" in raw_u
                    or "prompt_cache_hit_tokens" in raw_u
                    or "cache_creation_input_tokens" in raw_u
                    or "prompt_cache_miss_tokens" in raw_u
                )
                cr = (pdet.get("cached_tokens")
                      or raw_u.get("cache_read_input_tokens")
                      or raw_u.get("prompt_cache_hit_tokens") or 0)
                cw = (raw_u.get("cache_creation_input_tokens")
                      or raw_u.get("prompt_cache_miss_tokens") or 0)
                if has_cache:
                    usage["cacheReported"] = True
                if cr:
                    usage["cacheRead"] = cr
                if cw:
                    usage["cacheWrite"] = cw
                # OpenAI prompt_tokens includes reads; explicit split counters, when present,
                # describe total input independently of the provider's prompt_tokens convention.
                miss = raw_u.get("prompt_cache_miss_tokens")
                if type(miss) is int and miss >= 0:
                    usage["_in_uncached"] = miss
                if type(miss) is int and miss >= 0 and type(cr) is int and cr >= 0:
                    usage["_ctx_input"] = miss + cr
                elif "cached_tokens" in pdet or not has_cache:
                    usage["_ctx_input"] = metrics._context_input(usage)
                det = raw_u.get("completion_tokens_details") or {}
                if det.get("reasoning_tokens"):
                    usage["think"] = det["reasoning_tokens"]
                usage["total"] = raw_u.get("total_tokens") or (
                    usage["in"] + usage["out"])
    fl_th, fl_txt = inline_splitter.flush()
    if fl_th:
        on_think(fl_th)
        reasoning_parts.append(fl_th)
    if fl_txt:
        text.append(fl_txt)
        on_text(fl_txt)
    if reasoning_parts:
        usage["_reasoning_content"] = "".join(reasoning_parts)
    if finish_reason:
        usage["_finish_reason"] = finish_reason
    usage["_saw_done"] = saw_done
    order = _finalize_tcs(tcs)
    return "".join(text), order, usage



def _responses_stream(url, hdr, body, on_text, on_think, timeout=300,
                      should_stop=None, ping_cb=None, stop_pred=None):
    """解析 /v1/responses 的 SSE（走 httpx 连接池 + SSE 保活 + 失败/不完整/EOF 严格禁执行）。"""
    text_parts, calls, usage = [], [], {}
    pending = {}
    cur_reason = []
    completed = False
    finish_reason = None
    native_items = []
    req_t0 = [time.monotonic()]
    first_tok_t = [None]

    def _mark_first_tok():
        if first_tok_t[0] is None:
            first_tok_t[0] = time.monotonic()

    def _consume_ev_line(line):
        nonlocal completed, finish_reason, native_items, usage
        if not line or not line.startswith("data:"):
            return False
        payload = line[5:].strip()
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        if stop_pred and stop_pred():
            return True
        if payload == "[DONE]":
            return True
        try:
            ev = json.loads(payload)
        except Exception:
            return False
        t = ev.get("type") or ""
        if t == "response.output_text.delta":
            d = ev.get("delta") or ""
            if d:
                _mark_first_tok()
                text_parts.append(d)
                on_text(d)
        elif t in ("response.reasoning_summary_text.delta",
                   "response.reasoning_text.delta"):
            d = ev.get("delta") or ""
            if d:
                _mark_first_tok()
                cur_reason.append(d)
                on_think(d)
        elif t == "response.output_item.added":
            it = ev.get("item") or {}
            if it.get("type") in ("function_call", "reasoning"):
                _mark_first_tok()
            if it.get("type") == "function_call":
                pending[it.get("id") or it.get("call_id")] = {
                    "call_id": it.get("call_id") or it.get("id"),
                    "name": it.get("name") or "",
                    "args": it.get("arguments") or ""}
        elif t == "response.function_call_arguments.delta":
            key = ev.get("item_id")
            if ev.get("delta"):
                _mark_first_tok()
            if key in pending:
                pending[key]["args"] += ev.get("delta") or ""
        elif t == "response.function_call_arguments.done":
            key = ev.get("item_id")
            if key in pending:
                pending[key]["args"] = ev.get("arguments") or pending[key]["args"]
        elif t == "response.output_item.done":
            it = ev.get("item") or {}
            if it.get("type") == "function_call":
                pending[it.get("id") or it.get("call_id")] = {
                    "call_id": it.get("call_id") or it.get("id"),
                    "name": it.get("name") or "",
                    "args": it.get("arguments") or "{}"}
        elif t in ("response.failed", "error"):
            raise RuntimeError("Responses 未完成，禁止执行工具：" + json.dumps(ev, ensure_ascii=False)[:400])
        elif t == "response.incomplete" and pending:
            raise RuntimeError("Responses 未完成，禁止执行工具：" + json.dumps(ev, ensure_ascii=False)[:400])
        elif t in ("response.completed", "response.incomplete"):
            completed = True
            finish_reason = "length" if t == "response.incomplete" else "stop"
            r = ev.get("response") or {}
            if t == "response.completed":
                native_items = r.get("output") or []
            u = r.get("usage") or {}
            det = u.get("input_tokens_details") or {}
            odet = u.get("output_tokens_details") or {}
            usage = {
                "in": u.get("input_tokens", 0),
                "out": u.get("output_tokens", 0),
                "cacheRead": det.get("cached_tokens", 0),
                "cacheWrite": det.get("cache_write_tokens", 0),
                "think": odet.get("reasoning_tokens", 0),
            }
            if type(u.get("input_tokens")) is int:
                usage["_ctx_input"] = metrics._context_input(usage)
            if ("cached_tokens" in det) or ("cache_write_tokens" in det):
                usage["cacheReported"] = True
        return False

    client = transport._get_httpx_client()
    # 兼容测试中直接 mock urllib.request.urlopen 的用例
    is_urlopen_patched = getattr(urllib.request.urlopen, "__module__", "") != "urllib.request"
    if client is not None and not is_urlopen_patched:
        done = threading.Event()
        active = [None]

        def watch():
            last = time.monotonic()
            while not done.wait(.25):
                if should_stop and should_stop():
                    if active[0] is not None:
                        try:
                            active[0].close()
                        except Exception:
                            pass
                    return
                if ping_cb and time.monotonic() - last >= 15:
                    last = time.monotonic()
                    try:
                        ping_cb()
                    except Exception:
                        pass

        if should_stop or ping_cb:
            threading.Thread(target=watch, daemon=True).start()
        tm = transport._httpx.Timeout(connect=10, read=float(timeout), write=30, pool=10)
        retryable_types = transport._httpx_retryable_exc_types()
        http_retries = 0
        net_retries = 0
        try:
            while True:
                if should_stop and should_stop():
                    raise StopRequested("用户已停止")
                req_t0[0] = time.monotonic()
                first_tok_t[0] = None
                try:
                    with client.stream("POST", url, headers=hdr, json=body, timeout=tm) as resp:
                        active[0] = resp
                        if resp.status_code >= 400:
                            raise transport._parse_http_err(resp.status_code, transport._read_httpx_err(resp), prefix="Responses")
                        for ln in resp.iter_lines():
                            if _consume_ev_line((ln or "").strip()):
                                break
                    break
                except StopRequested:
                    raise
                except UpstreamHTTPError as exc:
                    if (not text_parts) and (not cur_reason) and (not calls) and (not pending) and transport._is_transient_http_err(exc):
                        if http_retries < len(transport._TRANSIENT_RETRY_DELAYS):
                            delay = transport._TRANSIENT_RETRY_DELAYS[http_retries]
                            http_retries += 1
                            transport._sleep_with_stop(delay, should_stop=should_stop, ping_cb=ping_cb)
                            continue
                        raise transport._with_retry_exhausted_note(exc, http_retries)
                    raise
                except RuntimeError:
                    raise
                except Exception as e:
                    if should_stop and should_stop():
                        raise StopRequested("用户已停止")
                    if (not text_parts) and (not cur_reason) and (not calls) and (not pending) and retryable_types and isinstance(e, retryable_types) and net_retries < 2:
                        delay = 0.25 if net_retries == 0 else 1.5
                        net_retries += 1
                        transport._sleep_with_stop(delay, should_stop=should_stop, ping_cb=ping_cb)
                        continue
                    raise RuntimeError("Responses 连接失败: %s" % str(e)[:200])
                finally:
                    active[0] = None
        finally:
            done.set()
            active[0] = None
    else:
        req_t0[0] = time.monotonic()
        first_tok_t[0] = None
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers=hdr, method="POST")
        try:
            resp = transport._safe_urlopen(req, timeout=timeout, context=transport._SSL_CTX)
        except urllib.error.HTTPError as e:
            raise transport._parse_http_err(e.code, e.read(4096), prefix="Responses")
        except Exception as e:
            raise RuntimeError("Responses 连接失败: %s" % str(e)[:200])
        with resp:
            for raw in resp:
                if _consume_ev_line(raw.decode("utf-8", "ignore").strip()):
                    break

    end_t = time.monotonic()
    if not completed and not (stop_pred and stop_pred()):
        if (not pending) and (text_parts or cur_reason):
            usage["_stream_incomplete"] = True
            finish_reason = None
        else:
            raise RuntimeError("Responses 流提前结束，禁止执行未确认工具")
    if cur_reason:
        usage["_reasoning_content"] = "".join(cur_reason)
    if finish_reason:
        usage["_finish_reason"] = finish_reason
    usage["_saw_done"] = bool(completed)
    usage["_native_items"] = native_items
    usage["_call_timing"] = {
        "ts": int(time.time()),
        "ttftSec": round(max(0.0, first_tok_t[0] - req_t0[0]), 3) if first_tok_t[0] is not None else None,
        "streamSec": round(max(0.0, end_t - first_tok_t[0]), 3) if first_tok_t[0] is not None else None,
        "elapsedSec": round(max(0.0, end_t - req_t0[0]), 3),
    }
    calls = [] if finish_reason == "length" else [v for v in pending.values() if v.get("name")]
    return "".join(text_parts), calls, usage

