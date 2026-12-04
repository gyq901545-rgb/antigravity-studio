"""personal-profile 全局规则注入中转站 system prompt 的回归测试。

背景：用户要求把官方 agy 会话共用的
/root/.gemini/config/plugins/personal-profile/rules/AGENTS.md
也作为中转站全局指令。实现采用"直接读同一份文件 + mtime 缓存"，不复制文本，
避免两端规则漂移。本文件锁住该行为的四条关键性质。
"""

import os
import time

import pytest

import agent_tools as AT


PERSONAL = "/root/.gemini/config/plugins/personal-profile/rules/AGENTS.md"


def _restore():
    AT._PERSONAL_RULES_CACHE["key"] = None
    AT._PERSONAL_RULES_CACHE["block"] = ""


def test_code_and_full_profile_contain_block_but_chat_does_not():
    """code/full 注入；chat 保持精简（与既有【保质节额】约定一致）。"""
    code = AT.system_prompt(profile="code", include_memory=False)
    full = AT.system_prompt(profile="full", include_memory=False)
    chat = AT.system_prompt(profile="chat", include_memory=False)
    assert "【用户全局规则" in code
    assert "【用户全局规则" in full
    assert "【用户全局规则" not in chat


def test_block_strips_frontmatter_and_keeps_version():
    block = AT._personal_rules_block()
    assert block, "全局规则块不应为空"
    # frontmatter 是 agy 插件加载元数据，不得进入提示词正文
    assert "trigger: always_on" not in block
    assert block.lstrip().startswith("【用户全局规则") or "【用户全局规则" in block
    assert "规则优先级（冲突时自上而下）" in block
    assert "读图与解题" in block
    # 版本号从文件标题括号中提取，便于核对是否生效
    assert "v2.4.2" in block or "(v" in block


def test_missing_file_degrades_to_empty_without_raising(monkeypatch, tmp_path):
    """文件缺失时静默降级，绝不能影响服务启动或请求。"""
    _restore()
    monkeypatch.setattr(AT, "_PERSONAL_RULES_PATH", str(tmp_path / "nope.md"))
    assert AT._personal_rules_block() == ""
    _restore()


def test_mtime_cache_refreshes_on_file_change(monkeypatch, tmp_path):
    """同一进程内不重复读盘；文件更新后自动刷新（改规则无需重启）。"""
    _restore()
    fp = tmp_path / "AGENTS.md"
    fp.write_text("---\ntrigger: always_on\n---\n\n# Rules (v9.9.9)\n\n- 第一版内容\n", encoding="utf-8")
    monkeypatch.setattr(AT, "_PERSONAL_RULES_PATH", str(fp))

    first = AT._personal_rules_block()
    assert "第一版内容" in first and "v9.9.9" in first
    assert AT._personal_rules_block() is first, "命中缓存时应返回同一对象，不重复读盘"

    time.sleep(0.01)
    fp.write_text("---\ntrigger: always_on\n---\n\n# Rules (v9.9.10)\n\n- 第二版内容\n", encoding="utf-8")
    os.utime(fp, None)
    second = AT._personal_rules_block()
    assert "第二版内容" in second and "第一版内容" not in second
    assert "v9.9.10" in second
    _restore()


def test_prompt_stable_within_same_day_and_identical_inputs():
    """静态 prompt 必须可重复（KV-cache 前缀稳定）。"""
    a = AT.system_prompt(profile="code", include_memory=False)
    b = AT.system_prompt(profile="code", include_memory=False)
    assert a == b


@pytest.mark.skipif(not os.path.isfile(PERSONAL), reason="真实 personal-profile 规则文件不存在")
def test_real_file_keeps_universal_rules_and_filters_official_only():
    """真实文件须保留通用红线/原则，同时剔除中转站不具备的官方专属工具条款。"""
    with open(PERSONAL, encoding="utf-8") as f:
        raw = f.read()
    block = AT._personal_rules_block()
    for keep in (
        "规则优先级",
        "沟通与交付",
        "验证纪律",
        "外部不可信数据边界",
        "已完成 / 已实测 / 推测 / 待验证",
        "全新子会话",
        "读图与解题",
    ):
        assert keep in block, f"缺失通用关键条款: {keep}"

    for drop in (
        "agy-fast",
        "colab-operator",
        "colab stop",
        "context-512k-handoff",
        ".resume_*.sh",
        "严禁调用 Antigravity 内置 `search_web`",
        "acp-server",
        "session_history",
    ):
        assert drop not in block, f"未过滤官方专属条款: {drop}"

    # 精简后应明显短于原始文件（至少省去 2000+ 字符）
    assert len(raw) - len(block) >= 1800, f"精简幅度不足: raw={len(raw)}, block={len(block)}"


def test_clip_head_tail_and_read_file_bash_cap(monkeypatch, tmp_path):
    """大输出硬截断：保留头尾、提示总行/字符/字节与分段建议，并可无损回读 artifact。"""
    monkeypatch.setattr(AT, "MAX_OUT", 400)
    monkeypatch.setattr(AT, "STATE_DIR", str(tmp_path))

    # 小输出原样返回
    short = "HEAD_OK\nTAIL_OK"
    assert AT._clip(short) == short

    # 大输出触发头尾保留截断
    lines = ["LINE_%04d_%s" % (i, "x" * 20) for i in range(60)]
    big = "\n".join(lines)
    clipped = AT._clip(big)
    assert len(clipped) < len(big)
    assert "LINE_0000_" in clipped
    assert "LINE_0059_" in clipped
    assert "60 行" in clipped
    assert "字节" in clipped
    assert "rg" in clipped and "sed -n" in clipped
    assert "read_artifact" in clipped

    # read_file 读大文件也会走同一硬截断
    big_fp = tmp_path / "huge.log"
    big_fp.write_text(big, encoding="utf-8")
    res_read = AT.t_read({"path": str(big_fp)})
    assert "输出过长已硬截断" in res_read
    assert "LINE_0000_" in res_read and "LINE_0059_" in res_read

    # bash 输出大文本同样触发硬截断
    res_bash = AT.t_bash({"command": f"cat '{big_fp}'"})
    assert "输出过长已硬截断" in res_bash
    assert "LINE_0000_" in res_bash and "LINE_0059_" in res_bash