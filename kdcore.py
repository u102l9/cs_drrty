# -*- coding: utf-8 -*-
"""
快对 AI 反代核心 —— 纯 Python 标准库，零第三方依赖。

已还原的能力：
  * sign            = md5( "8&%d*[" + M + "]@" + Base64(按 key=value 整串排序拼接) )
                      M = md5(g)，g 为设备持久化 10 字符（get_g.sh 读取）
  * 登录字段        phone = 自定义 Base64(明文手机号)；
                    password = 自定义 Base64(RC4(cuid, 明文密码))
  * 登录响应        RC4(设备派生 key) 加密的 {"kduss":"..."}，
                    可用 rc4_key 或设备绑定的 rc4_keystream 解出 KDUSS
  * 对话            /kdchat/api/create → /kdchat/api/ask (SSE 流式，支持深度思考)

仅用于协议学习，请遵守快对作业/作业帮用户协议。
"""

import base64
import hashlib
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HOST_DEFAULT = "https://www.kuaiduizuoye.com"

# Lyr/b$b 自定义 Base64 字母表（classes6.dex，NO_WRAP + padding）
B64_ALPHABET = "BvDzrt4PE3ykMuGFa92whK1-l5CS0bR8nmH_ciZIedLsUTOfqVgWAXjNJ76QopxY"

DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 17; PLR110 Build/CP2A.260605.016; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/144.0.7559.132 "
    "Mobile Safari/537.36 scancode_vc/1750 scancode_vcname/7.3.2 "
    "scancode_channel/baiduzhushou pad/0"
)
DEFAULT_REFERER = (
    "https://www.kuaiduizuoye.com/static/hy/kd-tools/"
    "ai-home-page-3ec477b0-hycache.html"
)

DEFAULT_CONFIG = {
    "upstream": HOST_DEFAULT,
    "host": "0.0.0.0",
    "port": 8787,
    "api_key": "",
    "api_key_enabled": True,
    "timeout": 180,
    "verify_ssl": True,
    "agent_id": "100055",
    "account": {
        "phone": "",
        "password": "",
        "auto_login": False,
        "relogin_interval": 0,
    },
    "device": {
        "cuid": "80467AD9D3BD8ADC9E489E6361CFC1C4|0",
        "did": "051da0484ae00002841c9900400000a5",
        "adid": "40250e9c48340ccdd9b2a1d8bacdd88b6b6e7b02",
        "token": "1_XPXQH3c5HRPtFHkSwi3sCCURmT25QfxM",
        "vc": "1750",
        "vcname": "7.3.2",
        "grade": "81",
        "digGrade": "81",
        "feVc": "211",
        "appId": "scancode",
        "pkgName": "com.kuaiduizuoye.scan",
        "brand": "OnePlus",
        "device": "PLR110",
        "phoneDevice": "OP6117L1",
        "osVersion": "17",
        "sdk": "37",
        "channel": "baiduzhushou",
        "operatorid": "46015",
        "identityIdV2": "0",
        "abis": "1",
        "appBit": "64",
        "isPad": "0",
        "nt": "mobile",
        "occupationType": "0",
    },
    "sign": {
        "salt": "8&%d*[",
        "g": "ZNCGmFaRcg",
        "g_hex": "5a4e43476d4661526367",
        "md5_key": "b40e9c9bb93ed859393b6096ab2edf19",
    },
    "kakorrhaphiophobia": "16765599",
    "dp_ticket": "",
    "login_dp_ticket": "",   # /session/submit/loginv2 专属票据，与聊天请求不同
    "user_agent": DEFAULT_UA,
    "referer": DEFAULT_REFERER,
    "kduss": "",
    "rc4_key": "",
    "rc4_keystream_hex": "",
}


# ---------------------------------------------------------------- 工具函数

def b64_custom_encode(data: bytes) -> str:
    """自定义字母表 Base64（与安卓 Lyr/b$b 一致，带 = padding）"""
    bits = "".join(f"{b:08b}" for b in data)
    while len(bits) % 6:
        bits += "0"
    out = "".join(B64_ALPHABET[int(bits[i:i + 6], 2)] for i in range(0, len(bits), 6))
    return out + "=" * ((-len(out)) % 4)


