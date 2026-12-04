"""快对 kdchat 上游客户端。

!! 关键：上游不是标准 SSE !!
真实响应是「每 3 行一个事件」的行协议：
    event: response\\n
    id: 1\\n
    {"sessionId":...}\\n
    event: msg\\n
    id: 2\\n
    {"source":"kw","data":{...}}\\n
    event: close\\n
    id: N\\n
    \\n
既没有 "data: " 前缀，也没有事件间空行。直接透传给浏览器 EventSource 收不到任何东西。
本模块把它解析成结构化事件，再由 server 层转成标准 SSE / OpenAI chunk。
"""
from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from . import config, crypto

HOST = "https://www.kuaiduizuoye.com"


@dataclass
class SSEEvent:
    event: str
    payload: str
    seq: str = ""


@dataclass
class MsgChunk:
    text: str = ""
    reasoning: str = ""
    seq: int = 0
    cost_ms: int = 0


class LineProtocolParser:
    """把上游字节流增量解析成 SSEEvent。容忍 chunk 任意切分。"""

    def __init__(self) -> None:
        self._buf = ""
        self._event = ""
        self._seq = ""
        self._pending: list[SSEEvent] = []

    def _flush(self) -> None:
        if self._event:
            self._pending.append(SSEEvent(self._event, self._payload.strip(), self._seq))
        self._event, self._seq, self._payload = "", "", ""

    _payload = ""

    def feed(self, text: str) -> list[SSEEvent]:
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.rstrip("\r")
            if line.startswith("event:"):
                self._flush()
                self._event = line[6:].strip()
            elif line.startswith("id:"):
                self._seq = line[3:].strip()
            elif line.startswith("data:"):
                # 兼容少数带标准 data: 的响应
                self._payload += line[5:].strip()
            elif line.strip() == "":
                self._flush()
            else:
                self._payload += line
        out, self._pending = self._pending, []
        return out

    def finish(self) -> list[SSEEvent]:
        if self._buf.strip():
            self._payload += self._buf
            self._buf = ""
        self._flush()
        out, self._pending = self._pending, []
        return out


def parse_msg(payload: str) -> MsgChunk:
    """从 event:msg 的 payload 里取出 text / reasoningContent。"""
    try:
        outer = json.loads(payload)
        inner = json.loads(outer.get("data", {}).get("content", "{}"))
        return MsgChunk(
            text=inner.get("text", "") or "",
            reasoning=inner.get("reasoningContent", "") or "",
            seq=int(outer.get("data", {}).get("seq", 0) or 0),
            cost_ms=int(inner.get("reasoningCostTime", 0) or 0),
        )
    except Exception:
        return MsgChunk()


def base_params(extra: dict | None = None, cfg: dict | None = None) -> dict:
    c = cfg or config.get()
    p: dict[str, str] = {
        "city": "", "channel": "baiduzhushou", "appBit": "64",
        "occupationType": "0", "phoneDevice": "OP6117L1", "adid": c["adid"],
        "province": "", "osVersion": "17", "pkgName": "com.kuaiduizuoye.scan",
        "appId": "scancode", "brand": "OnePlus", "identityIdV2": "0", "area": "",
        "cuid": c["cuid"], "os": "android", "abis": "1", "vc": "1750",
        "token": c["token"], "digGrade": c["grade"], "isPad": "0",
        "vcname": "7.3.2", "sdk": "37", "device": "PLR110",
        "operatorid": "46015", "did": c["did"], "nt": "mobile",
    }
    if extra:
        p.update({k: str(v) for k, v in extra.items()})
    p["_t_"] = str(int(time.time()))
    p["kakorrhaphiophobia"] = str(c.get("kakorrhaphiophobia") or "16765599")
    _, b64 = crypto.sign_material(p)
    p["sign"] = crypto.calc_sign(b64, crypto.M_from_g(c.get("g"), c.get("g_hex"), c.get("md5_key")))
    return p


def headers(cfg: dict | None = None) -> dict:
    c = cfg or config.get()
    h = {
        "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
        "user-agent": config.ua(c),
        "cookie": f"cuid={quote(c['cuid'], safe='')}; KDUSS={c['kduss']}",
        "x-wap-proxy-cookie": "none",
        "user-agent-forbid-replace": "true",
        "referer": c.get("referer") or config.DEFAULT["referer"],
        "accept": "text/event-stream",
        "zyb-cuid": c["cuid"], "zyb-did": c["did"], "zyb-adid": c["adid"],
        "na__kf_source__": "scancode",
    }
    if c.get("dp_ticket"):
        h["dp-ticket"] = c["dp_ticket"]
    return h


