"""L5 recitation: organize IME/speech transcript against author quiz.

Does not transcribe audio. The author types or uses OS input-method
speech-to-text; this module only structures that text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from layered_review_agent.llm.client import LlmClient
from layered_review_agent.soft_fail import call_or_default

STATUSES = ("covered", "partial", "unanswered")

STATUS_ZH = {
    "covered": "已覆盖",
    "partial": "部分覆盖",
    "unanswered": "未答到",
}

SYSTEM = (
    "You organize an author recitation transcript for a code-review knowledge gate. "
    "Reply JSON with keys: summary (str), answers (array of "
    "{question, status, points, gap}). "
    "status must be covered, partial, or unanswered. "
    "points is a string array of key points taken ONLY from the TRANSCRIPT. "
    "gap is a short Chinese string of what the transcript did not cover; "
    "empty if covered. "
    "summary, points, gap, and question echo MUST be Simplified Chinese. "
    "Use ONLY information present in the TRANSCRIPT. "
    "Do not infer design reasons from the change, diff, or quiz wording. "
    "If the transcript does not address a question, status=unanswered and points=[]."
)


@dataclass
class RecitationResult:
    transcript: str
    questions: list[str]
    answers: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    all_covered: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "transcript": self.transcript,
            "questions": self.questions,
            "answers": self.answers,
            "summary": self.summary,
            "all_covered": self.all_covered,
            "error": self.error,
        }


def organize_recitation(
    llm: LlmClient,
    *,
    questions: list[str],
    transcript: str,
    title: str = "",
) -> RecitationResult:
    """Structure a spoken/typed recitation. Never raises for LLM failures."""
    text = (transcript or "").strip()
    qs = [str(q).strip() for q in questions if str(q).strip()]
    if not text:
        return RecitationResult(
            transcript="",
            questions=qs,
            error="empty_transcript",
            summary="没有口述内容。",
            answers=[
                {
                    "question": q,
                    "status": "unanswered",
                    "status_zh": STATUS_ZH["unanswered"],
                    "points": [],
                    "gap": "口述为空",
                }
                for q in qs
            ],
        )
    def _from_llm() -> RecitationResult:
        raw = llm.complete_json(SYSTEM, _user_prompt(qs, text, title))
        answers = _sanitize_answers(qs, raw.get("answers") or [])
        summary = str(raw.get("summary") or "").strip() or _fallback_summary(answers)
        return RecitationResult(
            transcript=text,
            questions=qs,
            answers=answers,
            summary=summary,
            all_covered=bool(answers) and all(a["status"] == "covered" for a in answers),
        )

    def _from_heuristic(exc: BaseException) -> RecitationResult:
        answers = _heuristic_answers(qs, text)
        return RecitationResult(
            transcript=text,
            questions=qs,
            answers=answers,
            summary=_fallback_summary(answers),
            all_covered=bool(answers) and all(a["status"] == "covered" for a in answers),
            error=str(exc)[:500],
        )

    return call_or_default(_from_llm, _from_heuristic)


def _user_prompt(questions: list[str], transcript: str, title: str) -> str:
    q_lines = "\n".join(f"{i + 1}. {q}" for i, q in enumerate(questions))
    return (
        f"Title: {title or '（无）'}\n\n"
        f"QUESTIONS:\n{q_lines or '（无复述题）'}\n\n"
        f"TRANSCRIPT:\n{transcript[:8000]}"
    )


def _sanitize_answers(
    questions: list[str], raw_answers: Any
) -> list[dict[str, Any]]:
    by_q: dict[str, dict[str, Any]] = {}
    if isinstance(raw_answers, list):
        for row in raw_answers:
            if not isinstance(row, dict):
                continue
            q = str(row.get("question") or "").strip()
            if not q:
                continue
            by_q[q] = row
            by_q.setdefault(q.rstrip("？?"), row)

    out: list[dict[str, Any]] = []
    for q in questions:
        row = by_q.get(q) or by_q.get(q.rstrip("？?"))
        row = row or {}
        status = str(row.get("status") or "unanswered").strip().lower()
        zh_map = {"已覆盖": "covered", "部分覆盖": "partial", "未答到": "unanswered"}
        status = zh_map.get(status, status)
        if status not in STATUSES:
            status = "unanswered"
        points = [str(p).strip() for p in (row.get("points") or []) if str(p).strip()]
        if status == "unanswered":
            points = []
        gap = str(row.get("gap") or "").strip()
        if status == "covered":
            gap = ""
        elif not gap:
            gap = "口述未覆盖此题" if status == "unanswered" else "口述只覆盖了部分"
        out.append(
            {
                "question": q,
                "status": status,
                "status_zh": STATUS_ZH[status],
                "points": points[:8],
                "gap": gap[:200],
            }
        )
    return out


def _heuristic_answers(questions: list[str], transcript: str) -> list[dict[str, Any]]:
    """If LLM fails, keep transcript and mark questions unanswered."""
    snippet = transcript[:80] + ("…" if len(transcript) > 80 else "")
    return [
        {
            "question": q,
            "status": "unanswered",
            "status_zh": STATUS_ZH["unanswered"],
            "points": [],
            "gap": "整理失败，请对照口述原文自行判断：" + snippet,
        }
        for q in questions
    ]


def _fallback_summary(answers: list[dict[str, Any]]) -> str:
    if not answers:
        return "已保存口述原文。"
    n = len(answers)
    covered = sum(1 for a in answers if a["status"] == "covered")
    return f"口述对照 {n} 题：{covered} 题已覆盖，{n - covered} 题未完全讲清。"
