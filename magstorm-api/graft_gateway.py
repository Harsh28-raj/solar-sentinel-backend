"""Runs the Graftcode Gateway next to this FastAPI app, behind the same URL.

Render's free web services expose one port ($PORT), and FastAPI owns it. So on
startup this module downloads the Graftcode Gateway (`gg`), starts it on an
internal port, and forwards Graftcode traffic to it:

    wss://<service>/ws      -> Graft calls from the frontend and other backends
    https://<service>/mcp   -> MCP tools for AI agents
    https://<service>/GV    -> Graftcode Vision (generated packages and docs)
    https://<service>/status

The REST API is unchanged. Nothing extra to deploy: a git push redeploys both.

Environment:
    GC_PROJECT_KEY   Project key from portal.graftcode.com. Read by `gg` directly;
                     never logged, never written to disk. Set it in the Render dashboard.
    GRAFT_ENABLED    "0" turns the Gateway off. Default: on when GC_PROJECT_KEY is set.
    GG_PATH          Use an existing `gg` binary instead of downloading one (local dev).
"""
import asyncio
import collections
import re
import os
import platform
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, WebSocket
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

GG_VERSION = "v1.5.2"  # pin: Gateway and generated packages are tested together
GG_URL = f"https://github.com/grft-dev/graftcode-gateway/releases/download/{GG_VERSION}/gg_linux_amd64.tar.gz"
GG_DIR = Path(os.environ.get("GG_DIR", "/tmp/graftcode")) / GG_VERSION
GATEWAY_NAME = os.environ.get("GG_GATEWAY_NAME", "solar-sentinel-magstorm")
WS_PORT = int(os.environ.get("GG_INTERNAL_PORT", "8090"))
HTTP_PORT = WS_PORT + 1
MODULE_DIR = Path(__file__).resolve().parent / "graft_module"
UPSTREAM = f"127.0.0.1:{WS_PORT}"

# Hop-by-hop headers, plus CORS (FastAPI's own CORS middleware answers for us).
_DROP_REQUEST = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length"}
_DROP_RESPONSE = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding"}

state = {"status": "disabled", "detail": None, "started_at": None}
_recent = collections.deque(maxlen=60)  # last Gateway log lines, shown on /graftcode
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_TOKEN = re.compile(r"eyJ[\w-]+(\.[\w-]+)*")


def _redact(line):
    """Strip colour codes and anything that could be the project key."""
    line = _ANSI.sub("", line).rstrip()
    key = os.environ.get("GC_PROJECT_KEY")
    if key:
        line = line.replace(key, "[GC_PROJECT_KEY]")
    return _TOKEN.sub("[token]", line)


def _log(message):
    print(f"[graftcode] {message}", flush=True)


def enabled():
    flag = os.environ.get("GRAFT_ENABLED")
    if flag is not None:
        return flag.strip() not in ("0", "false", "no", "")
    return bool(os.environ.get("GC_PROJECT_KEY"))


def _binary():
    if os.environ.get("GG_PATH"):
        return Path(os.environ["GG_PATH"])
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "AMD64"):
        raise RuntimeError("automatic download is for Linux x86_64 only; set GG_PATH")
    gg = GG_DIR / "bin" / "gg"
    if gg.exists():
        return gg
    GG_DIR.mkdir(parents=True, exist_ok=True)
    archive = GG_DIR / "gg.tar.gz"
    _log(f"downloading Gateway {GG_VERSION}")
    with httpx.stream("GET", GG_URL, follow_redirects=True, timeout=120.0) as r:
        r.raise_for_status()
        with open(archive, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    with tarfile.open(archive) as tar:
        tar.extractall(GG_DIR, filter="data")
    archive.unlink()
    gg.chmod(0o755)
    return gg


def _command(gg):
    return [
        str(gg),
        "--runtime", "python",
        "--modules", str(MODULE_DIR),
        "--port", str(WS_PORT),
        "--httpPort", str(HTTP_PORT),
        "--gatewayName", GATEWAY_NAME,
        "--corsAllowedOrigins", "*",
        "--verbosity", "info",
    ]


def _run_forever():
    """Start `gg` and restart it if it exits, with backoff."""
    env = dict(os.environ)
    # Let the Gateway's Python runtime find this service's interpreter and packages.
    env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + env.get("PATH", "")
    # gg embeds the *system* Python (3.11 on Render), not this venv's 3.12, so the
    # module uses the standard library only; it just needs rules.py and replay.py.
    env["PYTHONPATH"] = str(MODULE_DIR.parent)
    _log(f"service Python {platform.python_version()} at {sys.executable}")
    env.setdefault("PYTHONUNBUFFERED", "1")
    delay = 5
    while True:
        try:
            state["status"], state["detail"] = "starting", None
            gg = _binary()
            _log(f"starting Gateway on internal port {WS_PORT} (module: {MODULE_DIR.name})")
            proc = subprocess.Popen(
                _command(gg), env=env, cwd=str(MODULE_DIR.parent),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            )
            state["status"], state["started_at"] = "running", time.time()
            for line in proc.stdout:
                line = _redact(line)
                _recent.append(line)
                print(f"[gg] {line}", flush=True)
            code = proc.wait()
            state["status"], state["detail"] = "exited", f"exit code {code}"
            _log(f"Gateway exited with code {code}; restarting in {delay}s")
        except Exception as e:  # keep the REST API alive whatever happens here
            state["status"], state["detail"] = "error", str(e)
            _log(f"Gateway failed: {e}; retrying in {delay}s")
        time.sleep(delay)
        delay = min(delay * 2, 300)


async def _proxy_http(request: Request, client: httpx.AsyncClient, port: int = WS_PORT):
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROP_REQUEST}
    url = httpx.URL(f"http://127.0.0.1:{port}{request.url.path}", query=request.url.query.encode())
    try:
        upstream = await client.send(
            client.build_request(request.method, url, headers=headers, content=await request.body()),
            stream=True,
        )
    except httpx.HTTPError:
        return Response(
            content=f'{{"error":"Graftcode Gateway is {state["status"]}"}}',
            status_code=503, media_type="application/json",
        )
    response_headers = {
        k: v for k, v in upstream.headers.items()
        if k.lower() not in _DROP_RESPONSE and not k.lower().startswith("access-control-")
    }
    return StreamingResponse(
        upstream.aiter_raw(), status_code=upstream.status_code, headers=response_headers,
        background=BackgroundTask(upstream.aclose),
    )


