"""LLM client: OpenAI-compatible + FakeLLM for tests/offline."""

from __future__ import annotations

import json
import re
from typing import Any, Protocol

import httpx

from layered_review_agent.config import LlmConfig


class LlmClient(Protocol):
    def complete_json(self, system: str, user: str) -> dict[str, Any]: ...


class FakeLlm:
    """Deterministic offline stand-in used when LLM is disabled."""

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        criteria_block = ""
        for marker in (
            "验收标准 / Agent prompt / 规格：\n",
            "验收标准：\n",
            "Acceptance criteria:\n",
        ):
            if marker in user:
                criteria_block = user.split(marker, 1)[1].split("\n\n", 1)[0].strip()
                break
        needs_spec = criteria_block in ("", "(none)", "（无）")
        if "author recitation transcript" in system:
            qs = _numbered_questions(user)
            transcript = ""
            if "TRANSCRIPT:" in user:
                transcript = user.split("TRANSCRIPT:", 1)[1].strip()
            answers = []
            for q in qs:
                if transcript:
                    answers.append(
                        {
                            "question": q,
                            "status": "partial",
                            "points": ["口述原文已记录（离线未做语义判断）"],
                            "gap": "FakeLLM 离线：请人工确认是否讲清",
                        }
                    )
                else:
                    answers.append(
                        {
                            "question": q,
                            "status": "unanswered",
                            "points": [],
                            "gap": "口述为空",
                        }
                    )
            return {
                "summary": "离线整理：已保存口述，请对照复述题人工确认。",
                "answers": answers,
            }
        if "diff-scoped code sequence" in system or "code sequence" in system.lower():
            names = _evidence_names(user)
            if len(names) >= 2:
                a, b = names[0], names[1]
            elif names:
                a, b = "Caller", names[0]
            else:
                a, b = "Caller", "Change"
            msg: dict[str, Any] = {
                "from": a,
                "to": b,
                "label": "沿 diff 调用",
                "async": False,
            }
            hunk_ids = _hunk_ids_from_user(user)
            if hunk_ids:
                msg["hunk_id"] = hunk_ids[0]
            return {
                "title": "关键路径（离线模板）",
                "participants": [
                    {"name": a, "kind": "module"},
                    {"name": b, "kind": "module"},
                ],
                "messages": [msg],
                "collab_edges": [],
                "notes": "FakeLLM 离线时序：仅使用证据名单中的符号。",
            }
        if "意图" in system or "intent" in system.lower() or "验收" in system:
            return {
                "aligned": True,
                "needs_spec": needs_spec,
                "summary": "未提供正式验收标准，仅依据提交说明做了弱核对，请作者确认意图。"
                if needs_spec
                else "已提供验收标准，FakeLLM 判定为对齐（离线模板）。",
                "gaps": [],
                "alignment_table": [
                    {
                        "criterion": criteria_block or "所述变更",
                        "status": "unknown" if needs_spec else "met",
                        "note": "FakeLLM 离线判断"
                        if needs_spec
                        else "按验收标准视为已覆盖",
                    }
                ],
            }
        path = [
            "确认主输入入口",
            "沿 diff 追踪变换步骤",
            "检查零值 / 空值 / 最大值边界",
            "核对各分支的权限判断",
        ]
        hunk_ids = _hunk_ids_from_user(user)
        first = hunk_ids[0] if hunk_ids else None
        anchors = []
        for step in path:
            item: dict[str, Any] = {"text": step}
            if first:
                item["hunk_id"] = first
            anchors.append(item)
        return {
            "critical_path": path,
            "critical_path_anchors": anchors,
            "human_must_judge": [
                {
                    "text": "是否真正满足产品需求（而非字面提示）？",
                    "severity": "warning",
                },
                {
                    "text": "失败路径与回滚是否可接受？",
                    "severity": "warning",
                },
            ],
            "attention_summary": "离线模板 Packet：请沿一条关键路径精读。",
            "failure_story": (
                "若 login 校验写错，未授权请求可能被放行（见 login.py）。"
                if "login" in user.lower() or "H1" in user
                else ""
            ),
            "author_quiz": [
                "Agent 采用了什么方案，为什么这样设计？",
                "哪些边界情况有测试覆盖？",
                "如果合入错误，最可能在哪里爆？",
            ],
            "user_facing_blast": _fake_user_blast(user),
        }


class OpenAiCompatibleLlm:
    def __init__(self, cfg: LlmConfig, *, timeout: float = 180.0) -> None:
        self.cfg = cfg
        self.timeout = timeout

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.cfg.model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return _parse_json_content(content)


def _fake_user_blast(user: str) -> dict[str, Any]:
    low = user.lower()
    if "auth" in low or "login" in low or "payment" in low:
        return {
            "summary": "若鉴权或支付路径写错，用户可能无法登录或发生错误扣款。",
            "change_class": "behavior",
            "confidence": "high",
            "surfaces": [
                {
                    "name": "用户登录 / 鉴权",
                    "severity": "high",
                    "reason": "触及 auth/login 相关路径",
                }
            ],
        }
    return {
        "summary": "离线模板：请核对面向用户的关键路径是否受影响。",
        "change_class": "behavior",
        "confidence": "low",
        "surfaces": [],
    }


def _numbered_questions(user: str) -> list[str]:
    if "QUESTIONS:" not in user:
        return []
    block = user.split("QUESTIONS:", 1)[1]
    if "TRANSCRIPT:" in block:
        block = block.split("TRANSCRIPT:", 1)[0]
    qs: list[str] = []
    for line in block.splitlines():
        line = line.strip()
        m = re.match(r"^\d+\.\s+(.+)$", line)
        if m:
            qs.append(m.group(1).strip())
    return qs


def _hunk_ids_from_user(user: str) -> list[str]:
    if "HUNKS" not in user:
        return []
    block = user.split("HUNKS", 1)[1]
    ids: list[str] = []
    for line in block.splitlines():
        line = line.strip()
        if line.startswith("Diff excerpt"):
            break
        m = re.match(r"^- (H\d+)\b", line)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids


def _evidence_names(user: str) -> list[str]:
    names: list[str] = []
    if "EVIDENCE:" not in user:
        return names
    block = user.split("EVIDENCE:", 1)[1]
    if "HUNKS" in block:
        block = block.split("HUNKS", 1)[0]
    for line in block.splitlines():
        line = line.strip()
        if line.startswith("- "):
            name = line[2:].split("[", 1)[0].split("(", 1)[0].strip()
            if name and name not in names:
                names.append(name)
        elif names and not line:
            break
    return names


def _parse_json_content(content: str) -> dict[str, Any]:
    content = content.strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            raise
        return json.loads(m.group(0))


def is_transient_llm_error(exc: BaseException) -> bool:
    """Timeout / 429 / brief gateway blip — safe to retry once."""
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (429, 502, 503)
    msg = str(exc).lower()
    return (
        "timed out" in msg
        or "timeout" in msg
        or "429" in msg
        or "rate limit" in msg
    )


def build_llm(cfg: LlmConfig) -> LlmClient:
    if cfg.enabled and cfg.api_key:
        return OpenAiCompatibleLlm(cfg)
    return FakeLlm()
