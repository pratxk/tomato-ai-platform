# Architecture — Tomato AI Platform

An OpenAI-compatible LLM gateway: one choke point between teams and LLM
providers for cost control, fallback, guardrails, and audit.

## Request path

Every chat request flows in this order, and every step appends a trace span:

**auth → budget pre-check → input guardrails → semantic cache → router
(fallback chain + circuit breaker) → output guardrails → cost debit → trace**

Why this order: budget is checked before spending, PII is redacted before any
provider sees the prompt, and the cache is consulted before routing so hits
cost $0 and skip the provider entirely.

```mermaid
flowchart LR
  Client -->|Bearer key| GW[Gateway<br/>FastAPI]
  GW --> Auth[Auth + budget<br/>pre-check]
  Auth --> G1[Input guardrails<br/>PII redact / injection block]
  G1 --> Cache{Semantic<br/>cache}
  Cache -->|hit $0| Resp[Response +<br/>budget headers]
  Cache -->|miss| Router[Router: fallback chain<br/>+ circuit breaker]
  Router --> P1[mock-fast]
  Router --> P2[mock-smart / flaky]
  Router --> P3[OpenAI-compatible<br/>real provider, env key]
  P1 & P2 & P3 --> G2[Output guardrails]
  G2 --> Cost[Cost accounting<br/>debit team budget]
  Cost --> Resp
  GW -.-> Trace[(SQLite: traces, spans,<br/>guardrail audit, prompts,<br/>evals, cache, orders)]
  Agent[Refund agent<br/>tools: lookup/policy/issue] -->|through gateway| GW
  Dash[Dashboard] --> GW
```

## Stack

- **Python + FastAPI** — typed request models, OpenAPI docs, I/O + text
  processing workload; eval/agent tooling lives in Python.
- **SQLite (one file)** — zero-setup demo; seed regenerates idempotently.
  Production swap: Postgres for traces/budgets, Redis for cache/breaker state
  (isolated behind `store.py` / `cache.py`).
- **HTML dashboard** served by the same app; deployed on **Vercel**
  (`api/index.py` entry, SQLite in `/tmp`).

## Subsystems

| Piece | How it works |
|---|---|
| Routing/fallback | Each model has an ordered provider chain; failures fall through. After 2 consecutive failures a circuit breaker opens for 30s and the provider is skipped (visible in traces + dashboard). |
| Budgets | Per-key/team USD budget. Pre-check estimates cost (prompt tokens + 200 output) and returns 429 before spending; exact cost debited after. Soft limit at 80% adds a warning header; remaining budget always in response headers. |
| Semantic cache | Prompt embedded (hashed bag-of-words, 128-d, cosine ≥ 0.82), 1h TTL, hit/miss metrics. Hits cost $0. |
| Guardrails | Input: PII (email/phone/card/Aadhaar) redacted before provider; injection patterns and blocked topics blocked (400). Output: PII redacted again. Every event audit-logged with trace id. |
| Prompt registry | Named prompts, immutable versions, draft → promote to active, rollback = promote old version. `{placeholder}` variables. |
| Evals | Golden dataset (5 cases, incl. one injection that must block) run through the real gateway path, scored contains/blocked, runs persisted. |
| Tracing | `tr_…` id per request; spans for budget/guardrails/cache/each provider attempt, latency, cost, provider, status. |
| Refund agent | Explicit tool loop `order_lookup → policy_check → issue_refund`; only the final explanation goes through the gateway (registry prompt, team budget, traced). |
| Streaming | `"stream": true` returns OpenAI-style SSE chunks + `[DONE]`. |

## Key decisions and trade-offs

- **Mock providers as first-class**: demo, tests, and evals run with no keys
  and no network. A real OpenAI-compatible provider (env key) uses the same
  interface, so routing/budget/tracing paths are identical.
- **Hashed bag-of-words embeddings** over a real embedding model: no key, no
  download, deterministic — but lexical, not true semantics. `embed()` is one
  function to swap.
- **Estimate-then-debit budgets**: simpler than reserve/settle; a parallel
  race exists near the limit — production fix is an atomic reservation row.
- **Regex/heuristic guardrails**: explainable and auditable, but paraphrased
  injections can slip through; an ML classifier would be a second layer.
- **Explicit agent loop** over a graph framework: three tools, linear flow.

## Honest limitations

- Mock models prove gateway behaviour, not model quality.
- Cache embeddings are lexical; guardrails are heuristics; evals score by
  substring/blocked (LLM-judge is a swappable scorer).
- Single instance: breaker/cache counters in-memory, SQLite single-writer —
  fine for demo, not multi-replica production.
- Demo keys are public by design; no key-management UI or rotation.

See `README.md` for run instructions, API summary, and the walkthrough script.
