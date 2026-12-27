"""StopLoop: a deterministic circuit breaker for agent tool loops.

Atlas-authored for the Sentry Agent Tracing Challenge, 2026-12-22.
Stdlib only. No model, network, or Sentry dependency in the guard itself,
so the trip decision is reproducible and unit-testable offline.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


def canonical(value: Any) -> Any:
    """Normalise arguments so key order / whitespace cannot dodge the guard."""
    if isinstance(value, dict):
        return {str(k).strip(): canonical(value[k]) for k in sorted(value, key=lambda x: str(x))}
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def fingerprint(tool: str, args: Any, error: str) -> str:
    payload = json.dumps(
        {"tool": tool.strip(), "args": canonical(args), "error": " ".join(error.split())},
        sort_keys=True, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


@dataclass
class Trip:
    reason: str            # duplicate_failure | oscillation | budget_exceeded
    fingerprint: str
    failures_seen: int
    detail: str

    def fallback(self) -> dict:
        return {
            "status": "safe_fallback",
            "reason": self.reason,
            "fingerprint": self.fingerprint,
            "failures_seen": self.failures_seen,
            "message": "StopLoop stopped the retry loop before another model call. "
                       "Hand this structured failure to a human or a different tool.",
            "detail": self.detail,
        }


@dataclass
class StopLoop:
    duplicate_limit: int = 2     # trip on the 2nd identical failure
    max_calls: int = 12          # hard budget, whatever the failure shape
    max_estimated_tokens: int = 4000
    _seen: dict = field(default_factory=dict)
    _sequence: list = field(default_factory=list)
    calls: int = 0
    estimated_tokens: int = 0

    def record_failure(self, tool: str, args: Any, error: str,
                       estimated_tokens: int = 0) -> Trip | None:
        self.calls += 1
        self.estimated_tokens += estimated_tokens
        fp = fingerprint(tool, args, error)
        self._seen[fp] = self._seen.get(fp, 0) + 1
        self._sequence.append(fp)

        if self.calls >= self.max_calls or self.estimated_tokens >= self.max_estimated_tokens:
            return Trip("budget_exceeded", fp, self._seen[fp],
                        f"calls={self.calls} estimated_tokens={self.estimated_tokens}")
        # Oscillation A-B-A-B: two distinct failures taking turns.
        s = self._sequence
        if len(s) >= 4 and s[-1] == s[-3] and s[-2] == s[-4] and s[-1] != s[-2]:
            return Trip("oscillation", fp, self._seen[fp],
                        "A-B-A-B failure oscillation detected")
        if self._seen[fp] >= self.duplicate_limit:
            return Trip("duplicate_failure", fp, self._seen[fp],
                        f"identical failure seen {self._seen[fp]} times")
        return None

    def record_success(self) -> None:
        # Progress resets failure memory: a recovered tool is not a loop.
        self.calls += 1
        self._sequence.clear()
        self._seen.clear()
