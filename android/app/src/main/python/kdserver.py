# -*- coding: utf-8 -*-
"""
快对 AI 端口反代服务 —— 纯标准库 ThreadingHTTPServer。

端口反代：默认监听 0.0.0.0:8787，本机与局域网均可访问。
API Key  ：Header `Authorization: Bearer <key>` / `X-API-Key` / query `?key=`
接口：
  GET  /health                     健康检查（免 key）
  GET  /                           内置做题台（免 key；页面内需填 key）
  GET  /v1/models                  模型列表
  POST /v1/session                 新建会话
  POST /v1/chat/completions        OpenAI 兼容（支持 stream / 深度思考）
  POST /v1/login                   账号密码登录，刷新 KDUSS
  POST /v1/runtime                 热更新登录态
  GET  /api/ask                    快对原始 SSE 透传（兼容老前端）
"""

import hashlib
import hmac
import json
import os
import threading
import time
import traceback
import urllib.parse
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import kdcore

CFG = {}
LOCK = threading.RLock()
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

# OpenAI 兼容客户端通常不会回传我们自定义的 session_id，但每次都会把完整
# messages 数组发过来。若每轮都新建快对会话，服务端就存不住 assistant 回复，
# 多轮上下文会丢。这里按「首条 user 消息 + 模型」缓存 sessionId，
# 让同一对话连续多轮复用同一个快对会话（与 App 行为一致）。
# 显式传 session_id 时优先使用客户端给的值，不走缓存。
SESSION_CACHE = OrderedDict()          # key -> (sid, expire_at)
SESSION_LOCK = threading.RLock()
SESSION_CACHE_MAX = 256
SESSION_CACHE_TTL = 1800               # 秒

# ---------------------------------------------------------------- 模型
# 三份抓包（00:31 / 00:37 / 00:45）实证：快对 AI **没有多个独立模型**，
# 只有下面 3 种「模式」，全部走同一个 toolType=normal：
#
#   1) /kdchat/api/ask  thinkEnabled=0   快对普通
#   2) /kdchat/api/ask  thinkEnabled=1   快对深度思考（同一接口，只是开关）
#   3) /kdchat/agent/ask agentId=100055  Agent 角色，/kdchat/agent/init 返回
#      agentName = "DeepSeek-V4-pro（免费稳定）"、guideText 自称具备深度思考
#
# agent 抓包里 thinkEnabled 恒为 0（自我介绍不等于接口开关）。
# 之前版本列了 7 个 ID，其中 deepseek-r1 / kd-fast / kd-think / kd-agent
# 都是凭空硬加的，已从对外列表删除；只保留内部兼容映射，不进 /v1/models。
MODEL_MAP = {
    "kuaidui":         ("home",  False),
    "kuaidui-think":   ("home",  True),
    "deepseek-v4-pro": ("agent", False),
}

# 旧调用方的兼容别名：**不对外展示**，仅把老 ID 落到真实模式上。
MODEL_ALIASES = {
    "kd-fast":       "kuaidui",
    "kd-think":      "kuaidui-think",
    "deepseek-r1":   "kuaidui-think",   # 抓包中从未出现，曾误加
    "kuaidui-agent": "deepseek-v4-pro",
    "kd-agent":      "deepseek-v4-pro",
}

# /v1/models 的如实说明：每个 ID 对应哪个接口、哪个开关、名字从哪来。
MODEL_META = {
    "kuaidui": {
        "display_name": "快对 AI",
        "endpoint": "/kdchat/api/ask", "think_enabled": 0,
        "source": "ProxyPin12-5_00_45_27 /kdchat/api/ask thinkEnabled=0",
    },
    "kuaidui-think": {
        "display_name": "快对 AI · 深度思考",
        "endpoint": "/kdchat/api/ask", "think_enabled": 1,
        "source": "ProxyPin12-5_00_45_27 /kdchat/api/ask thinkEnabled=1",
        "note": "与普通版是同一接口，仅 thinkEnabled 开关不同，不是独立模型",
    },
    "deepseek-v4-pro": {
        "display_name": "DeepSeek-V4-pro（免费稳定）",
        "endpoint": "/kdchat/agent/ask", "think_enabled": 0,
        "agent_id": "100055",
        "source": "/kdchat/agent/init 的 agentName（上游自报名称）",
        "note": "这是 agentId=100055 的 Agent 角色，不是独立模型接口；"
                "抓包中其 thinkEnabled 恒为 0",
    },
}