def rc4(key: bytes, data: bytes) -> bytes:
    """标准 RC4（com.baidu.android.common.security.RC4）"""
    S = list(range(256))
    j = 0
    for i in range(256):
        j = (j + S[i] + key[i % len(key)]) & 0xFF
        S[i], S[j] = S[j], S[i]
    i = j = 0
    out = bytearray()
    for b in data:
        i = (i + 1) & 0xFF
        j = (j + S[i]) & 0xFF
        S[i], S[j] = S[j], S[i]
        out.append(b ^ S[(S[i] + S[j]) & 0xFF])
    return bytes(out)


def sign_material(params: dict):
    """Java Collections.sort('k=v' 整串) → 拼接 → Base64(NO_WRAP)"""
    raw = "".join(sorted(f"{k}={v}" for k, v in params.items()))
    return raw, base64.b64encode(raw.encode("utf-8")).decode("ascii")


def get_M(cfg: dict) -> str:
    s = cfg.get("sign", {})
    if s.get("md5_key"):
        return s["md5_key"]
    if s.get("g_hex"):
        return hashlib.md5(bytes.fromhex(s["g_hex"])).hexdigest()
    if s.get("g"):
        return hashlib.md5(s["g"].encode("utf-8")).hexdigest()
    raise RuntimeError("未配置 sign.md5_key / g / g_hex，无法计算 sign")


def calc_sign(b64: str, cfg: dict) -> str:
    s = cfg.get("sign", {})
    material = f"{s.get('salt', '8&%d*[')}{get_M(cfg)}]@{b64}"
    return hashlib.md5(material.encode("utf-8")).hexdigest()


def common_params(cfg: dict) -> dict:
    d = cfg["device"]
    return {
        "city": "", "channel": d.get("channel", "baiduzhushou"),
        "appBit": d.get("appBit", "64"), "occupationType": d.get("occupationType", "0"),
        "phoneDevice": d.get("phoneDevice", "OP6117L1"), "adid": d.get("adid", ""),
        "province": "", "osVersion": d.get("osVersion", "17"),
        "pkgName": d.get("pkgName", "com.kuaiduizuoye.scan"),
        "appId": d.get("appId", "scancode"), "brand": d.get("brand", "OnePlus"),
        "identityIdV2": d.get("identityIdV2", "0"), "area": "",
        "cuid": d.get("cuid", ""), "os": "android", "abis": d.get("abis", "1"),
        "vc": d.get("vc", "1750"), "token": d.get("token", ""),
        "digGrade": d.get("digGrade", "81"), "isPad": d.get("isPad", "0"),
        "vcname": d.get("vcname", "7.3.2"), "sdk": d.get("sdk", "37"),
        "device": d.get("device", "PLR110"),
        "operatorid": d.get("operatorid", "46015"),
        "did": d.get("did", ""), "nt": d.get("nt", "mobile"),
    }


def build_params(cfg: dict, extra: dict | None = None) -> dict:
    """业务参数 + 公共参数 + _t_ + kakorrhaphiophobia + sign"""
    p = common_params(cfg)
    if extra:
        p.update({k: str(v) for k, v in extra.items()})
    p["_t_"] = str(int(time.time()))
    p["kakorrhaphiophobia"] = str(cfg.get("kakorrhaphiophobia", "16765599"))
    _, b64 = sign_material(p)
    p["sign"] = calc_sign(b64, cfg)
    return p


def request_headers(cfg: dict, for_login: bool = False) -> dict:
    """聊天请求带完整 Cookie；登录请求按抓包只带 cuid、且用专属 dp-ticket。

    /session/submit/loginv2 抓包里 Cookie 没有 KDUSS（此时还没登录），
    dp-ticket 也是与 /kdchat/* 不同的一张票据，混用容易被风控拒绝。
    """
    d = cfg["device"]
    cuid = d.get("cuid", "")
    cookie = "cuid=%s" % urllib.parse.quote(cuid, safe="")
    if not for_login and cfg.get("kduss"):
        cookie += "; KDUSS=%s" % cfg["kduss"]
    ticket = (cfg.get("login_dp_ticket") or cfg.get("dp_ticket")) if for_login \
        else cfg.get("dp_ticket")
    h = {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "User-Agent": cfg.get("user_agent") or DEFAULT_UA,
        "Cookie": cookie,
        "Referer": cfg.get("referer") or DEFAULT_REFERER,
        "Accept": "text/event-stream, application/json, */*",
        "x-wap-proxy-cookie": "none",
        "user-agent-forbid-replace": "true",
        "zyb-cuid": cuid,
        "zyb-did": d.get("did", ""),
        "zyb-adid": d.get("adid", ""),
    }
    if ticket:
        h["dp-ticket"] = ticket
    return h


