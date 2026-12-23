"""TypeSafe Jev client: typed questions → structured answers. No prose generation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


class JevError(RuntimeError):
    """Transport or API failure; callers fall back to mechanical paths."""


@dataclass
class JevResult:
    model: str
    answers: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    def choice(self, qid: str) -> str | None:
        row = self.answers.get(qid) or {}
        if row.get("type") == "choice":
            return str(row.get("choice") or "") or None
        return None

    def confidence(self, qid: str) -> float | None:
        row = self.answers.get(qid) or {}
        if "confidence" not in row:
            return None
        try:
            return float(row["confidence"])
        except (TypeError, ValueError):
            return None

    def noul(self, qid: str) -> float | None:
        row = self.answers.get(qid) or {}
        if row.get("type") != "noul":
            return None
        value = row.get("noul")
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def score(self, qid: str) -> float | None:
        row = self.answers.get(qid) or {}
        if row.get("type") != "score":
            return None
        value = row.get("score")
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None


class JevClient(Protocol):
    def evaluate(
        self, state: Any, questions: dict[str, Any]
    ) -> JevResult: ...


class FakeJev:
    """Offline stand-in. Optional canned answers keyed by question id."""

    def __init__(
        self,
        answers: dict[str, Any] | None = None,
        *,
        fail: bool = False,
        model: str = "fake-jev",
    ) -> None:
        self._answers = dict(answers or {})
        self.fail = fail
        self.model = model
        self.calls: list[dict[str, Any]] = []

    def evaluate(self, state: Any, questions: dict[str, Any]) -> JevResult:
        self.calls.append({"state": state, "questions": dict(questions)})
        if self.fail:
            raise JevError("FakeJev forced failure")
        out: dict[str, Any] = {}
        for qid, q in questions.items():
            if qid in self._answers:
                out[qid] = dict(self._answers[qid])
                continue
            qtype = str((q or {}).get("type") or "")
            if qtype == "choice":
                criteria = (q or {}).get("criteria") or {}
                first = next(iter(criteria), "R1")
                out[qid] = {
                    "type": "choice",
                    "choice": first,
                    "probabilities": {k: (1.0 if k == first else 0.0) for k in criteria},
                    "confidence": 0.9,
                }
            elif qtype == "score":
                criteria = list((q or {}).get("criteria") or ["a", "b"])
                out[qid] = {
                    "type": "score",
                    "score": 1.0,
                    "legend": {str(i): c for i, c in enumerate(criteria)},
                    "probabilities": {
                        str(i): (1.0 if i == 1 else 0.0) for i in range(len(criteria))
                    },
                    "confidence": 0.9,
                }
            elif qtype == "noul":
                out[qid] = {"type": "noul", "noul": 0.2}
            else:
                out[qid] = {"type": qtype or "unknown"}
        return JevResult(model=self.model, answers=out, usage={}, raw={"answers": out})


class HttpJev:
    """POST /v1/systemone via httpx. No typesafe_sdk dependency."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.typesafe.ai",
        model: str = "jev-latest",
        timeout: float = 60.0,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def evaluate(self, state: Any, questions: dict[str, Any]) -> JevResult:
        url = f"{self.base_url}/v1/systemone"
        payload = {"state": state, "model": self.model, "questions": questions}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise JevError(f"Jev transport error: {exc}") from exc
        if resp.status_code >= 400:
            detail = (resp.text or "")[:400]
            raise JevError(f"Jev HTTP {resp.status_code}: {detail}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise JevError("Jev response is not JSON") from exc
        if not isinstance(data, dict):
            raise JevError("Jev response must be an object")
        answers = data.get("answers") or {}
        if not isinstance(answers, dict):
            answers = {}
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        return JevResult(
            model=str(data.get("model") or self.model),
            answers=answers,
            usage=usage,
            raw=data,
        )


def build_jev(cfg: Any) -> JevClient:
    """Build client from JevConfig-like object. Disabled → FakeJev (no network)."""
    enabled = bool(getattr(cfg, "enabled", False))
    api_key = str(getattr(cfg, "api_key", "") or "")
    if not enabled or not api_key:
        return FakeJev()
    return HttpJev(
        api_key=api_key,
        base_url=str(getattr(cfg, "base_url", "https://api.typesafe.ai") or "").rstrip("/")
        or "https://api.typesafe.ai",
        model=str(getattr(cfg, "model", "jev-latest") or "jev-latest"),
    )