# 做题台 /api/ask 每轮只发当前一句，服务端按 sessionId 记住之前的
# user 提问，才能构造出与 App 一致的 context。
HISTORY_CACHE = OrderedDict()          # sid -> [user 文本, ...]（正序）
HISTORY_LOCK = threading.RLock()


def _session_key(first: str, model: str, mode: str) -> str:
    return hashlib.md5((first + "\x00" + model + "\x00" + mode)
                       .encode("utf-8")).hexdigest()


def _session_get(key: str):
    with SESSION_LOCK:
        hit = SESSION_CACHE.get(key)
        if not hit:
            return None
        sid, exp = hit
        if exp < time.time():
            del SESSION_CACHE[key]
            return None
        SESSION_CACHE.move_to_end(key)
        return sid


def _session_put(key: str, sid: str):
    with SESSION_LOCK:
        SESSION_CACHE[key] = (sid, time.time() + SESSION_CACHE_TTL)
        SESSION_CACHE.move_to_end(key)
        while len(SESSION_CACHE) > SESSION_CACHE_MAX:
            SESSION_CACHE.popitem(last=False)


def _history_for(sid: str) -> list:
    """返回「本轮之前」的历史 user 提问（正序），并把本轮追加进去。"""
    with HISTORY_LOCK:
        return list(HISTORY_CACHE.get(sid, []))


def _history_add(sid: str, question: str):
    q = (question or "").strip()
    if not q:
        return
    with HISTORY_LOCK:
        HISTORY_CACHE.setdefault(sid, []).append(q)
        HISTORY_CACHE.move_to_end(sid)
        while len(HISTORY_CACHE) > SESSION_CACHE_MAX:
            HISTORY_CACHE.popitem(last=False)


def _history_drop(sid: str):
    with HISTORY_LOCK:
        HISTORY_CACHE.pop(sid, None)