# ---------------------------------------------------------------- 上游 HTTP

class UpstreamError(Exception):
    pass


def _ssl_ctx(cfg: dict):
    if cfg.get("verify_ssl", True):
        return None
    return ssl._create_unverified_context()


def upstream_post(cfg: dict, path: str, params: dict, stream: bool = False,
                  for_login: bool = False):
    """POST 到快对；stream=True 时返回未读取的 response，由调用方逐行读"""
    url = cfg.get("upstream", HOST_DEFAULT).rstrip("/") + path
    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers=request_headers(cfg, for_login=for_login), method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=cfg.get("timeout", 180),
                                      context=_ssl_ctx(cfg))
    except urllib.error.HTTPError as e:
        detail = e.read()[:500].decode("utf-8", "replace")
        raise UpstreamError(f"HTTP {e.code} {path}: {detail}") from e
    except Exception as e:
        raise UpstreamError(f"{path}: {e}") from e
    if stream:
        return resp
    try:
        return resp.read().decode("utf-8", "replace")
    finally:
        resp.close()


def build_context(history: list, now: int | None = None,
                  times: list | None = None) -> str:
    """把「当前提问之前的历史 user 消息」序列化成快对的 context 字段。

    三份抓包（00:31 / 00:37 / 00:45）交叉确认的真实格式：

        content = "你是谁？"                       ← 只发当前这一句
        context = [{"toolType":"normal","role":"user","content":"你好",
                    "time":1796402615,"intent":[],"isCard":"0"}]

    第 4 轮（00:45 抓包 16:44:00）的 context 有 3 条，顺序是
    「最近一次 → 最早一次」**倒序**，time 也严格递减：

        [{"content":"你好","time":1796402633},   ← 第 3 轮 16:43:53
         {"content":"你是谁？","time":1796402625}, ← 第 2 轮 16:43:45
         {"content":"你好","time":1796402615}]     ← 第 1 轮 16:43:35

    App 只把**之前的 user 提问**放进 context，assistant 回复由服务端按
    sessionId 自己保存，所以这里不放 assistant。history 入参按正序
    （旧→新）传，内部翻成倒序输出。紧凑序列化（无空格）才能与抓包
    逐字节一致，sign 也才对得上。

    默认没有客户端时间戳，用 now 往前逐秒递推近似；若传 times（与
    history 等长的秒级时间戳列表），则按真实时间输出，便于用抓包做
    逐字节回归。
    """
    now = int(now if now is not None else time.time())
    items = []
    n = len(history)
    for i, entry in enumerate(history):
        if isinstance(entry, (tuple, list)) and len(entry) == 2:
            text, ts = entry
        else:
            text = entry
            ts = times[i] if times and i < len(times) else now - (n - 1 - i)
        text = str(text or "").strip()
        if not text:
            continue
        items.append({
            "toolType": "normal",
            "role": "user",
            "content": text,
            "time": int(ts),
            "intent": [],
            "isCard": "0",
        })
    items.reverse()                          # 抓包实证：最新在前
    return json.dumps(items, ensure_ascii=False, separators=(",", ":"))


def create_session(cfg: dict, agent: bool = False) -> str:
    """新建快对会话。

    00:37 / 00:45 抓包：home 会话 create 时 scene=""，
    agent 会话 create 时 scene=agentId（100055）。两者 sessionId
    不能混用，所以这里按模式带 scene。
    """
    d = cfg["device"]
    scene = str(cfg.get("agent_id", "100055")) if agent else ""
    p = build_params(cfg, {
        "appId": d.get("appId", "scancode"), "grade": d.get("grade", "81"),
        "scene": scene, "from": "", "feVc": d.get("feVc", "211"),
    })
    txt = upstream_post(cfg, "/kdchat/api/create", p)
    obj = json.loads(txt)
    if obj.get("errNo") != 0:
        raise UpstreamError(f"create 失败: {txt[:300]}")
    return str(obj["data"]["sessionId"])


