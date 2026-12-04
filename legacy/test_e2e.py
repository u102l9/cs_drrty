#!/usr/bin/env python3
"""本地自测：用「真实格式」的假上游跑通全链路，不连外网。"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl

from fastapi.testclient import TestClient

sys.path.insert(0, ".")
from kdproxy import config, upstream  # noqa: E402
from kdproxy.server import app  # noqa: E402

# 真实上游：每 3 行一个事件，无 data: 前缀，无空行
SSE = (
    'event: response\nid: 1\n'
    '{"sessionId":"145411436205","questionId":1,"answerId":2,"contentType":26}\n'
    'event: msg\nid: 2\n'
    '{"source":"kw","data":{"contentType":26,"content":'
    '"{\\"text\\":\\"\\",\\"reasoningContent\\":\\"先\\"}","seq":1}}\n'
    'event: msg\nid: 3\n'
    '{"source":"kw","data":{"contentType":26,"content":'
    '"{\\"text\\":\\"\\",\\"reasoningContent\\":\\"设未知数 x\\"}","seq":2}}\n'
    'event: msg\nid: 4\n'
    '{"source":"kw","data":{"contentType":26,"content":'
    '"{\\"text\\":\\"解：\\"}","seq":3}}\n'
    'event: msg\nid: 5\n'
    '{"source":"kw","data":{"contentType":26,"content":'
    '"{\\"text\\":\\"x=2 或 x=3\\"}","seq":4}}\n'
    'event: close\nid: 6\n\n'
).encode()

seen: dict[str, list[str]] = {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0))).decode()
        seen.setdefault(self.path, []).append(body)
        if self.path == "/kdchat/api/create":
            out = json.dumps({"errNo": 0, "data": {"sessionId": "145411436205"}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        else:
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(SSE)))
            self.end_headers()
            self.wfile.write(SSE)


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
upstream.HOST = f"http://127.0.0.1:{srv.server_address[1]}"

cfg = config.load()
cfg["api_keys"] = ["test-key"]
cfg["think_enabled"] = True
c = TestClient(app)
HDR = {"Authorization": "Bearer test-key"}

# 1) 鉴权
r = c.get("/v1/models")
assert r.status_code == 401, r.status_code
r = c.get("/v1/models", headers=HDR)
assert r.status_code == 200 and r.json()["data"][0]["id"] == "kuaidui-deepseek"
print("[1] API Key 鉴权 ✓")

# 2) create
r = c.post("/kdchat/create", headers=HDR)
assert r.status_code == 200 and r.json()["sessionId"] == "145411436205"
print("[2] /kdchat/create ✓")

# 3) OpenAI 流式：reasoning 与 content 分离
r = c.post("/v1/chat/completions", headers=HDR,
           json={"model": "kuaidui-deepseek-think",
                 "messages": [{"role": "user", "content": "求解 x²-5x+6=0"}],
                 "stream": True})
assert r.status_code == 200
text = r.text
assert "reasoning_content" in text and '"content": "解："' in text.replace("'", '"')
assert text.rstrip().endswith("[DONE]")
print("[3] OpenAI stream → reasoning_content / content 分离 ✓")
print("    ", [x for x in text.splitlines() if x.startswith("data: {")][:3])

# 4) OpenAI 非流式
r = c.post("/v1/chat/completions", headers=HDR,
           json={"model": "kuaidui-deepseek", "messages": [{"role": "user", "content": "题"}]})
j = r.json()
assert j["choices"][0]["message"]["content"] == "解：x=2 或 x=3", j
assert j["choices"][0]["message"]["reasoning_content"] == "先设未知数 x", j
print("[4] OpenAI 非流式 ✓  content =", j["choices"][0]["message"]["content"])

# 5) 原生 SSE 转成标准帧
r = c.get("/kdchat/ask?q=hi&sessionId=145411436205", headers=HDR)
t = r.text
assert t.count("event: msg") == 4 and "data: " in t and "\n\n" in t
print("[5] /kdchat/ask 行协议 → 标准 SSE ✓")

# 6) 上游收到的 sign 自洽
M = upstream.crypto.M_from_g(cfg["g"], cfg["g_hex"], cfg["md5_key"])
bodies = [dict(parse_qsl(b, keep_blank_values=True)) for b in seen["/kdchat/api/ask"]]
for p in bodies:
    q = {k: v for k, v in p.items() if k != "sign"}
    _, b64 = upstream.crypto.sign_material(q)
    assert p["sign"] == upstream.crypto.calc_sign(b64, M), "sign 不自洽"
target = next(p for p in bodies if p["content"] == "求解 x²-5x+6=0")
assert target["thinkEnabled"] == "1"
print(f"[6] 上游 sign 自洽 ✓（{len(bodies)} 次请求全部命中） thinkEnabled =",
      target["thinkEnabled"])

# 7) 逐字节切分也能解析（防 chunk 边界）
p2 = upstream.LineProtocolParser()
out = []
s = SSE.decode("utf-8")          # aiter_text 已解码，按字符切不会断 UTF-8
for i in range(0, len(s), 3):
    out += p2.feed(s[i:i + 3])
out += p2.finish()
assert len(out) == 6 and out[0].event == "response" and out[-1].event == "close"
print("[7] SSE 任意 chunk 切分解析 ✓  事件数", len(out))

srv.shutdown()
print("\n✅ 全部通过")