def ask_params(content: str, session_id: str, cfg: dict | None = None) -> tuple[str, dict]:
    """返回 (path, params)。home 支持深度思考，agent 绑定具体智能体。"""
    c = cfg or config.get()
    think = "1" if c.get("think_enabled") else "0"
    search = "1" if c.get("search_enabled") else "0"
    if c.get("mode") == "agent":
        path = "/kdchat/agent/ask"
        extra = {
            "subjectId": "", "sid": "", "agentId": c["agent_id"],
            "searchEnabled": search, "thinkEnabled": think, "isSugContent": "0",
            "sugType": "0", "grade": c["grade"], "content": content, "feVc": "211",
            "toolType": "normal", "sessionId": session_id,
            "isHitQueryRewrite": "1", "inputType": "1", "referInfo": "",
            "from": "agent", "scene": c["agent_id"], "isKeyPointContent": "0",
            "context": "[]", "pagesearchInfo": '{"resType":0,"chatAttachInfo":""}',
        }
    else:
        path = "/kdchat/api/ask"
        extra = {
            "subjectId": "", "sid": "", "agentId": "",
            "searchEnabled": search, "thinkEnabled": think, "isSugContent": "0",
            "sugType": "0", "grade": c["grade"], "content": content, "feVc": "211",
            "toolType": "normal", "sessionId": session_id,
            "isHitQueryRewrite": "1", "inputType": "1", "referInfo": "",
            "from": "home", "scene": "", "isKeyPointContent": "0",
            "context": "[]",
        }
    return path, base_params(extra, c)


async def create_session(client: httpx.AsyncClient, cfg: dict | None = None) -> str:
    c = cfg or config.get()
    payload = base_params({"appId": "scancode", "grade": c["grade"],
                           "scene": "", "from": "", "feVc": "211"}, c)
    r = await client.post(HOST + "/kdchat/api/create", data=payload, headers=headers(c))
    r.raise_for_status()
    j = r.json()
    if j.get("errNo") != 0:
        raise RuntimeError(f"create 失败: {j.get('errstr')} (errNo={j.get('errNo')})，"
                           "登录态可能已过期，请重新抓包并 POST /api/runtime")
    return str(j["data"]["sessionId"])


async def stream_ask(client: httpx.AsyncClient, content: str, session_id: str,
                     cfg: dict | None = None) -> AsyncIterator[SSEEvent]:
    c = cfg or config.get()
    path, payload = ask_params(content, session_id, c)
    parser = LineProtocolParser()
    async with client.stream("POST", HOST + path, data=payload, headers=headers(c),
                             timeout=httpx.Timeout(300.0, connect=15.0)) as resp:
        if resp.status_code != 200:
            body = (await resp.aread())[:400].decode("utf-8", "replace")
            yield SSEEvent("error", json.dumps({"status": resp.status_code, "body": body},
                                               ensure_ascii=False))
            return
        async for chunk in resp.aiter_text():
            for ev in parser.feed(chunk):
                yield ev
    for ev in parser.finish():
        yield ev


async def login(phone: str, password: str, cfg: dict | None = None) -> dict:
    """账号密码登录（实验）。

    phone/password 的加密已完整还原；但服务端返回的 data.data 由设备级
    RC4 key 加密（nativeGetKey + APK 签名参与），纯离线无法复现，
    因此默认只返回原始密文，配置 login_rc4_key 后才尝试解密出 kduss。
    """
    c = cfg or config.get()
    enc_phone = crypto.encrypt_login_phone(phone)
    enc_pwd = crypto.encrypt_login_password(password, c["cuid"])
    payload = base_params({"phone": enc_phone, "password": enc_pwd, "idfa": "",
                           "yongsterStatus": "0", "canDegradeAntispam": "1"}, c)
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(HOST + "/session/submit/loginv2", data=payload,
                              headers=headers(c))
        j = r.json()
    out = {"errNo": j.get("errNo"), "errstr": j.get("errstr"),
           "encrypted_data": j.get("data", {}).get("data", "")}
    blob = out["encrypted_data"]
    key = c.get("login_rc4_key")
    if blob and key:
        import base64 as _b64
        import gzip
        raw = _b64.b64decode(blob)
        plain = crypto.rc4(key.encode(), raw)
        if plain[:2] == b"\x1f\x8b":
            try:
                plain = gzip.decompress(plain)
            except Exception:
                pass
        try:
            out["decrypted"] = json.loads(plain.decode("utf-8", "replace"))
        except Exception:
            out["decrypted_preview"] = plain[:200].decode("utf-8", "replace")
    else:
        out["hint"] = ("登录请求已发出并成功，但响应密文的解密密钥为设备级 native 值。"
                       "请在反代里直接配置已登录的 kduss（/api/runtime），或提供 login_rc4_key。")
    return out