async def _proxy_ws(websocket: WebSocket):
    import websockets  # imported here so the REST API still starts if it is missing

    protocols = websocket.scope.get("subprotocols") or None
    query = websocket.url.query
    target = f"ws://{UPSTREAM}/ws" + (f"?{query}" if query else "")
    try:
        upstream = await websockets.connect(target, subprotocols=protocols, max_size=None, open_timeout=10)
    except Exception as e:
        _log(f"websocket upstream unavailable: {e}")
        await websocket.close(code=1013)  # try again later
        return
    await websocket.accept(subprotocol=upstream.subprotocol)

    async def client_to_gateway():
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes") is not None:
                await upstream.send(message["bytes"])
            elif message.get("text") is not None:
                await upstream.send(message["text"])

    async def gateway_to_client():
        async for message in upstream:
            if isinstance(message, bytes):
                await websocket.send_bytes(message)
            else:
                await websocket.send_text(message)

    tasks = [asyncio.create_task(client_to_gateway()), asyncio.create_task(gateway_to_client())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)  # collect disconnect errors quietly
        await upstream.close()
        try:
            await websocket.close()
        except Exception:
            pass  # the other side already closed


def attach(app: FastAPI):
    """Add the Graftcode routes to the app and start the Gateway on startup."""
    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None))
    methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"]

    async def forward(request: Request):
        return await _proxy_http(request, client)

    async def forward_vision(request: Request):
        return await _proxy_http(request, client, HTTP_PORT)  # Vision has its own port

    for path in ("/mcp", "/mcp/{rest:path}", "/status"):
        app.add_api_route(path, forward, methods=methods, include_in_schema=False)
    for path in ("/GV", "/GV/{rest:path}"):
        app.add_api_route(path, forward_vision, methods=methods, include_in_schema=False)

    @app.get("/graftcode/probe", include_in_schema=False)
    async def probe():
        """Which paths answer on the Gateway's internal ports (status, type, first bytes)."""
        found = {}
        for port in (WS_PORT, HTTP_PORT):
            for path in ("/", "/GV", "/GV/", "/status", "/vision", "/index.html", "/api", "/ugm", "/GV/api/ugm"):
                try:
                    r = await client.get(f"http://127.0.0.1:{port}{path}", timeout=5.0)
                    found[f"{port}{path}"] = [r.status_code, r.headers.get("content-type"), r.text[:160]]
                except httpx.HTTPError as e:
                    found[f"{port}{path}"] = repr(e)[:80]
        return found

    @app.websocket("/ws")
    async def graft_ws(websocket: WebSocket):
        await _proxy_ws(websocket)

    @app.get("/graftcode", tags=["graftcode"])
    async def graftcode_info():
        """Gateway state, for debugging and the README."""
        return {
            "gateway": state["status"],
            "detail": state["detail"],
            "recent_log": list(_recent),
            "version": GG_VERSION,
            "gateway_name": GATEWAY_NAME,
            "module": "space-weather",
            "endpoints": {"graft_websocket": "/ws", "mcp": "/mcp", "vision": "/GV", "status": "/status"},
        }

    @app.on_event("startup")
    async def start_gateway():
        if not enabled():
            _log("disabled (set GC_PROJECT_KEY or GRAFT_ENABLED=1 to enable)")
            return
        threading.Thread(target=_run_forever, name="graftcode-gateway", daemon=True).start()

    @app.on_event("shutdown")
    async def close_client():
        await client.aclose()
