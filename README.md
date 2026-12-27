# StopLoop

StopLoop prevents runaway agent execution with fingerprint-based detection,
recoverable structured fallbacks, adaptive budgets, and Sentry-native
observability. Built for the Sentry Agent Tracing Challenge on DEV.

Renamed from LoopGuard to StopLoop on 2026-12-23 (azeriem's call). The
Sentry project slug stays `loopguard`; traces sent 2026-12-23 evening
carry the former LoopGuard name and `loopguard.*` tags.

An agent calls a tool that fails the same way every time. Unguarded, it
retries blindly. Guarded, StopLoop fingerprints each failure and trips on
a duplicate failure, an A-B-A-B oscillation, or a budget ceiling, returning
a structured safe fallback before another model call. Sentry Agent Tracing
spans (`invoke_agent` / `chat` / `execute_tool`, plus a `stoploop.trip`
guard-decision span) prove the before/after delta: same prompt, same tool,
same failure.

## Run (no account, no keys, no cost)

```bash
cd src
python3 agent.py --mode both                        # duplicate-failure scenario
python3 agent.py --mode both --scenario oscillation # A-B-A-B tool oscillation
python3 agent.py --mode both --scenario budget      # varied args, budget trip
python3 agent.py --mode both --scenario success     # control: no false trip
python3 agent.py --mode both --scenario all
cd .. && python3 -m unittest discover -s tests -v   # 11 tests
```

Measured locally (re-verified 2026-12-23): duplicate scenario unguarded 8 attempts /
1,280 estimated tokens / gave up, guarded 2 attempts / 320 estimated
tokens / `safe_fallback` (`duplicate_failure`). Oscillation: 8 vs 4 attempts (`oscillation` trip). Budget (varied args,
`max_calls=3`): 8 vs 3 attempts (`budget_exceeded`). Success control:
1 attempt both modes, no false trip.

## Send real traces to Sentry (optional)

```bash
pip install -r requirements.txt   # sentry-sdk 3.x
export SENTRY_DSN="..."           # your own Sentry project DSN, env only
cd src && python3 agent.py --mode both --scenario all
```

Then open Sentry → Explore → Agents (or Dashboards → AI Agents): each run
is one trace under conversation `stoploop-<scenario>-<mode>`. The free
Developer plan includes Agent Tracing; no paid plan is needed.

## Disclosure

The decision loop is a local deterministic simulation (`stoploop-sim-1`,
no model spend), so anyone can run the demo with zero API keys. Tool
calls, guard decisions, span records and Sentry emission are real. Token
counts are estimated (160/step) and labelled `tokens_are_estimated` in
every output and span. Local latency is sub-millisecond and is not
published as a result.

## Environment

- `SENTRY_DSN` (optional): set in your own environment to attach real
  Sentry tracing. Never commit it, never paste it into chat or screenshots.
