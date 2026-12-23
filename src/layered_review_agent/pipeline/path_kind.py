"""Classify repo paths as test, doc, entry, or implementation.

Mechanical only. Used by the reading guide and inbound-handler search.
"""

from __future__ import annotations

import re
from pathlib import Path

_HTTP_DECO = re.compile(
    r"@(?:app|router|bp|api)\.(?:get|post|put|patch|delete|route|api_route)\b"
    r"|@(?:Get|Post|Put|Patch|Delete|RequestMapping|GetMapping|PostMapping|"
    r"PutMapping|DeleteMapping|PatchMapping|RestController|Controller)\b"
    r"|(?:app|router)\.(?:get|post|put|patch|delete)\s*\(",
    re.IGNORECASE,
)

_CLASS_ENTRY = re.compile(r"@(?:RestController|Controller)\b")
_RPC_HIT = re.compile(r"\brpc\s+\w+|@grpc\.|ImplBase\b", re.IGNORECASE)
_MSG_HIT = re.compile(
    r"@(?:KafkaListener|RabbitListener|RabbitHandler|JmsListener|"
    r"RocketMQMessageListener|EventListener|MessageMapping|SubscribeMapping)\b",
    re.IGNORECASE,
)
_CLI_HIT = re.compile(r"@click\.|typer\.Typer|app\.command\s*\(", re.IGNORECASE)
_JOB_HIT = re.compile(
    r"@(?:Scheduled|Schedules|Cron|XxlJob|JobHandler)\b"
    r"|@app\.task\b|@shared_task\b|crontab\s*\(",
    re.IGNORECASE,
)

_STEM_KIND = (
    (("controller", "resource", "endpoint", "servlet"), "http"),
    (("handler",), "http"),
    (("listener", "consumer", "subscriber"), "message"),
    (("scheduler", "job"), "job"),
)
ROLE_RANK = {"entry": 0, "impl": 1, "test": 2, "other": 3}
ROLE_ZH = {"entry": "入口", "impl": "实现", "test": "测试", "other": "其他"}
KIND_ZH = {
    "http": "HTTP",
    "rpc": "RPC",
    "message": "消息",
    "cli": "CLI",
    "job": "任务",
    "unknown": "入口",
}
_ENTRY_PARTS = {
    "route",
    "routes",
    "router",
    "routers",
    "handler",
    "handlers",
    "controller",
    "controllers",
    "endpoint",
    "endpoints",
    "servlet",
    "graphql",
    "grpc",
    "cli",
    "cmd",
    "listener",
    "listeners",
    "consumer",
    "consumers",
    "subscriber",
    "subscribers",
    "api",
    "apis",
}
_TEST_DIR = {"test", "tests", "__tests__", "spec", "specs"}
_OTHER_SUFFIX = {".md", ".lock", ".svg", ".png", ".jpg", ".gif", ".webp"}
_OTHER_NAMES = {
    "readme",
    "changelog",
    "license",
    "licence",
    "package-lock",
    "pnpm-lock",
    "yarn.lock",
    "cargo.lock",
    "poetry.lock",
    "uv.lock",
    "gemfile.lock",
}


def role(path: str, blob: str) -> str:
    """entry | impl | test | other."""
    n = path.replace("\\", "/").lower()
    stem = Path(n).stem
    raw_stem = Path(str(path).replace("\\", "/")).stem
    parts = {p.lower() for p in Path(n).parts}
    if stem.startswith("test_") or stem.endswith(("_test", ".test")):
        return "test"
    if stem.endswith(("_spec", ".spec")) or n.endswith(".test.js"):
        return "test"
    if raw_stem.endswith(("Test", "Tests", "IT", "Spec")):
        return "test"
    if parts & _TEST_DIR:
        return "test"
    if Path(n).suffix.lower() in _OTHER_SUFFIX or stem in _OTHER_NAMES:
        return "other"
    if _looks_entry_path(n, parts, stem) or _CLASS_ENTRY.search(blob or ""):
        return "entry"
    return "impl"


def is_test_path(path: str) -> bool:
    """True for tests/, test_*.py, *.test.js, *_spec, and similar."""
    return role(str(path or ""), "") == "test"


_DOC_SUFFIX = {".md", ".rst", ".txt", ".adoc", ".mdc"}


def is_doc_path(path: str) -> bool:
    """True for prose/docs (README, docs/*.md, CHANGELOG, etc.)."""
    n = str(path or "").replace("\\", "/")
    if not n:
        return False
    p = Path(n)
    if p.suffix.lower() in _DOC_SUFFIX:
        return True
    return p.stem.lower() in _OTHER_NAMES


def _looks_entry_path(n: str, parts: set[str], stem: str) -> bool:
    if parts & _ENTRY_PARTS:
        return True
    if _stem_kind(stem):
        return True
    if stem in {"main", "__main__", "views", "app", "server"}:
        return True
    return "/cmd/" in f"/{n}/" or n.endswith("/main.go")


def _stem_kind(stem: str) -> str:
    s = stem.lower().replace("-", "").replace("_", "")
    for suffixes, kind in _STEM_KIND:
        if any(s.endswith(x) for x in suffixes):
            return kind
    return ""


_HTTP_PARTS = {
    "api",
    "apis",
    "route",
    "routes",
    "router",
    "routers",
    "controller",
    "controllers",
    "endpoint",
    "endpoints",
    "servlet",
    "graphql",
    "handler",
    "handlers",
}
_RPC_PARTS = {"grpc", "rpc", "thrift", "dubbo"}
_MSG_PARTS = {
    "consumer",
    "consumers",
    "subscriber",
    "subscribers",
    "listener",
    "listeners",
    "kafka",
    "rabbit",
    "sqs",
}
_CLI_PARTS = {"cli", "cmd"}
_JOB_PARTS = {"jobs", "job", "worker", "workers", "celery", "cron"}


def _path_bits(path: str) -> tuple[set[str], str]:
    n = path.replace("\\", "/")
    return {p.lower() for p in Path(n).parts}, Path(n).stem.lower()


def kind(path: str, blob: str) -> str:
    """http | rpc | message | cli | job | unknown."""
    parts, stem = _path_bits(path)
    blob = blob or ""
    by_stem = _stem_kind(stem)
    if _HTTP_DECO.search(blob) or parts & _HTTP_PARTS or by_stem == "http":
        if parts & _RPC_PARTS or _RPC_HIT.search(blob):
            return "rpc"
        return "http"
    if _RPC_HIT.search(blob) or parts & _RPC_PARTS:
        return "rpc"
    if _MSG_HIT.search(blob) or parts & _MSG_PARTS or by_stem == "message":
        return "message"
    if _CLI_HIT.search(blob) or parts & _CLI_PARTS:
        return "cli"
    if _JOB_HIT.search(blob) or parts & _JOB_PARTS or by_stem == "job":
        return "job"
    return "unknown"


def has_entry_deco(blob: str) -> bool:
    text = blob or ""
    return bool(
        _HTTP_DECO.search(text)
        or _MSG_HIT.search(text)
        or _CLI_HIT.search(text)
        or _JOB_HIT.search(text)
        or _RPC_HIT.search(text)
    )



def in_diff_evidence(path: str, blob: str) -> str:
    if _HTTP_DECO.search(blob or ""):
        return "本次 diff 含 HTTP 路由注解"
    if _MSG_HIT.search(blob or ""):
        return "本次 diff 含消息监听注解"
    if _JOB_HIT.search(blob or ""):
        return "本次 diff 含定时任务注解"
    if _CLI_HIT.search(blob or ""):
        return "本次 diff 含 CLI 入口"
    return "路径像入口层"
