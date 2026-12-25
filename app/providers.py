"""Providers and routing.

A provider is anything with complete(messages, model) -> (text, usage).
Mock providers make the whole demo work with no API keys. If OPENAI_API_KEY
is set, real OpenAI-compatible models join the routing table.
"""
import os
import time

import httpx


class ProviderError(Exception):
    pass


def count_tokens(text):
    # Rough, honest estimate: ~4 chars/token. Real providers return usage.
    return max(1, len(text) // 4)


class MockProvider:
    """Deterministic local model. `flaky` fails its first calls to demo fallback."""

    def __init__(self, name, style="helpful", fail_first=0):
        self.name = name
        self.style = style
        self.fail_first = fail_first
        self.calls = 0

    def complete(self, messages, model):
        self.calls += 1
        if self.calls <= self.fail_first:
            raise ProviderError(f"{self.name} simulated outage (call {self.calls})")
        last = messages[-1]["content"] if messages else ""
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        text = self._reply(last, system)
        usage = {
            "prompt_tokens": sum(count_tokens(m["content"]) for m in messages),
            "completion_tokens": count_tokens(text),
        }
        return text, usage

    def _reply(self, prompt, system):
        p = prompt.lower()
        if "refund" in system.lower() or "refund" in p:
            # Echo the policy decision from the system prompt, like a real
            # model following instructions would phrase it.
            import re
            match = re.search(r"Policy decision: (.+?)\. Explain", system)
            order = re.search(r"Order (ORD-\d+)", system)
            if match:
                return (f"Thanks for reaching out about {order.group(1) if order else 'your order'}. "
                        f"Decision: {match.group(1)}. "
                        "You will get a confirmation email shortly; anything else I can help with?")
            return f"Based on the order and policy details provided, here is the outcome: {prompt.strip()[:220]}"
        if "capital of france" in p:
            return "The capital of France is Paris."
        if "2+2" in p or "2 + 2" in p:
            return "2 + 2 = 4."
        if "hello" in p or "hi" in p.split()[:2]:
            return "Hello! I'm Tomato, your LLM gateway demo model. Ask me anything."
        if "summar" in p:
            return "Summary: " + prompt.strip()[:160]
        return f"[{self.name}] You asked: \"{prompt.strip()[:160]}\" — this is a deterministic mock response served through the Tomato gateway."


class OpenAIProvider:
    """Any OpenAI-compatible endpoint (OpenAI, Groq, Together, local vLLM...)."""

    def __init__(self, name="openai", base_url=None, api_key=None):
        self.name = name
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")

    def complete(self, messages, model):
        try:
            resp = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": model, "messages": messages},
                timeout=30,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} request failed: {exc}") from exc
        data = resp.json()
        return data["choices"][0]["message"]["content"], data.get("usage", {})


# model -> (price per 1k prompt tokens, price per 1k completion tokens, provider chain)
MODELS = {
    "tomato-fast": {"price": (0.0005, 0.0015), "chain": ["mock-fast", "mock-smart"]},
    "tomato-smart": {"price": (0.003, 0.012), "chain": ["mock-smart", "mock-fast"]},
    # primary always fails first calls -> watch fallback + circuit breaker work
    "tomato-flaky": {"price": (0.001, 0.002), "chain": ["mock-flaky", "mock-fast"]},
}
if os.environ.get("OPENAI_API_KEY"):
    MODELS["gpt-4o-mini"] = {"price": (0.00015, 0.0006), "chain": ["openai", "mock-fast"]}


def build_providers():
    providers = {
        "mock-fast": MockProvider("mock-fast"),
        "mock-smart": MockProvider("mock-smart", style="smart"),
        "mock-flaky": MockProvider("mock-flaky", fail_first=2),
    }
    if os.environ.get("OPENAI_API_KEY"):
        providers["openai"] = OpenAIProvider()
    return providers


class CircuitBreaker:
    """After N consecutive failures, skip a provider for a cooldown window."""

    def __init__(self, threshold=2, cooldown_s=30):
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self.failures = {}
        self.open_until = {}

    def allow(self, name):
        return time.time() >= self.open_until.get(name, 0)

    def record_success(self, name):
        self.failures[name] = 0

    def record_failure(self, name):
        self.failures[name] = self.failures.get(name, 0) + 1
        if self.failures[name] >= self.threshold:
            self.open_until[name] = time.time() + self.cooldown_s

    def state(self):
        now = time.time()
        return {name: ("open" if until > now else "closed") for name, until in self.open_until.items()}


class Router:
    def __init__(self, providers):
        self.providers = providers
        self.breaker = CircuitBreaker()

    def complete(self, model, messages, spans):
        """Try each provider in the chain; return (text, usage, provider_name)."""
        last_error = None
        for name in MODELS[model]["chain"]:
            if not self.breaker.allow(name):
                spans.append({"span": "route", "provider": name, "result": "skipped: circuit open"})
                continue
            started = time.time()
            try:
                text, usage = self.providers[name].complete(messages, model)
                self.breaker.record_success(name)
                spans.append({"span": "route", "provider": name, "result": "ok",
                              "latency_ms": round((time.time() - started) * 1000, 1)})
                return text, usage, name
            except ProviderError as exc:
                last_error = exc
                self.breaker.record_failure(name)
                spans.append({"span": "route", "provider": name, "result": f"failed: {exc}"})
        raise ProviderError(f"all providers failed for {model}: {last_error}")


def cost_usd(model, usage):
    in_price, out_price = MODELS[model]["price"]
    return round(usage.get("prompt_tokens", 0) / 1000 * in_price
                 + usage.get("completion_tokens", 0) / 1000 * out_price, 6)
