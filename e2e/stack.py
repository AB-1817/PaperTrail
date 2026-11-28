"""Start a throwaway PaperTrail and run the browser tests against it.

    python e2e/stack.py            (run with the backend's Python environment)

Real: PostgreSQL, Qdrant, Supabase Auth (GoTrue), the API, the indexing worker, the
built frontend, and the search and inference models (the smaller reranker and the
quantized inference model, to keep the run short).
Stand-ins, served by `Gateway`: the language model and file storage. The language
model stand-in copies sentences from the passages it is given, so the run shows that
answers are checked and displayed, not that a model writes good ones.

Needs Docker, Node.js, `pip install -r backend/requirements-dev.txt` and the Playwright
browser (`npx playwright install chromium`). The frontend is built from a temporary
copy, and no `.env` file is read. Logs and failed-test traces are written to
E2E_LOG_DIR, or a temporary directory.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import jwt
from testcontainers.core.container import DockerContainer
from testcontainers.postgres import PostgresContainer

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
FIXTURE = ROOT / "e2e" / "fixtures" / "papers.json"
GOTRUE_IMAGE = "public.ecr.aws/supabase/gotrue:v2.198.0"
JWT_SECRET = secrets.token_hex(32)

# What a Supabase project provides before its migrations run.
BEFORE_AUTH = """
create role anon nologin;
create role authenticated nologin;
create role service_role nologin bypassrls;
create role supabase_auth_admin login createrole password 'auth';
create schema auth authorization supabase_auth_admin;
alter role supabase_auth_admin set search_path = auth;
create schema storage;
create table storage.buckets (
  id text primary key, name text not null, public boolean not null default false,
  file_size_limit bigint, allowed_mime_types text[]
);
grant usage on schema public to anon, authenticated, service_role, supabase_auth_admin;
alter default privileges in schema public
  grant all on tables to anon, authenticated, service_role;
