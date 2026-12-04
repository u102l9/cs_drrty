"""快对 AI 端口反代 · 本机 / 局域网 · API Key 鉴权 · OpenAI 兼容。

启动：
    python -m kdproxy.server --host 0.0.0.0 --port 8787 --key my-secret
然后任意 OpenAI 兼容客户端填：
    Base URL = http://<本机IP>:8787/v1    Key = my-secret
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, upstream

app = FastAPI(title="Kuaidui AI Proxy", version="1.0")

_STATIC = Path(__file__).resolve().parent / "static"
if getattr(sys, "frozen", False):
    _p = Path(sys.executable).parent / "static"
    if _p.exists():
        _STATIC = _p


# ---------------------------------------------------------------- 鉴权
def _check_key(req: Request) -> bool:
    keys = config.get().get("api_keys") or []
    if not keys:
        return True
    auth = req.headers.get("authorization", "")
    got = ""
    if auth.lower().startswith("bearer "):
        got = auth[7:].strip()
    got = got or req.headers.get("x-api-key", "") or req.query_params.get("api_key", "")
    return got in keys


def guard(req: Request):
    if not _check_key(req):
        return JSONResponse({"error": {"message": "Invalid API key", "type": "auth_error"}},
                            status_code=401)
    return None


# ---------------------------------------------------------------- 基础
@app.get("/health")
def health():
    c = config.get()
    return {"ok": True, "host": c["host"], "port": c["port"],
            "mode": c["mode"], "think": c["think_enabled"], "time": int(time.time())}


@app.get("/v1/models")
def models(req: Request):
    if (r := guard(req)):
        return r
    now = int(time.time())
    return {"object": "list", "data": [
        {"id": "kuaidui-deepseek", "object": "model", "created": now,
         "owned_by": "kuaidui", "description": "快对 AI 通用对话"},
        {"id": "kuaidui-deepseek-think", "object": "model", "created": now,
         "owned_by": "kuaidui", "description": "快对 AI 深度思考（返回 reasoning_content）"},
    ]}


@app.get("/api/runtime")
def get_runtime(req: Request):
    if (r := guard(req)):
        return r
    return config.public_view()


@app.post("/api/runtime")
async def set_runtime(req: Request):
    """热更新登录态 / 行为配置，不重启进程。"""
    if (r := guard(req)):
        return r
    try:
        patch = await req.json()
    except Exception:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    cfg = config.update(patch)
    return {"ok": True, "config": config.public_view()}


@app.post("/api/login")
async def api_login(req: Request):
    """实验：账号密码登录（见 README 的限制说明）。"""
    if (r := guard(req)):
        return r
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    phone = str(body.get("phone") or config.get().get("login_phone") or "")
    pwd = str(body.get("password") or config.get().get("login_password") or "")
    if not phone or not pwd:
        return JSONResponse({"error": "need phone & password"}, status_code=400)
    try:
        return await upstream.login(phone, pwd)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=502)


# ---------------------------------------------------------------- 原生接口
@app.post("/kdchat/create")
async def kd_create(req: Request):
    if (r := guard(req)):
        return r
    async with httpx.AsyncClient(timeout=30) as c:
        sid = await upstream.create_session(c)
    return {"sessionId": sid}


@app.get("/kdchat/ask")
async def kd_ask(req: Request, q: str, sessionId: str = ""):
    """原生 SSE（已把上游行协议转成标准 data: 帧）。"""
    if (r := guard(req)):
        return r

    async def gen() -> AsyncIterator[bytes]:
        sid = sessionId
        async with httpx.AsyncClient() as client:
            if not sid:
                try:
                    sid = await upstream.create_session(client)
                except Exception as e:
                    yield f"event: error\ndata: {json.dumps({'error': str(e)})}\n\n".encode()
                    return
            async for ev in upstream.stream_ask(client, q, sid):
                frame = f"event: {ev.event}\n"
                if ev.seq:
                    frame += f"id: {ev.seq}\n"
                frame += f"data: {ev.payload or '{}'}\n\n"
                yield frame.encode("utf-8")

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- OpenAI 兼容
def _last_user_text(messages: list) -> str:
    for m in reversed(messages or []):
        if m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return "".join(x.get("text", "") for x in c if isinstance(x, dict))
    return ""


def _chunk(cid: str, model: str, delta: dict, finish=None) -> str:
    d = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()),
         "model": model,
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return "data: " + json.dumps(d, ensure_ascii=False) + "\n\n"


def _patch_think(model: str, body: dict) -> dict:
    """允许单次请求覆盖深度思考开关，不写回全局配置。"""
    cfg = dict(config.get())
    if "think" in model.lower() or body.get("think") is True:
        cfg["think_enabled"] = True
    elif body.get("think") is False:
        cfg["think_enabled"] = False
    if body.get("search") is True:
        cfg["search_enabled"] = True
    return cfg


@app.post("/v1/chat/completions")
async def chat_completions(req: Request):
    if (r := guard(req)):
        return r
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"error": {"message": "invalid json"}}, status_code=400)

    model = body.get("model") or "kuaidui-deepseek"
    messages = body.get("messages") or []
    content = _last_user_text(messages)
    if not content:
        return JSONResponse({"error": {"message": "no user message"}}, status_code=400)
    cfg = _patch_think(model, body)
    want_stream = bool(body.get("stream"))
    cid = "chatcmpl-" + uuid.uuid4().hex[:24]

    async def collect() -> AsyncIterator[upstream.SSEEvent]:
        async with httpx.AsyncClient() as client:
            sid = str(body.get("session_id") or "")
            if not sid:
                sid = await upstream.create_session(client, cfg)
            async for ev in upstream.stream_ask(client, content, sid, cfg):
                yield ev

    if not want_stream:
        text, reasoning, meta = [], [], {}
        async for ev in collect():
            if ev.event == "response":
                try:
                    meta = json.loads(ev.payload)
                except Exception:
                    pass
            elif ev.event == "msg":
                m = upstream.parse_msg(ev.payload)
                text.append(m.text)
                reasoning.append(m.reasoning)
            elif ev.event == "error":
                return JSONResponse({"error": {"message": ev.payload}}, status_code=502)
        msg = {"role": "assistant", "content": "".join(text)}
        if "".join(reasoning):
            msg["reasoning_content"] = "".join(reasoning)
        return {
            "id": cid, "object": "chat.completion", "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": len(content), "completion_tokens": len("".join(text)),
                      "total_tokens": len(content) + len("".join(text))},
            "kuaidui_meta": meta,
        }

    async def sse() -> AsyncIterator[bytes]:
        yield (_chunk(cid, model, {"role": "assistant", "content": ""})).encode()
        async for ev in collect():
            if ev.event == "msg":
                m = upstream.parse_msg(ev.payload)
                if m.reasoning:
                    yield (_chunk(cid, model, {"reasoning_content": m.reasoning,
                                               "reasoning": m.reasoning})).encode()
                if m.text:
                    yield (_chunk(cid, model, {"content": m.text})).encode()
            elif ev.event == "response":
                continue
            elif ev.event == "error":
                yield (_chunk(cid, model, {}, "error")).encode()
                yield b"data: " + json.dumps({"error": ev.payload}).encode() + b"\n\n"
                yield b"data: [DONE]\n\n"
                return
            elif ev.event == "close":
                break
        yield (_chunk(cid, model, {}, "stop")).encode()
        yield b"data: [DONE]\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- 做题台
@app.get("/", response_class=HTMLResponse)
def index():
    f = _STATIC / "index.html"
    if f.exists():
        return HTMLResponse(f.read_text("utf-8"))
    return HTMLResponse("<h3>static/index.html 缺失</h3>")


if _STATIC.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


def main() -> None:
    cfg = config.load()
    ap = argparse.ArgumentParser(description="快对 AI 端口反代")
    ap.add_argument("--host", default=os.environ.get("KDPROXY_HOST") or cfg["host"])
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("KDPROXY_PORT") or cfg["port"]))
    ap.add_argument("--key", default=os.environ.get("KDPROXY_KEY") or "",
                    help="覆盖 API Key（也可用 runtime.json 的 api_keys 数组配多个）")
    ap.add_argument("--config", default="", help="指定 runtime.json 路径")
    a = ap.parse_args()
    if a.config:
        os.environ["KDPROXY_CONFIG"] = a.config
        cfg = config.load()
    if a.key:
        cfg["api_keys"] = [a.key]
    cfg["host"], cfg["port"] = a.host, a.port

    keys = cfg.get("api_keys") or []
    print("=" * 62)
    print("  快对 AI 端口反代  ·  本机 / 局域网")
    print(f"  监听     : http://{a.host}:{a.port}")
    print(f"  做题台   : http://127.0.0.1:{a.port}/")
    print(f"  OpenAI   : http://<本机IP>:{a.port}/v1")
    print(f"  API Key  : {', '.join(keys) if keys else '(未设置，任何人可访问)'}")
    print(f"  深度思考 : {'开' if cfg['think_enabled'] else '关'}   模式: {cfg['mode']}")
    if "change-me" in " ".join(keys):
        print("  ⚠ 请修改 runtime.json 里的 api_keys（当前是示例值）")
    print("=" * 62)
    uvicorn.run(app, host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    main()
