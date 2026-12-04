#!/usr/bin/env python3
"""端到端自测：sign 算法 / 登录链路 / 上游 SSE / HTTP 反代服务 / API Key。

纯标准库 + 本地 mock 上游，不连真实快对服务，GitHub Actions 可直接跑。
"""
import base64
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["KDPROXY_RUNTIME"] = os.path.join(tempfile.mkdtemp(), "runtime.json")

import kdcore  # noqa: E402
import kdserver  # noqa: E402

FIX = json.load(open(os.path.join(ROOT, "tests", "fixtures.json"), encoding="utf-8"))
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK   " if cond else "  FAIL ") + name + ("  " + detail if detail else ""))


def b64_custom_decode(s: str) -> bytes:
    ab = kdcore.B64_ALPHABET
    s = s.rstrip("=")
    bits = "".join(f"{ab.index(c):06b}" for c in s)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits) // 8 * 8, 8))


def base_cfg():
    cfg = json.loads(json.dumps(kdcore.DEFAULT_CONFIG))
    cfg["sign"]["md5_key"] = FIX["md5_key"]
    cfg["device"]["cuid"] = FIX["cuid"]
    cfg["rc4_keystream_hex"] = FIX["login"]["keystream_hex"]
    cfg["kduss"] = FIX["login"]["kduss"]
    cfg["api_key"] = "test-key-123"
    cfg["api_key_enabled"] = True
    return cfg


# ---------------------------------------------------------------- 1. sign
def test_sign():
    print("\n[1] sign 算法 —— 真实抓包样本")
    cfg = base_cfg()
    ok = skip = bad = 0
    for s in FIX["sign_samples"]:
        if s["path"] == "/abengine/api/client":
            skip += 1  # AB 实验接口，参数集不同，已知例外
            continue
        p = dict(s["params"])
        got = p.pop("sign")
        _, b64 = kdcore.sign_material(p)
        calc = kdcore.calc_sign(b64, cfg)
        if calc == got:
            ok += 1
        else:
            bad += 1
            if bad <= 3:
                print("     mismatch", s["path"], got, calc)
    check("sign 复算 %d 组" % ok, bad == 0 and ok > 0,
          "命中 %d，跳过 %d 个已知例外" % (ok, skip))


# ---------------------------------------------------------------- 2. 登录字段
def test_login_fields():
    print("\n[2] 登录字段加密（phone / password）")
    cfg = base_cfg()
    li = FIX["login"]
    phone = b64_custom_decode(li["phone_enc"]).decode()
    pwd = kdcore.rc4(FIX["cuid"].encode(), b64_custom_decode(li["password_enc"])).decode()
    ph, pw = kdcore.encrypt_login_fields(cfg, phone, pwd)
    check("phone 自定义 Base64 复现", ph == li["phone_enc"])
    check("password RC4(cuid)+自定义Base64 复现", pw == li["password_enc"])
    p = dict(li["params"])
    got = p.pop("sign")
    _, b64 = kdcore.sign_material(p)
    check("登录请求 sign 复现", kdcore.calc_sign(b64, cfg) == got)


# ---------------------------------------------------------------- 3. 登录响应
def test_login_blob():
    print("\n[3] 登录响应解密 → KDUSS")
    cfg = base_cfg()
    li = FIX["login"]
    check("解出真实 KDUSS", kdcore.decrypt_login_blob(cfg, li["blob"]) == li["kduss"])
    fake = ("A" * 64)
    ks = bytes.fromhex(li["keystream_hex"])
    pt = ('{"kduss":"%s"}' % fake).encode()
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    check("对任意新 KDUSS 可复用 keystream",
          kdcore.decrypt_login_blob(cfg, base64.b64encode(ct).decode()) == fake)


