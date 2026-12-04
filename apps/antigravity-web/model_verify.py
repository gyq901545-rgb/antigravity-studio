#!/usr/bin/env python3
"""
model_verify.py — antigravity-web 自动化模型路由 / 指纹验真后端模块。
基于开源 Ikaleio/lm-detector (lmfpd) 指纹库，支持：
  - 官方 Antigravity (agy -p，严守槽位国家硬锁代理，不加 --agent 保持 1x 原价，空目录纯文本不触发工具风控)
  - 已配置的中转站上游（直接从 providers.py 读取，密钥永不出后端）
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

try:
    import lmfpd as _lmfpd
except Exception:
    _lmfpd = None

CACHE_FILE = Path("/root/.cache/lmfpd/data.bin")
_DET_LOCK = threading.Lock()
_DETECTOR = None

_RUNS_LOCK = threading.Lock()
_RUNS: dict[str, dict[str, Any]] = {}
_HISTORY: list[str] = []
_MAX_HISTORY = 15


def _ensure_detector():
    global _DETECTOR
    if _lmfpd is None:
        raise RuntimeError("当前 Python 环境未安装 lmfpd，请执行 uv pip install lmfpd")
    with _DET_LOCK:
        if _DETECTOR is None:
            if CACHE_FILE.parent.is_file():
                CACHE_FILE.parent.unlink()
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            _DETECTOR = _lmfpd.load(cache=CACHE_FILE)
        return _DETECTOR


def _extract_agy_json(raw: str) -> tuple[str, dict[str, Any]]:
    text = (raw or "").strip()
    meta: dict[str, Any] = {}
    if not text:
        return "", meta
    obj = None
    try:
        obj = json.loads(text)
    except Exception:
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    obj = json.loads(line)
                    break
                except Exception:
                    continue
    if isinstance(obj, dict):
        for k in ("model", "modelVersion", "model_version", "modelId", "model_id", "conversationId", "sessionId"):
            if obj.get(k) is not None:
                meta[k] = obj[k]
        for k in ("response", "result", "text", "output", "content", "message"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip(), meta
            if isinstance(v, dict) and isinstance(v.get("text"), str):
                return v["text"].strip(), meta
    return text, meta


def _normalize_model_key(s: str) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"\s*\([^)]*\)\s*", " ", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def _assess_match(requested_label: str, requested_id: str, analysis: dict[str, Any] | None) -> dict[str, Any]:
    if not analysis or analysis.get("decision") not in ("scored", "partial"):
        return {"status": "unknown", "label": "无法判定", "detail": "有效样本不足，无法给出可信排名"}
    pred = str(analysis.get("prediction") or "")
    prob = analysis.get("probability")
    req_norm = _normalize_model_key(requested_label or requested_id)
    req_id_norm = _normalize_model_key(requested_id)
    pred_norm = _normalize_model_key(pred)

    if not req_norm and not req_id_norm:
        return {"status": "info", "label": "检测完成", "detail": f"最接近 {pred}"}

    # 宽松比对核心型号关键词（如 4-neon / 4-hydrogen / 6-2-sol / opus-4-7）
    matched = bool(
        pred_norm
        and (
            pred_norm in req_norm
            or req_norm in pred_norm
            or (req_id_norm and (pred_norm in req_id_norm or req_id_norm in pred_norm))
        )
    )
    if not matched and pred_norm:
        # 尝试去掉厂商前缀比对核心代号
        short_pred = re.sub(r"^(gemini|claude|gpt|deepseek|grok|qwen)-", "", pred_norm)
        if len(short_pred) >= 4 and (short_pred in req_norm or short_pred in req_id_norm):
            matched = True

    if matched:
        if isinstance(prob, (int, float)) and prob >= 0.55:
            return {"status": "match", "label": "✓ 路由一致", "detail": f"指纹与声明模型高度吻合 ({prob * 100:.1f}%)"}
        return {"status": "likely_match", "label": "≈ 偏向一致", "detail": f"首候选吻合，但置信度一般 ({(prob or 0) * 100:.1f}%)，可跑 2 轮交叉确认"}

    if isinstance(prob, (int, float)) and prob >= 0.65:
        return {"status": "mismatch", "label": "⚠ 疑似路由偏移", "detail": f"指纹强烈指向 {pred} ({prob * 100:.1f}%)，与声明模型不一致"}
    return {"status": "uncertain", "label": "ℹ 概率接近", "detail": f"首候选为 {pred} ({(prob or 0) * 100:.1f}%)，同家族相邻版本置信度接近，建议跑 2 轮交叉确认"}


def _trim_analysis(analysis: dict[str, Any] | None, top_k: int = 8) -> dict[str, Any] | None:
    if not analysis:
        return None
    results = []
    for r in (analysis.get("results") or [])[:top_k]:
        results.append({
            "model": r.get("model"),
            "displayName": r.get("display_name") or r.get("model"),
            "family": r.get("family_name") or r.get("family") or "",
            "probability": r.get("probability"),
            "score": round(float(r.get("score") or 0.0), 4),
        })
    return {
        "decision": analysis.get("decision"),
        "prediction": analysis.get("prediction"),
        "predictionName": analysis.get("prediction_name") or analysis.get("prediction"),
        "family": analysis.get("family_prediction_name") or analysis.get("family_prediction") or "",
        "probability": analysis.get("probability"),
        "usedOutputs": analysis.get("used_outputs", 0),
        "results": results,
        "evidence": analysis.get("evidence") or {},
    }


def _run_agy_probe(
    agy_bin: str,
    env: dict[str, str],
    challenge: dict[str, Any],
    model_arg: str,
    effort: str,
    timeout: int,
) -> dict[str, Any]:
    t0 = time.monotonic()
    tmpdir = tempfile.mkdtemp(prefix="ag-verify-")
    try:
        cmd = [
            agy_bin,
            "-p", challenge["prompt"],
            "--disable-slash-commands",
            "--output-format", "json",
            "--print-timeout", f"{timeout}s",
        ]
        if model_arg:
            cmd += ["--model", model_arg]
        if effort and effort != "standard" and not re.search(r"-(low|medium|high|xhigh|max)$", model_arg or "", re.I):
            cmd += ["--effort", effort]

        proc = subprocess.run(
            cmd,
            cwd=tmpdir,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout + 25,
        )
        elapsed = round(time.monotonic() - t0, 1)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()[:280]
            return {
                "state": "failed",
                "count": 0,
                "expectedCount": challenge["expected_count"],
                "elapsedSec": elapsed,
                "responseModel": None,
                "error": err,
                "text": "",
            }
        reply, meta = _extract_agy_json(proc.stdout)
        nums = _lmfpd.parse_numbers(reply) if _lmfpd else []
        rm = meta.get("modelVersion") or meta.get("model") or meta.get("modelId")
        return {
            "state": "complete" if len(nums) >= max(80, int(challenge["expected_count"] * 0.55)) else "failed",
            "count": len(nums),
            "expectedCount": challenge["expected_count"],
            "elapsedSec": elapsed,
            "responseModel": rm,
            "error": None if len(nums) >= 80 else f"仅解析到 {len(nums)} 个数字",
            "text": reply,
        }
    except subprocess.TimeoutExpired:
        return {
            "state": "failed",
            "count": 0,
            "expectedCount": challenge["expected_count"],
            "elapsedSec": round(time.monotonic() - t0, 1),
            "responseModel": None,
            "error": f"请求超时 (>{timeout}s)",
            "text": "",
        }
    except Exception as e:
        return {
            "state": "failed",
            "count": 0,
            "expectedCount": challenge["expected_count"],
            "elapsedSec": round(time.monotonic() - t0, 1),
            "responseModel": None,
            "error": str(e)[:240],
            "text": "",
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _snapshot_run(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": run["id"],
        "status": run["status"],
        "mode": run["mode"],
        "targetLabel": run["targetLabel"],
        "requestedModel": run["requestedModel"],
        "slotId": run.get("slotId") or "",
        "slotLabel": run.get("slotLabel") or "",
        "effort": run.get("effort") or "",
        "rounds": run["rounds"],
        "currentRound": run["currentRound"],
        "builtAt": run.get("builtAt") or "",
        "startedAt": run["startedAt"],
        "finishedAt": run.get("finishedAt"),
        "samples": [
            {k: v for k, v in s.items() if k != "text"}
            for s in run.get("samples", [])
        ],
        "roundResults": run.get("roundResults", []),
        "analysis": run.get("analysis"),
        "verdict": run.get("verdict"),
        "error": run.get("error"),
    }


def get_meta(slots_public: dict[str, Any] | None = None) -> dict[str, Any]:
    built_at = ""
    ready = _lmfpd is not None
    if ready and _DETECTOR is not None:
        built_at = _DETECTOR.built_at
    with _RUNS_LOCK:
        hist = [_snapshot_run(_RUNS[rid]) for rid in _HISTORY if rid in _RUNS]
    return {
        "ready": ready,
        "builtAt": built_at,
        "slots": slots_public or {},
        "history": hist,
    }


def get_status(run_id: str) -> dict[str, Any] | None:
    with _RUNS_LOCK:
        run = _RUNS.get(run_id)
        return _snapshot_run(run) if run else None


def start_verify(
    *,
    model_value: str,
    model_label: str,
    slot_id: str,
    effort: str,
    rounds: int,
    agy_bin: str,
    resolve_agy_env_fn: Callable[[str], tuple[dict[str, str], dict[str, Any], str]],
    get_provider_fn: Callable[[str], dict[str, Any] | None],
) -> dict[str, Any]:
    if _lmfpd is None:
        raise RuntimeError("当前服务环境未安装 lmfpd，无法执行模型验真")

    rounds = max(1, min(int(rounds or 1), 3))
    model_value = (model_value or "").strip()
    model_label = (model_label or "").strip()
    effort = (effort or "").strip().lower()
    if effort not in ("", "low", "medium", "high", "xhigh", "max"):
        effort = ""

    is_relay = model_value.startswith("relay:")
    provider = None
    relay_model = ""
    slot_meta: dict[str, Any] = {}
    slot_desc = ""
    agy_env: dict[str, str] = {}

    if is_relay:
        parts = model_value.split(":", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            raise ValueError("中转站模型标识格式非法")
        pid, relay_model = parts[1], parts[2]
        provider = get_provider_fn(pid)
        if not provider:
            raise ValueError(f"未找到中转站配置: {pid}")
        if not (provider.get("base") and provider.get("key")):
            raise ValueError(f"中转站 {provider.get('name') or pid} 缺少 Base URL 或 API Key")
        target_label = f"{provider.get('name') or pid} · {relay_model}"
        req_model = relay_model
    else:
        agy_env, slot_meta, slot_desc = resolve_agy_env_fn(slot_id)
        target_label = model_label or model_value or "官方槽位默认模型"
        req_model = model_value

    run_id = "vf_" + uuid.uuid4().hex[:10]
    run: dict[str, Any] = {
        "id": run_id,
        "status": "running",
        "mode": "relay" if is_relay else "agy",
        "targetLabel": target_label,
        "requestedModel": req_model,
        "slotId": slot_meta.get("id") or "",
        "slotLabel": slot_desc,
        "effort": effort,
        "rounds": rounds,
        "currentRound": 1,
        "builtAt": "",
        "startedAt": int(time.time()),
        "finishedAt": None,
        "samples": [],
        "roundResults": [],
        "analysis": None,
        "verdict": None,
        "error": None,
    }
    with _RUNS_LOCK:
        _RUNS[run_id] = run
        _HISTORY.insert(0, run_id)
        while len(_HISTORY) > _MAX_HISTORY:
            old = _HISTORY.pop()
            _RUNS.pop(old, None)

    def _worker():
        try:
            det = _ensure_detector()
            with _RUNS_LOCK:
                run["builtAt"] = det.built_at

            round_analyses: list[dict[str, Any]] = []

            for rd in range(1, rounds + 1):
                with _RUNS_LOCK:
                    run["currentRound"] = rd

                if is_relay and provider is not None:
                    kind = (provider.get("kind") or "openai").lower()
                    api_proto = (provider.get("api") or "").lower()
                    if kind == "anthropic" or api_proto == "anthropic":
                        lm_api = "messages"
                    elif api_proto == "responses":
                        lm_api = "responses"
                    else:
                        lm_api = "chat_completions"

                    base_url = str(provider.get("base") or "").rstrip("/")
                    api_key = str(provider.get("key") or "")

                    init_samples = [
                        {"round": rd, "index": i + 1, "state": "queued", "count": 0, "expectedCount": 300, "elapsedSec": 0.0, "responseModel": None, "error": None}
                        for i in range(3)
                    ]
                    with _RUNS_LOCK:
                        run["samples"] = init_samples

                    t_start = time.monotonic()

                    def _on_sample(idx: int, s: dict[str, Any], _rd=rd):
                        with _RUNS_LOCK:
                            if 0 <= idx < len(run["samples"]):
                                run["samples"][idx] = {
                                    "round": _rd,
                                    "index": idx + 1,
                                    "state": s.get("state") or "waiting",
                                    "count": int(s.get("count") or 0),
                                    "expectedCount": int(s.get("expected_count") or 300),
                                    "elapsedSec": round(time.monotonic() - t_start, 1),
                                    "responseModel": s.get("response_model"),
                                    "error": s.get("error"),
                                }

                    res = det.detect(
                        base_url=base_url,
                        api_key=api_key,
                        model=relay_model,
                        api=lm_api,
                        effort=effort,
                        stream=True,
                        strict=False,
                        count=3,
                        parallel=3,
                        timeout=110.0,
                        on_sample=_on_sample,
                    )
                    an = _trim_analysis(res.get("analysis"))
                    if res.get("error") and not an:
                        raise RuntimeError(res["error"])
                    if an:
                        round_analyses.append(an)
                else:
                    challenges = _lmfpd.generate_challenges(3)
                    init_samples = [
                        {"round": rd, "index": i + 1, "state": "running", "count": 0, "expectedCount": ch["expected_count"], "elapsedSec": 0.0, "responseModel": None, "error": None, "text": ""}
                        for i, ch in enumerate(challenges)
                    ]
                    with _RUNS_LOCK:
                        run["samples"] = init_samples

                    outputs_map: dict[int, dict[str, Any]] = {}
                    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                        futs = {
                            pool.submit(_run_agy_probe, agy_bin, agy_env, ch, req_model, effort, 110): i
                            for i, ch in enumerate(challenges)
                        }
                        for fut in concurrent.futures.as_completed(futs):
                            i = futs[fut]
                            sres = fut.result()
                            sres["round"] = rd
                            sres["index"] = i + 1
                            outputs_map[i] = sres
                            with _RUNS_LOCK:
                                run["samples"][i] = sres

                    outputs = [
                        {
                            "text": outputs_map[i]["text"] if outputs_map[i]["state"] == "complete" else "",
                            "expected_count": challenges[i]["expected_count"],
                        }
                        for i in range(3)
                    ]
                    raw_an = det.analyze(outputs, strict=False)
                    an = _trim_analysis(raw_an)
                    if an:
                        round_analyses.append(an)

                with _RUNS_LOCK:
                    run["roundResults"] = list(round_analyses)
                    if round_analyses:
                        # 多轮时按概率平均聚合排序，单轮直接取当轮结果
                        if len(round_analyses) == 1:
                            agg = round_analyses[0]
                        else:
                            agg = _merge_round_analyses(round_analyses)
                        run["analysis"] = agg
                        run["verdict"] = _assess_match(target_label, req_model, {
                            "decision": agg.get("decision"),
                            "prediction": agg.get("prediction"),
                            "probability": agg.get("probability"),
                        })

            with _RUNS_LOCK:
                run["status"] = "done" if run.get("analysis") else "error"
                if run["status"] == "error" and not run.get("error"):
                    run["error"] = "未能获得足够有效数字样本，请重试或换个思考档位"
                run["finishedAt"] = int(time.time())
        except Exception as e:
            with _RUNS_LOCK:
                run["status"] = "error"
                run["error"] = str(e)[:300]
                run["finishedAt"] = int(time.time())

    threading.Thread(target=_worker, daemon=True, name=f"verify-{run_id}").start()
    return _snapshot_run(run)


def _merge_round_analyses(rounds_list: list[dict[str, Any]]) -> dict[str, Any]:
    """将多轮检测的候选概率做算术平均，提升稳定性。"""
    valid = [r for r in rounds_list if r.get("results")]
    if not valid:
        return rounds_list[-1]
    acc: dict[str, dict[str, Any]] = {}
    n = len(valid)
    for r in valid:
        for item in r.get("results", []):
            mid = item["model"]
            prob = float(item["probability"] or 0.0)
            if mid not in acc:
                acc[mid] = {
                    "model": mid,
                    "displayName": item.get("displayName") or mid,
                    "family": item.get("family") or "",
                    "probSum": 0.0,
                    "scoreSum": 0.0,
                }
            acc[mid]["probSum"] += prob
            acc[mid]["scoreSum"] += float(item.get("score") or 0.0)
    merged = []
    for v in acc.values():
        merged.append({
            "model": v["model"],
            "displayName": v["displayName"],
            "family": v["family"],
            "probability": round(v["probSum"] / n, 4),
            "score": round(v["scoreSum"] / n, 4),
        })
    merged.sort(key=lambda x: (x["probability"], x["score"]), reverse=True)
    top = merged[0]
    return {
        "decision": "scored",
        "prediction": top["model"],
        "predictionName": top["displayName"],
        "family": top["family"],
        "probability": top["probability"],
        "usedOutputs": sum(int(r.get("usedOutputs") or 0) for r in valid),
        "results": merged[:8],
        "evidence": {"mergedRounds": n},
    }
