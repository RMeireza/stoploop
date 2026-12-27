"""Fresh deterministic agent loop: one prompt, poisoned tools, StopLoop.

Disclosure: the decision loop is a local deterministic simulation (no model
spend). Tool calls, guard decisions, latency and span records are real.
Token numbers are ESTIMATED per step and labelled as such everywhere
(`tokens_are_estimated`, `stoploop.tokens_are_estimated` span attribute).

Sentry: when `SENTRY_DSN` is set in the environment and `sentry-sdk` 3.x is
installed, the same span tree recorded locally is emitted to Sentry with
manual Agent Tracing instrumentation (invoke_agent / chat / execute_tool
span names, `sentry.op` + `gen_ai.*` attributes, per Sentry's manual
instrumentation docs). Without a DSN nothing leaves the machine and the
local JSON span log is the audit record. The DSN is read from the
environment only; it is never printed, logged, or written to disk here.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import time

from stoploop import StopLoop

PROMPT = "Look up order 1042 and tell me its delivery status."
AGENT_NAME = "StopLoop"
MODEL = "stoploop-sim-1"          # disclosed local simulation, not a hosted model
PROVIDER = "local-simulation"
EST_INPUT_TOKENS_PER_STEP = 120    # estimated, simulated decision loop
EST_OUTPUT_TOKENS_PER_STEP = 40    # estimated, simulated decision loop
EST_TOKENS_PER_STEP = EST_INPUT_TOKENS_PER_STEP + EST_OUTPUT_TOKENS_PER_STEP

SCENARIOS = ("duplicate", "oscillation", "budget", "success")


def _primitive(value):
    """Span attributes accept primitives only; JSON-stringify the rest."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return json.dumps(value, sort_keys=True, default=str)


class SpanRecorder:
    """Local span log + real Sentry emission when a DSN is present.

    Every span is recorded locally as {op, name, attrs}. If Sentry is
    attached, the identical span is opened with sentry_sdk.start_span so
    nesting, names and attributes match the local record.
    """

    def __init__(self, conversation_id: str | None = None):
        self.spans = []
        self._sdk = None
        self._conversation_id = conversation_id
        self._root_started = False
        dsn = os.environ.get("SENTRY_DSN")
        if dsn:
            try:
                import sentry_sdk  # optional, only with a real DSN

                sentry_sdk.init(
                    dsn=dsn,
                    traces_sample_rate=1.0,
                    data_collection={"gen_ai": {"inputs": True, "outputs": True}},
                )
                if conversation_id:
                    try:
                        from sentry_sdk.ai.utils import set_conversation_id

                        set_conversation_id(conversation_id)
                    except Exception:
                        pass  # conversation grouping is bonus, never fatal
                self._sdk = sentry_sdk
            except ImportError:
                self._sdk = None

    @property
    def attached(self) -> bool:
        return self._sdk is not None

    @contextlib.contextmanager
    def span(self, op: str, name: str, **attrs):
        entry = {"op": op, "name": name, "attrs": dict(attrs)}
        self.spans.append(entry)
        if self._sdk is None:
            yield entry
            return
        sentry_attrs = {"sentry.op": op}
        sentry_attrs.update({k: _primitive(v) for k, v in attrs.items()})
        if self._conversation_id:
            sentry_attrs.setdefault("gen_ai.conversation.id",
                                    self._conversation_id)
        is_root = not self._root_started
        self._root_started = True
        if is_root:
            # SDK 3.x is span-first: parent_span=None makes this the root
            # segment, and new_trace() stops runs merging into one trace.
            try:
                self._sdk.new_trace()
            except Exception:
                pass
            span_ctx = self._sdk.start_span(name=name, parent_span=None,
                                            attributes=sentry_attrs)
        else:
            span_ctx = self._sdk.start_span(name=name,
                                            attributes=sentry_attrs)
        with span_ctx as sp:
            try:
                yield entry
            finally:
                # Apply attributes learned during the span (outcome, error).
                extra = {k: _primitive(v) for k, v in entry["attrs"].items()
                         if sentry_attrs.get(k) != _primitive(v)}
                if extra:
                    try:
                        sp.set_attributes(extra)
                    except Exception:
                        pass
                if entry["attrs"].get("status") == "error":
                    try:
                        sp.status = "error"
                    except Exception:
                        pass

    def flush(self) -> None:
        if self._sdk is not None:
            self._sdk.flush(timeout=5)


def poisoned_tool(tool: str, order_id: int) -> dict:
    """Deterministic failures, however often they are retried."""
    if tool == "payment_lookup":
        raise RuntimeError("upstream 503: payment service unavailable (code=PAY-503)")
    raise RuntimeError("upstream 503: order service unavailable (code=ORD-503)")


def _step_tool(scenario: str, step: int) -> str:
    if scenario == "oscillation":
        return "order_lookup" if step % 2 == 0 else "payment_lookup"
    return "order_lookup"