def ask_payload(cfg: dict, session_id: str, question: str,
                think: bool = False, search: bool = False, agent: bool = False,
                context: str | list | None = None):
    """构造 /kdchat/api/ask 参数。

    question 只放**当前这一句**；历史通过 context（JSON 字符串或列表）传，
    参见 build_context()。context 会参与 sign，由 build_params 统一处理。
    """
    d = cfg["device"]
    if context is None:
        context_str = "[]"
    elif isinstance(context, str):
        context_str = context
    else:
        context_str = json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    if agent:
        extra = {
            "subjectId": "", "sid": "", "agentId": cfg.get("agent_id", "100055"),
            "searchEnabled": "1" if search else "0",
            "thinkEnabled": "1" if think else "0",
            "isSugContent": "0", "sugType": "0", "grade": d.get("grade", "81"),
            "content": question, "feVc": d.get("feVc", "211"),
            "toolType": "normal", "sessionId": session_id,
            "isHitQueryRewrite": "1", "inputType": "1", "referInfo": "",
            "from": "agent", "scene": cfg.get("agent_id", "100055"),
            "isKeyPointContent": "0", "context": context_str,
            "pagesearchInfo": '{"resType":0,"chatAttachInfo":""}',
        }
        path = "/kdchat/agent/ask"
    else:
        extra = {
            "subjectId": "", "sid": "", "agentId": "",
            "searchEnabled": "1" if search else "0",
            "thinkEnabled": "1" if think else "0",
            "isSugContent": "0", "sugType": "0", "grade": d.get("grade", "81"),
            "content": question, "feVc": d.get("feVc", "211"),
            "toolType": "normal", "sessionId": session_id,
            "isHitQueryRewrite": "1", "inputType": "1", "referInfo": "",
            "from": "home", "scene": "", "isKeyPointContent": "0",
            "context": context_str,
        }
        path = "/kdchat/api/ask"
    return path, build_params(cfg, extra)


# ---------------------------------------------------------------- SSE

def iter_sse(resp):
    """产出 (event_type, data_str)，同时兼容两种上游流格式。

    A) 标准 SSE：``event:`` / ``data:`` / ``id:`` 前缀，空行分隔事件；
    B) 快对真实行协议（REVERSE.md 第四节）：``event:`` / ``id:`` / **裸 JSON
       单行**，事件之间既没有 ``data:`` 前缀、也没有空行，靠下一条
       ``event:`` 或 EOF 分隔。最初的实现只认 A，直连上游时一个事件都
       收不到；这里统一按「前缀行 + payload 行」增量归组，两种都吃。
    """
    event = None
    payload = []

    def take():
        nonlocal event, payload
        if event is None and not payload:
            return None
        out = (event or "message", "\n".join(payload).strip())
        event, payload = None, []
        return out

    while True:
        raw = resp.readline()
        if not raw:
            ev = take()
            if ev:
                yield ev
            return
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":                       # 标准 SSE 的事件结束
            ev = take()
            if ev:
                yield ev
            continue
        if line.startswith(":"):             # SSE 注释
            continue
        if line.startswith("event:"):
            ev = take()                      # 真实协议靠下一条 event: 收尾
            if ev:
                yield ev
            event = line[6:].strip()
            continue
        if line.startswith("id:") or line.startswith("retry:"):
            continue
        if line.startswith("data:"):
            payload.append(line[5:].lstrip())
            continue
        payload.append(line)                 # 裸 JSON（真实协议）


def iter_answer(resp, include_raw=False):
    """产出 {"type": "text"/"reasoning"/"meta"/"close"/"error", "text": ...}"""
    for ev, data in iter_sse(resp):
        if ev == "close":
            yield {"type": "close", "text": ""}
            continue
        if ev == "error":
            yield {"type": "error", "text": data}
            continue
        try:
            obj = json.loads(data)
        except Exception:
            continue
        if ev == "response":
            yield {"type": "meta", "text": "", "meta": obj,
                   "raw": obj if include_raw else None}
            continue
        inner = obj.get("data") or {}
        content = inner.get("content")
        if not content:
            continue
        try:
            c = json.loads(content) if isinstance(content, str) else content
        except Exception:
            c = {"text": str(content)}
        reasoning = c.get("reasoningContent") or ""
        text = c.get("text") or ""
        if reasoning:
            yield {"type": "reasoning", "text": reasoning}
        if text:
            yield {"type": "text", "text": text}


# ---------------------------------------------------------------- 登录

def encrypt_login_fields(cfg: dict, phone: str, password: str):
    """返回 (phone_enc, password_enc)，与 App 完全一致"""
    phone = re.sub(r"\s+", "", phone or "")
    phone_enc = b64_custom_encode(phone.encode("utf-8"))
    pwd_enc = b64_custom_encode(rc4(cfg["device"]["cuid"].encode("utf-8"),
                                    (password or "").encode("utf-8")))
    return phone_enc, pwd_enc


