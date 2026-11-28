"""Run the backend against the local Supabase, for trying PaperTrail on this machine.

    backend\\.venv\\Scripts\\python.exe scripts\\run_local.py          (Windows)
    backend/.venv/bin/python scripts/run_local.py                    (Linux, macOS)

Then start the website in another terminal: `cd frontend && npm run dev`.

The settings below apply to this process only: `.env` is not changed and the online
database is not used. The local Supabase keys are read from its running containers and are
not stored. The language model and its key still come from `.env`, so asking a question or
writing a review section calls that provider.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
PROJECT = "papertrail"  # `project_id` in supabase/config.toml
PORT = os.environ.get("LOCAL_API_PORT", "8001")


def container_settings(service: str) -> dict[str, str]:
    name = f"supabase_{service}_{PROJECT}"
    result = subprocess.run(  # noqa: S603
        ["docker", "inspect", "--format", "{{json .Config.Env}}", name],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        sys.exit(f"The container {name} was not found. Is the local Supabase running?")
    return dict(item.split("=", 1) for item in json.loads(result.stdout))


def local_settings() -> dict[str, str]:
    storage, auth = container_settings("storage"), container_settings("auth")
    return {
        "ENVIRONMENT": "development",
        "DATABASE_URL": "postgresql+asyncpg://postgres:postgres@127.0.0.1:54322/postgres",
        "SUPABASE_URL": "http://127.0.0.1:54321",
        "SUPABASE_ANON_KEY": storage["ANON_KEY"],
        "SUPABASE_SERVICE_ROLE_KEY": storage["SERVICE_KEY"],
        "SUPABASE_JWT_SECRET": auth["GOTRUE_JWT_SECRET"],
        "SUPABASE_JWT_ISSUER": auth["GOTRUE_JWT_ISSUER"],
        "QDRANT_URL": "http://127.0.0.1:6333",
        "QDRANT_API_KEY": "",
        # Separate collections, so the online library's index is left alone.
        "QDRANT_COLLECTION_PREFIX": "local_",
        "REDIS_URL": "redis://127.0.0.1:6379",
        "EMBEDDING_BACKEND": "fastembed",
        # The faster reranker, and fewer passages per question, for a laptop CPU.
        "RERANKER_MODEL": "Xenova/ms-marco-MiniLM-L-6-v2",
        "RAG_CANDIDATES": "20",
        "RUN_WORKER_IN_API": "true",
        "HARVEST_ENABLED": "false",
        "CROSSREF_EMAIL": "",
        "UNPAYWALL_EMAIL": "",
        "ALLOWED_ORIGINS": "http://localhost:3000,http://127.0.0.1:3000",
    }


def main() -> int:
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", PORT]
    try:
        environment = {**os.environ, **local_settings()}
        return subprocess.call(command, cwd=BACKEND, env=environment)  # noqa: S603
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
