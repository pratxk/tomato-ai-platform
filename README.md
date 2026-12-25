# 🍅 Tomato AI Platform

An **OpenAI-compatible LLM gateway** with provider routing + fallback, per-team
budgets, semantic cache, guardrails, a versioned prompt registry, golden-dataset
evals, per-request tracing, and a refund reference agent that runs *through*
the gateway. Built for the India AI Open (AccioJob) Round 2 brief.

**Live demo:** https://tomato-ai-platform-pratiks-projects-dfe9cf21.vercel.app
**Demo keys:** `demo-key-alpha` ($5 budget), `demo-key-beta` ($0.02 — exhausts fast, demos 429), `demo-key-refunds`

No API keys needed: mock providers serve deterministic responses. Set
`OPENAI_API_KEY` (and optionally `OPENAI_BASE_URL` for Groq/Together/vLLM/…)
and a real `gpt-4o-mini` model joins the routing table automatically.

## Run locally (2 commands)

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload        # dashboard at http://localhost:8000
```

Tests: `pip install pytest httpx && python -m pytest tests -q` (14 tests).

## Try it

```bash
# OpenAI-compatible chat (works with the official OpenAI SDK: base_url=http://localhost:8000/v1)
curl -X POST localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer demo-key-alpha" -H "Content-Type: application/json" \
  -d '{"model":"tomato-fast","messages":[{"role":"user","content":"What is the capital of France?"}]}'

# Send it twice -> second is a semantic-cache hit, cost $0
# Model "tomato-flaky": primary provider fails -> fallback serves, trace shows both spans
# PII is redacted before the provider sees it; injection attempts get HTTP 400
curl -X POST localhost:8000/api/agent/refund -H "Content-Type: application/json" \
  -d '{"message":"Refund for ORD-1001 please"}'