def decrypt_login_blob(cfg: dict, blob: str) -> str:
    """解出登录响应里的 kduss。

    优先用 rc4_key（nativeGetKey 输出，可 Hook 一次填入）；
    否则用设备绑定的 rc4_keystream_hex（本次抓包推导，76 字节，
    对应明文 {"kduss":"<64字符>"}）。key 由持久化设备参数派生，跨登录稳定。
    """
    ct = base64.b64decode(blob)
    key = cfg.get("rc4_key")
    if key:
        pt = rc4(key.encode("utf-8"), ct)
    else:
        ks_hex = cfg.get("rc4_keystream_hex") or ""
        if not ks_hex:
            raise UpstreamError("未配置 rc4_key 或 rc4_keystream_hex，无法解密登录响应")
        ks = bytes.fromhex(ks_hex)
        if len(ct) > len(ks):
            raise UpstreamError(
                "登录响应长度超过已知 keystream（%d>%d），请在手机 Hook "
                "nativeGetKey 把返回值填到 rc4_key" % (len(ct), len(ks)))
        pt = bytes(a ^ b for a, b in zip(ct, ks))
    text = pt.decode("utf-8", "replace")
    m = re.search(r'"kduss"\s*:\s*"([^"]+)"', text)
    if not m:
        raise UpstreamError(f"登录响应解密结果异常: {text[:200]}")
    return m.group(1)


def do_login(cfg: dict, phone: str | None = None, password: str | None = None) -> str:
    """账号密码登录 → 返回新 kduss，并写回 cfg（调用方负责持久化）"""
    acct = cfg.get("account", {})
    phone = phone if phone is not None else acct.get("phone", "")
    password = password if password is not None else acct.get("password", "")
    if not phone or not password:
        raise UpstreamError("未配置账号密码，无法登录")
    ph, pw = encrypt_login_fields(cfg, phone, password)
    p = build_params(cfg, {
        "phone": ph, "password": pw, "idfa": "",
        "yongsterStatus": "0", "canDegradeAntispam": "1",
    })
    txt = upstream_post(cfg, "/session/submit/loginv2", p, for_login=True)
    obj = json.loads(txt)
    if obj.get("errNo") != 0:
        raise UpstreamError(f"登录失败: {obj.get('errstr')} / {txt[:200]}")
    blob = (obj.get("data") or {}).get("data")
    if not blob:
        raise UpstreamError(f"登录响应无 data.data: {txt[:200]}")
    kduss = decrypt_login_blob(cfg, blob)
    cfg["kduss"] = kduss
    return kduss


# ---------------------------------------------------------------- 配置

def _deep_merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def frozen_root() -> str | None:
    """PyInstaller onefile 时返回 exe 所在目录，便于用户就地改配置。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return None


def config_path() -> str:
    candidates = [os.environ.get("KDPROXY_CONFIG"), "config.json"]
    root = frozen_root()
    if root:
        candidates.append(os.path.join(root, "config.json"))   # exe 同目录优先覆盖
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "config.json"))              # 内嵌默认值
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return "config.json"


def load_config(path: str | None = None) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    path = path or config_path()
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            _deep_merge(cfg, json.load(f))
    # runtime.json 优先级最高（登录刷新写入，不污染主配置）
    rt = runtime_path()
    if os.path.isfile(rt):
        try:
            with open(rt, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and saved.get("kduss"):
                cfg["kduss"] = saved["kduss"]
        except Exception:
            pass
    return cfg


def runtime_path() -> str:
    if os.environ.get("KDPROXY_RUNTIME"):
        return os.environ["KDPROXY_RUNTIME"]
    root = frozen_root()
    if root:
        return os.path.join(root, "runtime.json")
    return "runtime.json"


def save_runtime(cfg: dict, path: str | None = None) -> bool:
    """把登录刷新结果落盘，下次启动优先读取。

    优先写 KDPROXY_RUNTIME（测试用），PyInstaller 下写 exe 同目录，
    避免写到只读的 _MEIPASS 或意外的当前目录。
    """
    path = path or runtime_path()
    try:
        data = {
            "kduss": cfg.get("kduss", ""),
            "updated_at": int(time.time()),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"
