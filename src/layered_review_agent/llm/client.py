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
        for marker in ("验收标准：\n", "Acceptance criteria:\n"):
            if marker in user:
                criteria_block = user.split(marker, 1)[1].split("\n\n", 1)[0].strip()
                break
        needs_spec = criteria_block in ("", "(none)", "（无）")
        if "diff-scoped code sequence" in system or "code sequence" in system.lower():
            names = _evidence_names(user)
            if len(names) >= 2:
                a, b = names[0], names[1]
            elif names:
                a, b = "Caller", names[0]
            else:
                a, b = "Caller", "Change"
            return {
                "title": "关键路径（离线模板）",
                "participants": [
                    {"name": a, "kind": "module"},
                    {"name": b, "kind": "module"},
                ],
                "messages": [
                    {"from": a, "to": b, "label": "沿 diff 调用", "async": False},
                ],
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
        return {
            "critical_path": [
                "确认主输入入口",
                "沿 diff 追踪变换步骤",
                "检查零值 / 空值 / 最大值边界",
                "核对各分支的权限判断",
            ],
            "human_must_judge": [
                "是否真正满足产品需求（而非字面提示）？",
                "失败路径与回滚是否可接受？",
            ],
            "attention_summary": "离线模板 Packet：请沿一条关键路径精读。",
            "author_quiz": [
                "Agent 采用了什么方案，为什么这样设计？",
                "哪些边界情况有测试覆盖？",
                "如果合入错误，最可能在哪里爆？",
            ],
        }


class OpenAiCompatibleLlm:
    def __init__(self, cfg: LlmConfig, *, timeout: float = 60.0) -> None:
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


def _evidence_names(user: str) -> list[str]:
    names: list[str] = []
    if "EVIDENCE:" not in user:
        return names
    block = user.split("EVIDENCE:", 1)[1]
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


def build_llm(cfg: LlmConfig) -> LlmClient:
    if cfg.enabled and cfg.api_key:
        return OpenAiCompatibleLlm(cfg)
    return FakeLlm()