"""
AFTER_AUTH = "grant usage on schema auth to anon, authenticated, service_role;"


def say(message: str) -> None:
    sys.stdout.write(f"[e2e] {message}\n")
    sys.stdout.flush()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for(url: str, timeout: float = 300, alive: Callable[[], bool] | None = None) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if httpx.get(url, timeout=5).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        if alive is not None and not alive():
            raise RuntimeError(f"the process serving {url} stopped")
        if time.monotonic() > deadline:
            raise RuntimeError(f"not ready after {timeout:.0f} s: {url}")
        time.sleep(1)


def api_key(role: str) -> str:
    now = int(time.time())
    claims = {"role": role, "iss": "supabase", "iat": now, "exp": now + 86400}
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256")


def scripted_completion(prompt: str) -> str:
    """Up to three claims copied from the evidence, and one with no source."""
    blocks = re.findall(
        r"\[CITATION:([^\]]+)\][^\n]*\n(.*?)\n\[/CITATION\]", prompt, re.DOTALL
    )
    lines = []
    for block_id, body in blocks[:3]:
        text = " ".join(body.split()).replace('"', "")
        sentence = re.split(r"(?<=[.!?]) ", text)[0].rstrip(".!?")
        quote = " ".join(sentence.split()[:10])
        lines.append(f'{" ".join(sentence.split()[:60])} [CITATION:{block_id} | "{quote}"].')
    lines.append("The stand-in model adds this sentence without any source.")
    return "\n".join(lines)


class GatewayServer(ThreadingHTTPServer):
    def handle_error(self, request: Any, client_address: Any) -> None:
        # A browser that leaves a page drops its requests; that is not worth a traceback.
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)


class Gateway(BaseHTTPRequestHandler):
    """The Supabase URL of this run: forwards sign-in, stands in for storage and the model."""

    auth_url = ""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _reply(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        origin = self.headers.get("Origin", "*")
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header(
            "Access-Control-Allow-Headers",
            self.headers.get("Access-Control-Request-Headers", "authorization, content-type"),
        )
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.path.startswith("/auth/v1/"):
            forwarded = {
                k: v
                for k, v in self.headers.items()
                if k.lower() not in {"host", "content-length", "connection", "accept-encoding"}
            }
            response = httpx.request(
                self.command,
                self.auth_url + self.path.removeprefix("/auth/v1"),
                headers=forwarded,
                content=body,
                timeout=30,
            )
            kept = {
                k: v
                for k, v in response.headers.items()
                if k.lower() in {"content-type", "x-supabase-api-version"}
            }
            self._reply(response.status_code, response.content, kept)
        elif self.path.startswith("/storage/v1/"):
            self._reply(200, b"{}", {"Content-Type": "application/json"})
        elif self.path == "/llm/v1/chat/completions":
            prompt = json.loads(body)["messages"][-1]["content"]
            reply = {
                "choices": [
                    {"message": {"content": scripted_completion(prompt)}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            }
            self._reply(200, json.dumps(reply).encode(), {"Content-Type": "application/json"})
        else:
            self._reply(404, b"not found")

    def do_OPTIONS(self) -> None:
        self._reply(204, b"")

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle


async def execute(url: str, *statements: str) -> None:
    connection = await asyncpg.connect(url)
    try:
        for statement in statements:
            await connection.execute(statement)
    finally:
        await connection.close()


async def wait_indexed(url: str, worker: subprocess.Popen[bytes]) -> int:
    connection = await asyncpg.connect(url)
    try:
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            if worker.poll() is not None:
                raise RuntimeError("the indexing worker stopped")
            row = await connection.fetchrow(
                "select count(*) filter (where status <> 'done') as waiting, count(*) as total "
                "from qdrant_indexing_queue"
            )
            if row["total"] and not row["waiting"]:
                return int(row["total"])
            await asyncio.sleep(2)
        raise RuntimeError("indexing did not finish")
    finally:
        await connection.close()


class Processes:
    def __init__(self, logs: Path) -> None:
        self.logs = logs
        self.running: list[subprocess.Popen[bytes]] = []

    def start(
        self, name: str, command: list[str], env: dict[str, str], cwd: Path
    ) -> subprocess.Popen[bytes]:
        log = (self.logs / f"{name}.log").open("wb")
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
        )
        self.running.append(process)
        return process

    def stop(self) -> None:
        for process in self.running:
            if process.poll() is not None:
                continue
            if os.name == "nt":
                # The tree: npm and npx start child processes.
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                    capture_output=True,
                    check=False,
                )
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def copy_frontend(target: Path) -> Path:
    """The frontend sources without build output, packages or local settings.

    Building a copy leaves the developer's `.next` and `.env.local` alone.
    """
    skip = shutil.ignore_patterns(
        "node_modules", ".next", ".env*", "test-results", "playwright-report", "*.tsbuildinfo"
    )
    shutil.copytree(FRONTEND, target / "frontend", ignore=skip)
    shutil.copytree(ROOT / "e2e" / "fixtures", target / "e2e" / "fixtures")
    return target / "frontend"


def executable(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} is not installed")
    return found


def main() -> int:
    logs = Path(os.environ.get("E2E_LOG_DIR") or tempfile.mkdtemp(prefix="papertrail-e2e-"))
    logs.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="papertrail-e2e-run-")) / "run"
    work.mkdir()
    say(f"logs: {logs}")
    gateway_port, api_port, web_port = free_port(), free_port(), free_port()
    gateway_url = f"http://127.0.0.1:{gateway_port}"
    api_url = f"http://127.0.0.1:{api_port}"
    web_url = f"http://localhost:{web_port}"

    postgres = PostgresContainer(
        "postgres:17-alpine",
        username="postgres",
        password="postgres",
        dbname="postgres",
        driver=None,
    )
    qdrant = DockerContainer("qdrant/qdrant:v1.12.6").with_exposed_ports(6333)
    processes = Processes(logs)
    with postgres, qdrant:
        db_port = postgres.get_exposed_port(5432)
        database = f"postgresql://postgres:postgres@127.0.0.1:{db_port}/postgres"
        qdrant_url = f"http://127.0.0.1:{qdrant.get_exposed_port(6333)}"
        asyncio.run(execute(database, BEFORE_AUTH))

        auth = DockerContainer(GOTRUE_IMAGE).with_exposed_ports(9999)
        auth.with_kwargs(extra_hosts={"host.docker.internal": "host-gateway"})
        for key, value in {
            "GOTRUE_API_HOST": "0.0.0.0",  # noqa: S104 (inside the container)
            "PORT": "9999",
            # The default of 10 s is exceeded by password hashing on a busy machine.
            "GOTRUE_API_MAX_REQUEST_DURATION": "60s",
            "API_EXTERNAL_URL": f"{gateway_url}/auth/v1",
            "GOTRUE_SITE_URL": web_url,
            "GOTRUE_DB_DRIVER": "postgres",
            "DB_NAMESPACE": "auth",
            "GOTRUE_DB_DATABASE_URL": (
                f"postgres://supabase_auth_admin:auth@host.docker.internal:{db_port}/postgres"
            ),
            "GOTRUE_JWT_SECRET": JWT_SECRET,
            "GOTRUE_JWT_AUD": "authenticated",
            "GOTRUE_JWT_DEFAULT_GROUP_NAME": "authenticated",
            "GOTRUE_JWT_ADMIN_ROLES": "service_role",
            "GOTRUE_JWT_EXP": "3600",
            "GOTRUE_JWT_ISSUER": f"{gateway_url}/auth/v1",
            "GOTRUE_DISABLE_SIGNUP": "false",
            "GOTRUE_EXTERNAL_EMAIL_ENABLED": "true",
            "GOTRUE_MAILER_AUTOCONFIRM": "true",
        }.items():
            auth.with_env(key, value)

        with auth:
            Gateway.auth_url = f"http://127.0.0.1:{auth.get_exposed_port(9999)}"
            wait_for(f"{Gateway.auth_url}/health", timeout=120)
            migrations = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
            asyncio.run(
                execute(database, AFTER_AUTH, *[m.read_text("utf-8") for m in migrations])
            )
            say(f"database ready: {len(migrations)} migrations; sign-in server healthy")
            server = GatewayServer(("127.0.0.1", gateway_port), Gateway)
            threading.Thread(target=server.serve_forever, daemon=True).start()

            anon, service = api_key("anon"), api_key("service_role")
            backend_env = {
                **os.environ,
                "PYTHONPATH": str(BACKEND),
                "PYTHONUNBUFFERED": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONIOENCODING": "utf-8",
                "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
                "ENVIRONMENT": "development",
                "DATABASE_URL": database.replace("postgresql://", "postgresql+asyncpg://"),
                "QDRANT_URL": qdrant_url,
                "QDRANT_API_KEY": "",
                # No Redis in this run: limits and caches stay in the process.
                "REDIS_URL": "redis://127.0.0.1:1",
                "SUPABASE_URL": gateway_url,
                "SUPABASE_ANON_KEY": anon,
                "SUPABASE_SERVICE_ROLE_KEY": service,
                "SUPABASE_JWT_SECRET": JWT_SECRET,
                "SUPABASE_JWT_ISSUER": f"{gateway_url}/auth/v1",
                "ALLOWED_ORIGINS": web_url,
                "PAPERTRAIL_LLM_PROVIDER": "openai_compat",
                "OPENAI_BASE_URL": f"{gateway_url}/llm/v1",
                "OPENAI_API_KEY": "stand-in",
                "OPENAI_MODEL": "stand-in",
                "EMBEDDING_BACKEND": "fastembed",
                "RERANKER_MODEL": "Xenova/ms-marco-MiniLM-L-6-v2",
                "NLI_ONNX_FILE": "onnx/model_quint8_avx2.onnx",
                "RAG_CANDIDATES": "20",
                "HARVEST_ENABLED": "false",
                "RATE_LIMIT": "2000/minute",
                "RUN_WORKER_IN_API": "false",
                "UNPAYWALL_EMAIL": "",
                "CROSSREF_EMAIL": "",
            }
            try:
                # `work` holds no .env, so no developer settings are picked up.
                subprocess.run(
                    [sys.executable, str(ROOT / "e2e" / "seed.py"), str(FIXTURE)],
                    cwd=work,
                    env=backend_env,
                    check=True,
                )
                worker = processes.start(
                    "worker",
                    [sys.executable, "-m", "app.outbox.run_worker"],
                    backend_env,
                    work,
                )
                indexed = asyncio.run(wait_indexed(database, worker))
                say(f"indexed {indexed} queued papers")
                api = processes.start(
                    "api",
                    [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(api_port)],
                    backend_env,
                    work,
                )
                wait_for(f"{api_url}/api/v1/health/live", alive=lambda: api.poll() is None)

                admin = {"email": "admin@example.org", "password": secrets.token_urlsafe(16)}
                created = httpx.post(
                    f"{gateway_url}/auth/v1/admin/users",
                    json={**admin, "email_confirm": True, "app_metadata": {"role": "admin"}},
                    headers={"Authorization": f"Bearer {service}", "apikey": service},
                    timeout=30,
                )
                created.raise_for_status()

                web_env = {
                    **os.environ,
                    "NEXT_PUBLIC_SUPABASE_URL": gateway_url,
                    "NEXT_PUBLIC_SUPABASE_ANON_KEY": anon,
                    "NEXT_PUBLIC_API_URL": api_url,
                    "NEXT_TELEMETRY_DISABLED": "1",
                }
                say("installing and building a copy of the frontend")
                site = copy_frontend(work.parent)
                with (logs / "build.log").open("wb") as build_log:
                    for command in (["ci", "--no-audit", "--no-fund"], ["run", "build"]):
                        subprocess.run(
                            [executable("npm"), *command],
                            cwd=site,
                            env=web_env,
                            stdout=build_log,
                            stderr=subprocess.STDOUT,
                            check=True,
                        )
                web = processes.start(
                    "web",
                    [executable("npx"), "next", "start", "-p", str(web_port)],
                    web_env,
                    site,
                )
                wait_for(web_url, alive=lambda: web.poll() is None)
                say("running the browser tests")
                result = subprocess.run(
                    [
                        executable("npx"),
                        "playwright",
                        "test",
                        f"--output={logs / 'traces'}",
                        *sys.argv[1:],
                    ],
                    cwd=site,
                    env={
                        **web_env,
                        "E2E_BASE_URL": web_url,
                        "E2E_API_URL": api_url,
                        "E2E_AUTH_URL": f"{gateway_url}/auth/v1",
                        "E2E_ANON_KEY": anon,
                        "E2E_ADMIN_EMAIL": admin["email"],
                        "E2E_ADMIN_PASSWORD": admin["password"],
                    },
                    check=False,
                )
                say(f"browser tests exit code {result.returncode}")
                return result.returncode
            finally:
                processes.stop()
                server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
