"""SDK 对外只暴露三个结构：Finding（AI 说了什么）、Decision（这一步怎么办）、Position（位子在哪）。

字段名与服务端 FindingResult 一一对应，不做改名——改名就得多一层翻译，
以后排查问题时两边对不上。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Verdict = Literal["pass", "review", "block"]


@dataclass
class Finding:
    """服务端的 FindingResult，原样透传。"""

    run_id: str
    expert: str
    conclusion: str
    evidence: list[str] = field(default_factory=list)
    confidence: float = 0.0
    proposed_change: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, int] = field(default_factory=dict)
    status: str = "ok"
    error_code: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Finding":
        return cls(
            run_id=str(data.get("run_id") or ""),
            expert=str(data.get("expert") or ""),
            conclusion=str(data.get("conclusion") or ""),
            evidence=list(data.get("evidence") or []),
            confidence=float(data.get("confidence") or 0.0),
            proposed_change=dict(data.get("proposed_change") or {}),
            usage=dict(data.get("usage") or {}),
            status=str(data.get("status") or "ok"),
            error_code=str(data.get("error_code") or ""),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "expert": self.expert,
            "conclusion": self.conclusion,
            "evidence": list(self.evidence),
            "confidence": self.confidence,
            "proposed_change": dict(self.proposed_change),
            "usage": dict(self.usage),
            "status": self.status,
            "error_code": self.error_code,
        }


@dataclass
class Decision:
    """这一步该放行、该复核、还是该拦。verdict 由岗位规则算，不是模型给的。"""

    verdict: Verdict
    reason: str
    finding: Finding
    rule: str = ""
    needs_human: bool = False
    degrade_to: str = ""
    # 走了超时或错误降级时为真：结论还在，但不可当作依据。
    degraded: bool = False
    run_id: str = ""
    position: str = ""
    stage: str = ""
    elapsed_ms: int = 0

    @property
    def blocked(self) -> bool:
        return self.verdict == "block"

    @property
    def passed(self) -> bool:
        return self.verdict == "pass"

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "reason": self.reason,
            "rule": self.rule,
            "needs_human": self.needs_human,
            "degraded": self.degraded,
            "degrade_to": self.degrade_to,
            "run_id": self.run_id,
            "position": self.position,
            "stage": self.stage,
            "elapsed_ms": self.elapsed_ms,
            "finding": self.finding.as_dict(),
        }


@dataclass
class Position:
    """岗位卡的服务端投影。SDK 只缓存，不复制正文——改一次所有接入方生效。"""

    id: str
    name: str = ""
    project: str = ""
    stage: str = ""
    expert: str = ""
    authority: str = "suggest"
    degrade: str = "escalate"
    question_template: str = ""
    verdict_rules: dict[str, Any] = field(default_factory=dict)
    acceptance: list[str] = field(default_factory=list)
    budget: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Position":
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or ""),
            project=str(data.get("project") or ""),
            stage=str(data.get("stage") or ""),
            expert=str(data.get("expert") or ""),
            authority=str(data.get("authority") or "suggest"),
            degrade=str(data.get("degrade") or "escalate"),
            question_template=str(data.get("question_template") or ""),
            verdict_rules=dict(data.get("verdict_rules") or {}),
            acceptance=list(data.get("acceptance") or []),
            budget=dict(data.get("budget") or {}),
        )
