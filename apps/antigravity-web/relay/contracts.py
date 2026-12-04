"""Relay shared contracts, exceptions and immutable constants."""


class StopRequested(Exception):
    """用户中断。"""


class UpstreamHTTPError(RuntimeError):
    """结构化上游 HTTP 状态错误（严格保留 status 与 code 两个独立字段，绝不做双向别名）。"""

    def __init__(self, status, body="", code=None, param=None, prefix="上游"):
        self.status = int(status)
        self.body = body or ""
        self.code = code
        self.param = param
        super().__init__("%s %d: %s" % (prefix, self.status, self.body))


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_PROVIDERS = [
    {"id": "uuapi-claude", "name": "uuapi Claude", "kind": "openai",
     "base": "https://uuapi.io",
     "key": "",
     "models": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-4-5"]},
    {"id": "kuaiapi-gpt", "name": "快API GPT", "kind": "openai",
     "base": "https://kuaiapi.net",
     "key": "",
     "models": ["gpt-6.1-sol", "gpt-6-sol", "gpt-5.6-sol"]},
]

MAX_IMAGES_KEEP = 2   # 历史里最多保留几张图，其余变占位符

_PLAN_BLOCKED_TOOLS = {
    "write_file", "edit_file", "patch_file", "multi_edit",
    "delete_file", "bash", "job", "phone",
}

_ERR_HINTS = (
    "错误", "失败", "异常", "error", "traceback", "exit code",
    "未找到", "不存在", "permission denied", "[参数 json 解析失败",
)

_PRIVACY_SYSTEM_HINT = (
    "\n\n[隐私替身约定] 上下文中若出现 203.0.113.x / 198.51.100.x / *.example.invalid / "
    "sk-pv-* / inf_pv_* / pv_sec_* / PRIV_TERM_* 等占位标识符，均代表用户的脱敏替身；"
    "请在回答、代码与文件修改参数中原样保留，勿猜测或改写其拼写。"
)

_TRANSIENT_HTTP_STATUSES = frozenset((502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 529))
_STREAM_INCOMPLETE_CODES = frozenset((
    "stream_incomplete", "upstream_stream_incomplete", "incomplete_stream", "upstream_eof",
))
_TRANSIENT_STREAM_CODES = frozenset((
    "upstream_recovery_timeout", "upstream_timeout", "request_timeout",
    "server_error", "overloaded", "bad_gateway", "service_unavailable", "gateway_timeout",
))

_SENSITIVE_REDIRECT_HDRS = ("authorization", "x-api-key", "cookie", "proxy-authorization")
_BLOCKED_METADATA_HOSTS = frozenset((
    "169.254.169.254", "169.254.170.2", "metadata.google.internal",
    "metadata", "100.100.100.200", "fd00:ec2::254",
))