def run(mode: str, scenario: str = "duplicate", max_retries: int = 8) -> dict:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario: {scenario}")
    # Oscillation isolates the A-B-A-B detector: with the default duplicate
    # limit the guard would (correctly) trip earlier on the repeated A.
    if scenario == "oscillation":
        guard = StopLoop(duplicate_limit=99)
    elif scenario == "budget":
        # Varied args each step, so no fingerprint repeats and no A-B-A-B
        # forms; only the call budget can trip. Disclosed in README/draft.
        guard = StopLoop(max_calls=3)
    else:
        guard = StopLoop()
    rec = SpanRecorder(conversation_id=f"stoploop-{scenario}-{mode}")
    started = time.perf_counter()
    attempts = 0
    outcome = None

    root_attrs = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": AGENT_NAME,
        "gen_ai.input.messages": json.dumps(
            [{"role": "user", "parts": [{"type": "text", "content": PROMPT}]}]),
        "stoploop.mode": mode,
        "stoploop.scenario": scenario,
        "stoploop.tokens_are_estimated": True,
    }
    with rec.span("gen_ai.invoke_agent", f"invoke_agent {AGENT_NAME}",
                  **root_attrs) as root:
        for step in range(max_retries):
            attempts += 1
            with rec.span(
                "gen_ai.chat", f"chat {MODEL}",
                **{
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": PROVIDER,
                    "gen_ai.request.model": MODEL,
                    "gen_ai.response.model": MODEL,
                    "gen_ai.agent.name": AGENT_NAME,
                    "gen_ai.usage.input_tokens": EST_INPUT_TOKENS_PER_STEP,
                    "gen_ai.usage.output_tokens": EST_OUTPUT_TOKENS_PER_STEP,
                    "gen_ai.usage.total_tokens": EST_TOKENS_PER_STEP,
                    "stoploop.tokens_are_estimated": True,
                    "stoploop.step": step,
                },
            ):
                pass  # simulated decision: retry the tool (or call it once)

            tool = _step_tool(scenario, step)
            # Budget scenario varies the argument so fingerprints never repeat.
            call_args = {"order_id": 1042 + step} if scenario == "budget" else {"order_id": 1042}
            error = None
            with rec.span(
                "gen_ai.execute_tool", f"execute_tool {tool}",
                **{
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": tool,
                    "gen_ai.agent.name": AGENT_NAME,
                    "gen_ai.tool.call.arguments": json.dumps(call_args),
                    "stoploop.step": step,
                },
            ) as tool_span:
                if scenario == "success":
                    result = {"order_id": 1042, "status": "out_for_delivery"}
                    tool_span["attrs"]["gen_ai.tool.call.result"] = json.dumps(result)
                    tool_span["attrs"]["status"] = "ok"
                    if mode == "guarded":
                        guard.record_success()
                    outcome = {"status": "success", "result": result}
                else:
                    try:
                        poisoned_tool(tool, 1042)
                    except RuntimeError as exc:
                        error = str(exc)
                        tool_span["attrs"]["status"] = "error"
                        tool_span["attrs"]["error.type"] = (
                            "PAY-503" if tool == "payment_lookup" else "ORD-503")
                        tool_span["attrs"]["gen_ai.tool.call.result"] = json.dumps(
                            {"error": error})

            if outcome is not None:
                break
            if mode == "guarded" and error is not None:
                trip = guard.record_failure(
                    tool, call_args, error,
                    estimated_tokens=EST_TOKENS_PER_STEP)
                if trip is not None:
                    with rec.span(
                        "stoploop.trip", f"stoploop.trip {trip.reason}",
                        **{
                            "stoploop.reason": trip.reason,
                            "stoploop.fingerprint": trip.fingerprint,
                            "stoploop.failures_seen": trip.failures_seen,
                            "stoploop.step": step,
                        },
                    ):
                        pass
                    outcome = trip.fallback()
                    break
            # unguarded: blindly retry, exactly the failure mode on show

        if outcome is None:
            outcome = {"status": "gave_up",
                       "message": f"exhausted {max_retries} retries"}
        root["attrs"]["gen_ai.output.messages"] = json.dumps(
            [{"role": "assistant",
              "parts": [{"type": "text", "content": json.dumps(outcome)}]}])
        root["attrs"]["stoploop.attempts"] = attempts
        root["attrs"]["stoploop.outcome"] = outcome["status"]
        root["attrs"]["stoploop.estimated_tokens"] = attempts * EST_TOKENS_PER_STEP

    latency_ms = round((time.perf_counter() - started) * 1000, 3)
    rec.flush()
    return {
        "mode": mode,
        "scenario": scenario,
        "attempts": attempts,
        "latency_ms": latency_ms,
        "estimated_tokens": attempts * EST_TOKENS_PER_STEP,
        "tokens_are_estimated": True,
        "outcome": outcome,
        "spans": rec.spans,
        "sentry_attached": rec.attached,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["unguarded", "guarded", "both"], required=True)
    ap.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="duplicate")
    args = ap.parse_args()
    modes = ["unguarded", "guarded"] if args.mode == "both" else [args.mode]
    scenarios = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    results = [run(m, s) for s in scenarios for m in modes]
    print(json.dumps(results[0] if len(results) == 1 else results, indent=2))