# ---------------------------------------------------------------- 4. mock 上游
SSE = (
    'event: response\n'
    'data: {"sessionId":145411436205,"questionId":1,"answerId":2}\n\n'
    'event: msg\n'
    'id: 2\n'
    'data: {"source":"kw","data":{"contentType":26,'
    '"content":"{\\"text\\":\\"\\",\\"reasoningContent\\":\\"先设\\"}"},"seq":1}\n\n'
    'event: msg\n'
    'id: 3\n'
    'data: {"source":"kw","data":{"contentType":26,'
    '"content":"{\\"text\\":\\"\\",\\"reasoningContent\\":\\"x\\"}"},"seq":2}\n\n'
    'event: msg\n'
    'data: {"source":"kw","data":{"contentType":26,'
    '"content":"{\\"text\\":\\"解得 \\"}"},"seq":3}\n\n'
    'event: msg\n'
    'data: {"source":"kw","data":{"contentType":26,'
    '"content":"{\\"text\\":\\"x=2 或 x=3\\"}"},"seq":4}\n\n'
    'event: close\n'
    'data: \n\n'
).encode("utf-8")


class MockUpstream(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, ctype="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        if self.path == "/kdchat/api/create":
            self._send(json.dumps({"errNo": 0, "data": {"sessionId": 145411436205}}).encode())
        elif self.path.endswith("/ask"):
            self._send(SSE, "text/event-stream")
        elif self.path == "/session/submit/loginv2":
            li = FIX["login"]
            self._send(json.dumps({"errNo": 0, "errstr": "success",
                                   "data": {"data": li["blob"]}}).encode())
        else:
            self._send(b'{"errNo":0}', status=404)


def start_mock():
    s = ThreadingHTTPServer(("127.0.0.1", 0), MockUpstream)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def test_upstream(cfg):
    print("\n[4] 上游调用（mock）")
    sid = kdcore.create_session(cfg)
    check("create_session", sid == "145411436205")
    path, params = kdcore.ask_payload(cfg, sid, "求解", think=True)
    resp = kdcore.upstream_post(cfg, path, params, stream=True)
    items = list(kdcore.iter_answer(resp))
    resp.close()
    text = "".join(i["text"] for i in items if i["type"] == "text")
    reason = "".join(i["text"] for i in items if i["type"] == "reasoning")
    check("SSE 正文拼接", text == "解得 x=2 或 x=3", repr(text))
    check("SSE 思维链分离", reason == "先设x", repr(reason))
    check("SSE close 事件", any(i["type"] == "close" for i in items))
    check("do_login 返回 KDUSS",
          kdcore.do_login(cfg, "10000000000", "pwd") == FIX["login"]["kduss"])


def test_real_sse():
    """[4b] 真实抓包行协议回归。

    22:52 HAR 里 /kdchat/api/ask 的响应是「event/id/裸JSON」三行一组，
    既没有 data: 前缀也没有空行。之前只认标准 SSE 的解析器在这里会
    一个事件都收不到，必须用真实样本锁死。
    """
    import io
    print("\n[4b] 真实抓包 SSE 行协议（无 data: 前缀 / 无空行）")
    p = os.path.join(ROOT, "tests", "fixtures_real_sse.txt")
    raw = open(p, "rb").read()

    resp = io.BytesIO(raw)
    evs = list(kdcore.iter_sse(resp))
    kinds = {}
    for e, _ in evs:
        kinds[e] = kinds.get(e, 0) + 1
    check("事件总数 129", len(evs) == 129, str(len(evs)))
    check("含 response/msg/close",
          kinds.get("response") == 1 and kinds.get("msg") == 127
          and kinds.get("close") == 1, str(kinds))

    bad = 0
    for e, d in evs:
        if e in ("response", "msg"):
            try:
                json.loads(d)
            except Exception:
                bad += 1
    check("裸 JSON payload 全部可解析", bad == 0, "坏 %d 条" % bad)

    resp = io.BytesIO(raw)
    items = list(kdcore.iter_answer(resp))
    text = "".join(i["text"] for i in items if i["type"] == "text")
    reason = "".join(i["text"] for i in items if i["type"] == "reasoning")
    metas = [i["meta"] for i in items if i["type"] == "meta"]
    check("深度思考 contentType=26", bool(metas) and metas[0].get("contentType") == 26)
    check("思维链非空", len(reason) >= 50, "%d 字" % len(reason))
    check("答案非空", len(text) >= 50, "%d 字" % len(text))
    check("思维链与答案不串台", "用户现在说你好" in reason and "用户现在说你好" not in text)
    check("close 事件", any(i["type"] == "close" for i in items))

    # 同一解析器也必须继续吃标准 SSE（data: 前缀 + 空行分隔）
    std = (b"event: response\ndata: {\"sessionId\":1}\n\n"
           b"event: msg\ndata: {\"source\":\"kw\",\"data\":"
           b"{\"content\":\"{\\\"text\\\":\\\"\\u597d\\\"}\"}}\n\n"
           b"event: close\ndata: {}\n\n")
    std_evs = list(kdcore.iter_sse(io.BytesIO(std)))
    check("标准 SSE 仍兼容",
          [e for e, _ in std_evs] == ["response", "msg", "close"]
          and json.loads(std_evs[1][1])["source"] == "kw", str(std_evs))


# ---------------------------------------------------------------- 5. HTTP 服务
def http(url, method="GET", body=None, key=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if key:
        h["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def test_server(cfg):
    print("\n[5] 端口反代服务 / API Key / OpenAI 兼容")
    srv = kdserver.make_server({**cfg, "host": "127.0.0.1", "port": 0})
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % port

    st, body = http(base + "/health")
    check("/health 免鉴权", st == 200 and json.loads(body)["ok"] is True)

    st, page = http(base + "/")
    check("做题台首页可访问", st == 200 and "做题台" in page
          and "static/index.html missing" not in page,
          "%d 字节" % len(page))

    st, _ = http(base + "/v1/models")
    check("无 key 被拒 401", st == 401)

    st, body = http(base + "/v1/models", key="test-key-123")
    check("带 key 通过", st == 200 and len(json.loads(body)["data"]) >= 5)

    st, body = http(base + "/v1/session", "POST", {}, key="test-key-123")
    check("/v1/session", st == 200 and json.loads(body)["sessionId"] == "145411436205")

    st, body = http(base + "/v1/chat/completions", "POST",
                    {"model": "kuaidui-think",
                     "messages": [{"role": "user", "content": "求解"}]},
                    key="test-key-123")
    j = json.loads(body)
    msg = j["choices"][0]["message"]
    check("非流式正文", st == 200 and msg["content"] == "解得 x=2 或 x=3")
    check("非流式思维链字段", msg.get("reasoning_content") == "先设x")

    st, body = http(base + "/v1/chat/completions", "POST",
                    {"model": "kuaidui-think", "stream": True,
                     "messages": [{"role": "user", "content": "求解"}]},
                    key="test-key-123")
    check("流式 chunk", st == 200 and body.count("chat.completion.chunk") >= 4
          and "[DONE]" in body and "reasoning_content" in body)

    st, body = http(base + "/v1/login", "POST",
                    {"phone": "10000000000", "password": "pwd"}, key="test-key-123")
    check("/v1/login", st == 200 and json.loads(body)["logged_in"] is True, body[:120])

    st, body = http(base + "/v1/runtime", "POST", {"api_key": "rotated"},
                    key="test-key-123")
    check("/v1/runtime 热更新", st == 200)
    st, _ = http(base + "/v1/models", key="test-key-123")
    check("热更新后旧 key 失效", st == 401)

    srv.shutdown()


# ---------------------------------------------------------------- main
def main():
    print("=" * 60)
    print("  快对 AI 反代 · 端到端自测（本地 mock，不连真实服务）")
    print("=" * 60)
    test_sign()
    test_login_fields()
    test_login_blob()
    mock = start_mock()
    cfg = base_cfg()
    cfg["upstream"] = "http://127.0.0.1:%d" % mock.server_address[1]
    cfg["verify_ssl"] = False
    test_upstream(cfg)
    test_real_sse()
    test_server(cfg)
    mock.shutdown()
    print("\n" + "=" * 60)
    print("  通过 %d / %d" % (len(PASS), len(PASS) + len(FAIL)))
    if FAIL:
        print("  失败:", FAIL)
        return 1
    print("  ✅ 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
