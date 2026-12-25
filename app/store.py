"""SQLite persistence. One file, zero setup; seed data regenerates on boot
so an ephemeral host (Render/Vercel free tier wipes local files) still demos."""
import json
import os
import sqlite3
import threading
import time

DB_PATH = os.environ.get("TOMATO_DB", os.path.join(os.path.dirname(__file__), "..", "tomato.db"))
try:  # serverless filesystems are read-only except /tmp
    with open(DB_PATH, "a"):
        pass
except OSError:
    DB_PATH = "/tmp/tomato.db"
_lock = threading.Lock()


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _lock, connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS api_keys(
              key TEXT PRIMARY KEY, team TEXT, budget_usd REAL, spent_usd REAL DEFAULT 0,
              tokens INTEGER DEFAULT 0, requests INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS traces(
              id TEXT PRIMARY KEY, created REAL, team TEXT, model TEXT, provider TEXT,
              status TEXT, latency_ms REAL, cost_usd REAL, cache_hit INTEGER, spans TEXT, preview TEXT);
            CREATE TABLE IF NOT EXISTS guardrail_events(
              id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, trace_id TEXT,
              rule TEXT, action TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS prompts(
              name TEXT, version INTEGER, template TEXT, status TEXT, created REAL,
              PRIMARY KEY(name, version));
            CREATE TABLE IF NOT EXISTS eval_runs(
              id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, total INTEGER,
              passed INTEGER, report TEXT);
            CREATE TABLE IF NOT EXISTS cache_entries(
              id INTEGER PRIMARY KEY AUTOINCREMENT, embedding TEXT, response TEXT,
              model TEXT, expires REAL, hits INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS orders(
              id TEXT PRIMARY KEY, customer TEXT, item TEXT, amount_usd REAL,
              status TEXT, days_since_delivery INTEGER);
            """
        )
        seed(conn)


def seed(conn):
    keys = [
        ("demo-key-alpha", "alpha", 5.00),
        ("demo-key-beta", "beta", 0.02),   # tiny budget: demos soft/hard limits fast
        ("demo-key-refunds", "refunds", 2.00),
    ]
    for key, team, budget in keys:
        conn.execute("INSERT OR IGNORE INTO api_keys(key,team,budget_usd) VALUES(?,?,?)", (key, team, budget))
    if not conn.execute("SELECT 1 FROM prompts WHERE name='refund-agent'").fetchone():
        conn.executemany(
            "INSERT INTO prompts VALUES(?,?,?,?,?)",
            [
                ("refund-agent", 1, "You are a refund assistant. Order {order_id}: {order_summary}. Policy: {policy}. Reply in one friendly sentence.", "archived", time.time()),
                ("refund-agent", 2, "You are Tomato's refund assistant. Order {order_id} ({order_summary}). Policy decision: {policy}. Explain the outcome clearly, mention the amount if refunded, never promise what policy does not allow.", "active", time.time()),
                ("support-greeting", 1, "Greet {name} and ask how Tomato support can help today.", "active", time.time()),
            ],
        )
    orders = [
        ("ORD-1001", "Asha", "Wireless earbuds", 79.0, "delivered", 5),
        ("ORD-1002", "Rohan", "Laptop stand", 45.0, "delivered", 45),
        ("ORD-1003", "Meera", "Mechanical keyboard", 129.0, "shipped", 0),
        ("ORD-1004", "Kabir", "USB-C hub", 59.0, "delivered", 12),
    ]
    conn.executemany("INSERT OR IGNORE INTO orders VALUES(?,?,?,?,?,?)", orders)


def query(sql, params=()):
    with _lock, connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def execute(sql, params=()):
    with _lock, connect() as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid
