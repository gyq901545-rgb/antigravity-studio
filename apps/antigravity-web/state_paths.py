#!/usr/bin/env python3
"""统一状态目录解析：支持 systemd STATE_DIRECTORY 与 AGY_STATE_DIR，未设置时保持本机默认 /root/.antigravity-web。"""
import os


def resolve_state_dir() -> str:
    for key in ("AGY_STATE_DIR", "STATE_DIRECTORY"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            first = raw.split(":")[0].strip()
            if first:
                return first
    return os.path.expanduser("~/.antigravity-web")