def _consteq(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


def _snapshot() -> dict:
    with LOCK:
        return json.loads(json.dumps(CFG))


def _update(fields: dict) -> dict:
    with LOCK:
        kdcore._deep_merge(CFG, fields)
        kdcore.save_runtime(CFG)
        return json.loads(json.dumps(CFG))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "KdProxy/1.0"

    # ------------------------------------------------------------ 基础
    def log_message(self, fmt, *args):
        try:
            print("[%s] %s" % (time.strftime("%H:%M:%S"), fmt % args), flush=True)
        except Exception:
            pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, Authorization, X-API-Key")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "86400")

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _sse_start(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("X-Accel-Buffering", "no")
        self._cors()
        self.end_headers()

    def _sse_write_bytes(self, data: bytes):
        """HTTP/1.1 chunked 帧。SSE 长度无法预知，用 chunked 才能让客户端正确读到 EOF。"""
        try:
            self.wfile.write(("%X\r\n" % len(data)).encode("ascii"))
            self.wfile.write(data)
            self.wfile.write(b"\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            raise StopIteration

    def _sse_end(self):
        try:
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            raise StopIteration

    def _sse_write(self, chunk: str):
        self._sse_write_bytes(chunk.encode("utf-8"))

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _auth(self) -> bool:
        cfg = _snapshot()
        if not cfg.get("api_key_enabled") or not cfg.get("api_key"):
            return True
        key = str(cfg["api_key"])
        h = self.headers
        if h.get("Authorization", "").startswith("Bearer ") and \
                _consteq(h["Authorization"][7:], key):
            return True
        if _consteq(h.get("X-API-Key", ""), key):
            return True
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if _consteq(q.get("key", [""])[0], key):
            return True
        return False

    def _require_auth(self) -> bool:
        if self._auth():
            return True
        self._json({"error": {"message": "invalid api_key",
                              "type": "authentication_error"}}, 401)
        return False

    # ------------------------------------------------------------ 路由
    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/health", "/v1/health"):
            cfg = _snapshot()
            return self._json({
                "ok": True, "service": "kuaidui-proxy",
                "logged_in": bool(cfg.get("kduss")),
                "api_key_required": bool(cfg.get("api_key_enabled") and cfg.get("api_key")),
                "upstream": cfg.get("upstream"),
                "time": int(time.time()),
            })
        if path in ("/", "/index.html"):
            return self._serve_static()
        if path == "/v1/models":
            if not self._require_auth():
                return
            data = []
            for k, (mode, think) in MODEL_MAP.items():
                item = {"id": k, "object": "model", "owned_by": "kuaidui",
                        "think": think, "mode": mode}
                item.update(MODEL_META.get(k, {}))
                data.append(item)
            return self._json({"object": "list", "data": data})
        if path == "/api/ask":
            if not self._require_auth():
                return
            return self._raw_ask()
        self._json({"error": {"message": "not found"}}, 404)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if not self._require_auth():
            return
        try:
            if path == "/v1/session":
                return self._new_session()
            if path == "/v1/chat/completions":
                return self._chat()
            if path == "/v1/login":
                return self._login()
            if path == "/v1/runtime":
                return self._runtime()
            self._json({"error": {"message": "not found"}}, 404)
        except StopIteration:
            pass
        except kdcore.UpstreamError as e:
            self._json({"error": {"message": str(e), "type": "upstream_error"}}, 502)
        except Exception as e:
            traceback.print_exc()
            self._json({"error": {"message": str(e), "type": "server_error"}}, 500)

    # ------------------------------------------------------------ 静态页
    def _serve_static(self):
        p = os.path.join(STATIC_DIR, "index.html")
        body = None
        try:
            with open(p, "rb") as f:
                body = f.read()
        except Exception:
            pass
        if body is None:
            # Chaquopy（Android）把 src/main/python 打进 APK assets，
            # __file__ 不是真实文件系统路径，open() 读不到静态页。
            # sync_android.py 会把同一份 HTML 生成成 static_page.py 常量，
            # 这里作为兜底，保证手机上的做题台也能打开。
            try:
                from static_page import INDEX_HTML
                body = INDEX_HTML.encode("utf-8")
            except Exception:
                body = (b"<!doctype html><meta charset=utf-8>"
                        b"<h1>KdProxy</h1><p>static/index.html missing</p>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ------------------------------------------------------------ 业务
    def _new_session(self):
        cfg = _snapshot()
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        agent = q.get("agent", ["0"])[0] in ("1", "true", "yes")
        sid = kdcore.create_session(cfg, agent=agent)
        _history_drop(sid)
        self._json({"sessionId": sid, "object": "session",
                    "mode": "agent" if agent else "home"})

    def _runtime(self):
        body = self._body()
        allowed = {"kduss", "dp_ticket", "user_agent", "referer", "token",
                   "kakorrhaphiophobia", "api_key", "api_key_enabled",
                   "rc4_key", "rc4_keystream_hex", "sign", "device", "account"}
        fields = {k: v for k, v in body.items() if k in allowed}
        cfg = _update(fields)
        self._json({"ok": True,
                    "kduss_set": bool(cfg.get("kduss")),
                    "api_key_set": bool(cfg.get("api_key"))})

    def _login(self):
        body = self._body()
        cfg = _snapshot()
        kduss = kdcore.do_login(cfg, body.get("phone"), body.get("password"))
        _update({"kduss": kduss})
        self._json({"ok": True, "logged_in": True,
                    "kduss_preview": kduss[:12] + "..."})

    @staticmethod
    def _extract_messages(body: dict):
        """返回 (current, history)。

        旧实现把 **所有** user 消息用 \\n 拼成一条 content 发给快对。
        OpenAI 客户端每轮都把完整 messages 发过来，于是上游会话里
        出现逐轮膨胀的重复消息：

            第1轮 "你好"
            第2轮 "你好\\n你是谁？"
            第3轮 "你好\\n你是谁？\\n你能干什么？"

        这正是用户报的 bug。真实协议（00:31 / 00:37 / 00:45 抓包）：
        content **只放当前最后一句**，之前的 user 提问放进 context 数组。
        assistant 回复由上游按 sessionId 保存，不放进 context。
        """
        msgs = body.get("messages") or []
        if not msgs and body.get("prompt"):
            msgs = [{"role": "user", "content": body["prompt"]}]
        chunks = []
        for m in msgs:
            if m.get("role") != "user":
                continue
            c = m.get("content")
            if isinstance(c, list):
                c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
            c = str(c or "").strip()
            if c:
                chunks.append(c)
        if not chunks:
            return "", []
        return chunks[-1], chunks[:-1]

    def _chat(self):
        body = self._body()
        cfg = _snapshot()
        q, history = self._extract_messages(body)
        if not q:
            return self._json({"error": {"message": "empty messages"}}, 400)
        model = str(body.get("model") or "kuaidui")
        model = MODEL_ALIASES.get(model, model)          # 老 ID 兼容，不对外展示
        if model not in MODEL_MAP:
            model = "kuaidui"
        mode, default_think = MODEL_MAP[model]
        think = bool(body.get("think", default_think))
        search = bool(body.get("search", False))
        stream = bool(body.get("stream", False))
        agent = mode == "agent"

        sid = str(body.get("session_id") or body.get("sessionId") or "")
        if not sid:
            # 按「首条 user 消息 + model + mode」缓存 sessionId，
            # 让同一对话连续多轮复用同一个快对会话（与 App 行为一致）。
            first = history[0] if history else q
            key = _session_key(first, model, mode)
            sid = _session_get(key)
            if not sid:
                sid = kdcore.create_session(cfg, agent=agent)
                _session_put(key, sid)

        context = kdcore.build_context(history)
        path, params = kdcore.ask_payload(cfg, sid, q, think=think,
                                         search=search, agent=agent,
                                         context=context)
        resp = kdcore.upstream_post(cfg, path, params, stream=True)

        cid = "chatcmpl-" + hashlib.md5(
            (sid + q + str(time.time())).encode("utf-8")).hexdigest()[:24]
        created = int(time.time())

        if not stream:
            text_parts, reason_parts = [], []
            try:
                for item in kdcore.iter_answer(resp):
                    if item["type"] == "text":
                        text_parts.append(item["text"])
                    elif item["type"] == "reasoning":
                        reason_parts.append(item["text"])
                    elif item["type"] == "error":
                        raise kdcore.UpstreamError(item["text"])
            finally:
                resp.close()
            msg = {"role": "assistant", "content": "".join(text_parts)}
            if reason_parts:
                msg["reasoning_content"] = "".join(reason_parts)
            return self._json({
                "id": cid, "object": "chat.completion", "created": created,
                "model": model, "session_id": sid,
                "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": len(q), "completion_tokens": len(text_parts),
                          "total_tokens": len(q) + len(text_parts)},
            })

        # ---- 流式：OpenAI chunk ----
        self._sse_start()
        try:
            def chunk(delta, finish=None):
                return "data: " + json.dumps({
                    "id": cid, "object": "chat.completion.chunk",
                    "created": created, "model": model, "session_id": sid,
                    "choices": [{"index": 0, "delta": delta,
                                 "finish_reason": finish}],
                }, ensure_ascii=False) + "\n\n"

            self._sse_write(chunk({"role": "assistant", "content": ""}))
            for item in kdcore.iter_answer(resp):
                t = item["type"]
                if t == "text":
                    self._sse_write(chunk({"content": item["text"]}))
                elif t == "reasoning":
                    self._sse_write(chunk({"reasoning_content": item["text"]}))
                elif t == "error":
                    self._sse_write("event: error\ndata: " +
                                    json.dumps({"message": item["text"]},
                                               ensure_ascii=False) + "\n\n")
                    break
                elif t == "close":
                    break
            self._sse_write(chunk({}, "stop"))
            self._sse_write("data: [DONE]\n\n")
            self._sse_end()
        except StopIteration:
            pass
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        except Exception as e:
            try:
                self._sse_write("event: error\ndata: " +
                                json.dumps({"message": str(e)}) + "\n\n")
            except Exception:
                pass
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def _raw_ask(self):
        """快对原始 SSE 原样透传（给内置做题台用）"""
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        sid = q.get("sessionId", [""])[0]
        question = q.get("q", [""])[0]
        think = q.get("think", ["0"])[0] in ("1", "true", "yes")
        agent = q.get("agent", ["0"])[0] in ("1", "true", "yes")
        cfg = _snapshot()
        if not sid:
            sid = kdcore.create_session(cfg, agent=agent)
        # 做题台每轮只发当前一句，这里按 sid 补出之前的历史，
        # 构造与 App 一致的 context（倒序 user 提问）。
        prev = _history_for(sid)
        context = kdcore.build_context(prev)
        _history_add(sid, question)
        path, params = kdcore.ask_payload(cfg, sid, question, think=think,
                                         agent=agent, context=context)
        resp = kdcore.upstream_post(cfg, path, params, stream=True)
        self._sse_start()
        try:
            for line in resp:
                self._sse_write_bytes(line)
            self._sse_end()
        except (BrokenPipeError, ConnectionResetError, OSError, StopIteration):
            pass
        finally:
            try:
                resp.close()
            except Exception:
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(cfg: dict):
    global CFG
    with LOCK:
        CFG = cfg
    return Server((cfg.get("host", "0.0.0.0"), int(cfg.get("port", 8787))), Handler)


def update_runtime(fields: dict) -> dict:
    """供登录刷新线程调用：把新 KDUSS 同步进全局 CFG 并落盘。"""
    return _update(fields)


def start_background(cfg: dict):
    """给 Android/Chaquopy 用：后台起服务并立即返回"""
    srv = make_server(cfg)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv
