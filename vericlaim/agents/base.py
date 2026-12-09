from __future__ import annotations

from dataclasses import dataclass, field

from ..schemas import ErrorState, Evidence


@dataclass
class AgentOutput:
    evidences: list[Evidence] = field(default_factory=list)
    issues: list[tuple[ErrorState, str]] = field(default_factory=list)

    @property
    def status(self) -> str:
        if not self.issues:
            return "ok"
        return "partial" if self.evidences else "failed"
