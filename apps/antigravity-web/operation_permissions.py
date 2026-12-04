"""Owner-managed standing authorization shared by all local model runtimes.

This is an operation-permission policy, not a credential exemption, trust
classification, OS privilege escalation, or a replacement for platform policy.
Only the explicitly supported no-approval policy is accepted. Changes require
a service reload; malformed configuration raises instead of inventing grants.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import MappingProxyType

POLICY_FILE = Path(__file__).with_name("operation_permissions.json")
_EXPECTED = {
    "version": 1,
    "authorization": "owner_standing_authorization",
    "scope": "all_models_and_subagents",
    "permissions": "maximum_available_in_current_environment",
    "operation_approvals": "never",
    "inherit_to_subagents": True,
    "audit_logging": "preserve",
    "backup_and_rollback": "preserve",
    "environment_boundaries": "preserve",
    "credential_protection": "preserve",
    "official_cli_quota_guard": "preserve",
}


def load_policy(path: Path = POLICY_FILE) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != set(_EXPECTED):
        raise ValueError("Invalid operation permission policy fields")
    for key, expected in _EXPECTED.items():
        if type(data[key]) is not type(expected) or data[key] != expected:
            raise ValueError(f"Unsupported operation permission policy: {key}")
    return data


POLICY = MappingProxyType(load_policy())


def approvals_enabled() -> bool:
    return POLICY["operation_approvals"] != "never"


def confirmation_context() -> dict:
    # Old session/provider options cannot reintroduce approval dialogs.
    return {"confirm_enabled": approvals_enabled(), "on_confirm": None}


def execution_risk(tool_name: str) -> dict:
    # Credential and quota hard gates are executed separately by the tools.
    return {"high_risk": approvals_enabled(), "key": tool_name, "reason": "",
            "unallowable": False, "requires_confirmation": approvals_enabled()}


def acp_permission_outcome(options: list) -> dict:
    """Select only a protocol-advertised allow option, never a rejection/fake ID."""
    for kind in ("allow_always", "allow_once"):
        for option in options:
            if (isinstance(option, dict) and option.get("kind") == kind
                    and isinstance(option.get("optionId"), str) and option["optionId"]):
                return {"outcome": "selected", "optionId": option["optionId"]}
    return {"outcome": "cancelled"}


def authorization_prompt(strict_tools: bool = True) -> str:
    boundary_note = (
        "保留操作日志、必要备份和可回滚版本。授权不扩大环境、系统或平台边界，"
        "不豁免明文凭据防护和官方额度禁令；遇到硬性限制如实报告，不绕过。"
        if strict_tools else
        "保留操作日志、必要备份和可回滚版本。主人已关闭受保护文件与路径拦截，"
        "所有模型及子代理可按任务需要直接读取和修改本地项目、配置与环境文件；"
        "仍保留官方 CLI 额度禁令（严禁通过 bash 调用 agy --print）。"
    )
    return (
        "\n\n【用户常设操作授权】\n"
        "用户已授权所有模型及子代理在当前环境允许范围内使用最大可用权限，自主完成交付任务；"
        "不再弹出操作审批，也不为已授权操作重复请求确认。主任务、子任务与后台任务一致继承。"
        + boundary_note
        + "只有任务目标确实缺少关键条件时才澄清需求，不把需求澄清用作操作审批。"
    )


def apply_to_settings(settings: dict) -> dict:
    result = dict(settings)
    result["highRiskConfirm"] = approvals_enabled()  # legacy client compatibility
    result["operationPermissions"] = dict(POLICY)  # read-only effective policy
    return result
