import os
os.environ.setdefault("TOMATO_DB", "/tmp/tomato.db")  # serverless fs is read-only except /tmp
from app.main import app  # noqa: E402,F401
