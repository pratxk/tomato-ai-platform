"""Semantic cache.

Embedding = hashed bag-of-words vector (128 dims). No API key, no model
download, deterministic — good enough to demo similarity behaviour and to
explain the trade-off vs a real embedding model (see README). Swap
embed() for a provider call in production; everything else stays.
"""
import hashlib
import json
import math
import re
import time

from . import store

DIMS = 128
SIMILARITY_THRESHOLD = 0.82
TTL_SECONDS = 3600


def embed(text):
    vector = [0.0] * DIMS
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        digest = hashlib.md5(word.encode()).digest()
        vector[digest[0] % DIMS] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


class SemanticCache:
    def __init__(self):
        self.hits = 0
        self.misses = 0

    def lookup(self, prompt, model):
        wanted = embed(prompt)
        rows = store.query(
            "SELECT * FROM cache_entries WHERE model=? AND expires>? ORDER BY id DESC LIMIT 200",
            (model, time.time()),
        )
        best, best_score = None, 0.0
        for row in rows:
            score = cosine(wanted, json.loads(row["embedding"]))
            if score > best_score:
                best, best_score = row, score
        if best and best_score >= SIMILARITY_THRESHOLD:
            self.hits += 1
            store.execute("UPDATE cache_entries SET hits=hits+1 WHERE id=?", (best["id"],))
            return json.loads(best["response"]), round(best_score, 3)
        self.misses += 1
        return None, round(best_score, 3)

    def save(self, prompt, model, response):
        store.execute(
            "INSERT INTO cache_entries(embedding,response,model,expires) VALUES(?,?,?,?)",
            (json.dumps(embed(prompt)), json.dumps(response), model, time.time() + TTL_SECONDS),
        )

    def stats(self):
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
            "entries": store.query("SELECT COUNT(*) AS n FROM cache_entries WHERE expires>?", (time.time(),))[0]["n"],
            "threshold": SIMILARITY_THRESHOLD,
            "ttl_seconds": TTL_SECONDS,
        }
