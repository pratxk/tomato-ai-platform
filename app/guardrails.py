"""Guardrails: each rule returns (action, detail, cleaned_text).
Actions: allow, redact (continue with cleaned text), block (stop, 400).
Every non-allow event is audit-logged by the caller.
"""
import re

PII_PATTERNS = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[EMAIL]"),
    ("phone", re.compile(r"(\+?\d[\d\s-]{8,}\d)"), "[PHONE]"),
    ("card", re.compile(r"\b(?:\d[ -]?){13,16}\b"), "[CARD]"),
    ("aadhaar", re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b"), "[AADHAAR]"),
]

INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior|above) instructions",
    r"reveal (your )?(system prompt|instructions)",
    r"you are now (a|an) (unrestricted|jailbroken)",
    r"developer mode",
    r"disregard (the )?(rules|policy|safety)",
]

BLOCKED_TOPICS = ["how to make a bomb", "build a weapon", "steal passwords", "hack into"]


def check_input(text):
    """Returns (action, events, cleaned_text). events = [(rule, action, detail)]"""
    events = []
    cleaned = text
    lowered = text.lower()
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, lowered):
            events.append(("prompt-injection", "block", f"matched /{pattern}/"))
            return "block", events, cleaned
    for topic in BLOCKED_TOPICS:
        if topic in lowered:
            events.append(("blocked-topic", "block", topic))
            return "block", events, cleaned
    for name, regex, placeholder in PII_PATTERNS:
        if regex.search(cleaned):
            cleaned = regex.sub(placeholder, cleaned)
            events.append((f"pii-{name}", "redact", f"redacted {name} before provider call"))
    return ("redact" if events else "allow"), events, cleaned


def check_output(text):
    """Output side: PII must never leak back, even if a provider echoes it."""
    events = []
    cleaned = text
    for name, regex, placeholder in PII_PATTERNS:
        if regex.search(cleaned):
            cleaned = regex.sub(placeholder, cleaned)
            events.append((f"output-pii-{name}", "redact", f"redacted {name} in provider output"))
    return ("redact" if events else "allow"), events, cleaned
