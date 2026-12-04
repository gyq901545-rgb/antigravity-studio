"""Explicit work permissions; never a credential exemption or an OS sandbox."""
import ast
import os
import re

WORK_ROOTS = (
    "/srv/antigravity-workspace", "/srv/antigravity-web",
    "/root/.gemini/config/skills", "/root/.gemini/config/rules",
    "/root/.gemini/config/plugins",
)
GEMINI_RULE_FILES = (
    "/root/.gemini/GEMINI.md", "/root/.gemini/AGENTS.md",
    "/root/.gemini/config/GEMINI.md", "/root/.gemini/config/AGENTS.md",
)


def within(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def allowed_gemini_work_path(path):
    """Both lexical and resolved paths must stay in an explicit non-secret tree."""
    path = os.path.abspath(os.path.expanduser(path))
    real = os.path.realpath(path)
    roots = WORK_ROOTS[2:]
    return (any(within(path, r) for r in roots) and any(within(real, r) for r in roots)
            or path in GEMINI_RULE_FILES and real in GEMINI_RULE_FILES)


def allowed_work_path(path, workdir):
    if not path or any(c in path for c in ("$", "`", "\x00")):
        return False
    path = os.path.expanduser(path)
    path = os.path.abspath(path if os.path.isabs(path) else os.path.join(workdir, path))
    real = os.path.realpath(path)
    # Credential rejection must be performed BEFORE this helper by the caller.
    roots = WORK_ROOTS + ((os.path.realpath(workdir),) if workdir not in ("/", "/root") else ())
    if allowed_gemini_work_path(path):
        return True
    return any(within(path, r) for r in roots) and any(within(real, r) for r in roots)


def approved_service_command(head, rest):
    """Only this application's maintenance, never other services or shutdown."""
    if head == "systemctl":
        args = [x for x in rest if x in ("--no-block", "--no-ask-password") or not x.startswith("-")]
        if any(x.startswith("-") and x not in ("--no-block", "--no-ask-password") for x in rest):
            return False
        args = [x for x in args if not x.startswith("-")]
        return (len(args) == 2 and args[0] in ("restart", "reload", "try-restart", "reload-or-restart")
                and args[1] in ("antigravity-web", "antigravity-web.service"))
    return head == "service" and rest in (["antigravity-web", "restart"], ["antigravity-web", "reload"])


def shell_command_index(tokens):
    """Recognize only known wrapper arities; unknown wrappers require approval."""
    i = 0
    while i < len(tokens):
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[i], re.S):
            i += 1
            continue
        name = os.path.basename(tokens[i])
        if name in ("busybox", "toybox"):
            i += 1
            if i == len(tokens) or tokens[i].startswith("-"):
                return None
            continue
        if name in ("env", "command", "timeout", "nice"):
            i += 1
            if name == "env":
                while i < len(tokens) and tokens[i] in ("-i", "--ignore-environment"):
                    i += 1
            elif name == "command":
                if i < len(tokens) and tokens[i] in ("-v", "-V"):
                    return i - 1  # Information only, not execution.
            elif name == "nice" and i < len(tokens) and tokens[i] == "-n":
                i += 2
            if i < len(tokens) and tokens[i] == "--":
                i += 1
            if name == "timeout":
                if i == len(tokens) or not re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)[smhd]?", tokens[i]):
                    return None
                i += 1
            if i < len(tokens) and tokens[i].startswith("-"):
                return None
            continue
        return i
    return i


def python_script_risk(rest, workdir):
    """Allow ordinary Python/pytest, require approval for destructive/dynamic APIs.

    Static inspection is intentionally conservative, NOT a proof about arbitrary
    Python. Unknown inline syntax and unreadable scripts require confirmation.
    """
    if not rest or rest[0] in ("--version", "-V", "--help", "-h"):
        return ""
    args = list(rest)
    while args and args[0] in ("-u", "-B", "-I", "-E", "-s", "-S"):
        args.pop(0)
    if not args:
        return ""
    if args[:2] in (["-m", "pytest"], ["-m", "compileall"], ["-m", "py_compile"]):
        return ""
    if args[0] == "-c":
        if len(args) < 2:
            return "Python 内联脚本不完整"
        source = args[1]
    elif args[0] == "-" or args[0].startswith("-"):
        return "Python 标准输入或动态模块执行需要确认"
    else:
        path = args[0] if os.path.isabs(args[0]) else os.path.join(workdir, args[0])
        if not allowed_work_path(path, workdir):
            return "工作白名单以外的 Python 脚本需要确认"
        try:
            with open(path, encoding="utf-8") as f:
                source = f.read(2 * 1024 * 1024 + 1)
            if len(source) > 2 * 1024 * 1024:
                return "超大 Python 脚本需要确认"
        except (OSError, UnicodeError):
            return "无法检查 Python 脚本，需确认"
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return "无法静态解析 Python 脚本，需确认"
    destructive = {"rmtree", "remove", "unlink", "rmdir", "removedirs", "truncate",
                   "system", "popen", "Popen", "run", "call", "check_call", "check_output",
                   "exec", "eval", "execv", "execve", "execl", "spawnv", "spawnve"}
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            aliases.update({n.asname or n.name: n.name for n in node.names})
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            value = node.value
            origin = value.attr if isinstance(value, ast.Attribute) else value.id if isinstance(value, ast.Name) else ""
            if origin:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        aliases[target.id] = aliases.get(origin, origin)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
        if aliases.get(name, name) in destructive or not name:
            return "Python 删除/进程派生/动态调用需要逐次确认"
        if name in ("execute", "executescript", "executemany"):
            if not node.args or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str):
                return "动态 SQL 需要逐次确认"
            if re.search(r"\b(?:drop|truncate|delete|replace)\b", node.args[0].value, re.I):
                return "破坏性 SQL 需要逐次确认"
    return ""