curl -X POST localhost:8000/api/evals/run
```

## Architecture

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

Request path, in order: **auth → budget pre-check → input guardrails →
semantic cache → router (fallback + circuit breaker) → output guardrails →
cost debit → trace**. Every step appends a span; the dashboard shows the full
span list per trace.

### Subsystems

| Piece | How it works |
|---|---|
| **Routing/fallback** | Each model has an ordered provider chain. Failures fall through; after 2 consecutive failures a circuit breaker opens for 30s and the provider is skipped (visible in traces + dashboard). |
| **Budgets** | Per-key/team USD budget. Pre-check estimates cost (prompt tokens + 200 output) and returns **429** before spending; exact cost debited after. Soft limit at 80% adds `X-Tomato-Budget-Warning` header; remaining budget always in `X-Tomato-Budget-Remaining-USD`. |
| **Semantic cache** | Prompt embedded (hashed bag-of-words, 128-d, cosine ≥ 0.82), 1h TTL, hit/miss metrics. Cache hits cost $0 and skip the provider. |
| **Guardrails** | Input: PII (email/phone/card/Aadhaar) **redacted** before provider; prompt-injection patterns and blocked topics **blocked** (400). Output: PII redacted again. Every event audit-logged with trace id. |
| **Prompt registry** | Named prompts, immutable versions, draft → promote to active, rollback = promote old version. Variables via `{placeholders}`. The refund agent renders the active `refund-agent` version. |
| **Evals** | Golden dataset (5 cases incl. one injection that must block) run through the real gateway path, scored contains/blocked, runs persisted. LLM-judge is a drop-in scorer swap (see limitations). |
| **Tracing** | `tr_…` id per request, spans for budget/guardrails/cache/each provider attempt, latency, cost, provider, status. `GET /api/traces/{id}` + dashboard. |
| **Refund agent** | Explicit tool loop: `order_lookup → policy_check (30-day window, delivered?) → issue_refund`. Only the final explanation goes through the gateway (registry prompt, refunds team budget, traced). Already-refunded and unknown orders handled. |
| **Streaming** | `"stream": true` returns OpenAI-style SSE chunks + `[DONE]`. |

## Decisions, alternatives, why

- **Python + FastAPI** over TypeScript: the gateway is I/O + text processing;
  FastAPI gives typed request models and OpenAPI docs for free, and Python is
  where eval/agent tooling lives. TS would win if this were mostly a frontend.
- **SQLite, one file** over Postgres/Redis: zero-setup demo, survives restart
  locally, seed regenerates idempotently. On serverless/free tiers the local
  file is wiped (Vercel `/tmp`, Render free disk) — acceptable here because
  seed + demo state regenerate on boot; production would move traces/budgets
  to Postgres and cache/breaker state to Redis (they are isolated behind
  `store.py` / `cache.py` for exactly that swap).
- **Hashed bag-of-words embeddings** over a real embedding model: no key, no
  100MB download, deterministic — and honest about the trade-off: it matches
  lexical similarity, not true semantics ("capital of France" vs "Paris is
  the capital of what?" scores lower than a real embedder). `embed()` is one
  function to swap for OpenAI/`sentence-transformers` embeddings.
- **Estimate-then-debit budgets** over reserve/settle: simpler, and the
  estimate is conservative. Race: two parallel requests can both pass the
  pre-check near the limit — production fix is an atomic reservation row.
- **Regex/heuristic guardrails** over an ML classifier (Llama Guard etc.):
  explainable, zero latency/cost, every decision auditable — but paraphrased
  injections can slip through. Layered design: heuristics first, classifier
  as a second span later.
- **Explicit agent loop** over LangGraph: three tools, linear flow — a graph
  framework would be ceremony. The loop is plain functions a reviewer can
  read top-to-bottom; LangGraph earns its place when branching/retries grow.
- **Mock providers as first-class**: the demo, tests and evals must run with
  no keys and no network. Real provider is the same interface
  (`complete(messages, model) -> (text, usage)`), so routing/budget/tracing
  code paths are identical in both worlds.

## 20-minute walkthrough script

1. **(2m) Problem**: every team calling LLMs directly = no cost control, no
   fallback, no audit. A gateway is the one choke point to fix all three.
2. **(3m) Architecture**: walk the diagram; stress the request path order and
   *why* (budget before spend, guardrails before provider, cache before routing).
3. **(3m) Live: routing** — send `tomato-flaky`, show failed primary span +
   fallback serving; explain circuit breaker (2 failures → 30s open).
4. **(3m) Live: budgets + cache** — repeat a prompt (cache hit, $0), then
   team beta until soft-warning header and 429; explain estimate-then-debit.
5. **(3m) Live: guardrails** — PII prompt (redacted, audit log), injection
   prompt (400, blocked span). Honest limits of regex.
6. **(3m) Live: refund agent** — ORD-1001 refunded, ORD-1002 too old,
   ORD-1003 not delivered; show tool steps, prompt version, trace, cost.
   Then prompt registry: create v3, promote, rollback.
7. **(2m) Evals** — run suite 5/5; how a prompt/model change gets gated.
8. **(1m) Scaling & failure modes** — Postgres/Redis swaps, atomic budget
   reservation, real embeddings, classifier guardrails, multi-region,
   provider health checks, per-model rate limits.

## Honest limitations

- Mock models are deterministic fakes — they prove gateway behaviour, not model quality.
- Cache embeddings are lexical, not semantic in the ML sense (see decisions).
- Budget pre-check has a parallel-request race near the limit.
- Guardrails are heuristics; no ML classifier, no toxicity model.
- Evals score by substring/blocked; LLM-judge not wired (scorer is swappable).
- Single instance: circuit-breaker and cache-hit counters are in-memory;
  SQLite is single-writer. Fine for demo, not for multi-replica production.
- Demo keys are public by design; there is no key-management UI or rotation.

## API summary

`GET /v1/models` · `POST /v1/chat/completions` (streaming supported) ·
`GET /api/dashboard` · `GET /api/traces/{id}` · `GET/POST /api/prompts` ·
`POST /api/prompts/{name}/{version}/promote` · `POST /api/evals/run` ·
`GET /api/evals` · `POST /api/agent/refund` · `POST /api/demo/reset` · `GET /health`

## Deploy

Vercel (FastAPI framework preset, `api/index.py` entry, SQLite in `/tmp`) or
any Docker host: `docker build -t tomato . && docker run -p 8000:8000 tomato`.
Optional env: `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `TOMATO_DB`.
