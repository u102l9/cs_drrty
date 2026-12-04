"""快对 AI 签名与登录字段加密。

sign  = md5("8&%d*[" + md5(g) + "]@" + Base64(sorted("k=v"...)))
登录 password = CustomBase64(RC4(cuid, utf8(password)))
登录 phone    = CustomBase64(utf8(phone 去空格))     （仅数字时）
"""
from __future__ import annotations

import base64
import hashlib
import time
from urllib.parse import quote

# 自定义 Base64 字母表（classes6.dex Lyr/b$b.<clinit>）
B64_ALPHABET = "BvDzrt4PE3ykMuGFa92whK1-l5CS0bR8nmH_ciZIedLsUTOfqVgWAXjNJ76QopxY"
_B64_INDEX = {c: i for i, c in enumerate(B64_ALPHABET)}


def b64_custom_encode(data: bytes) -> str:
    bits = "".join(f"{b:08b}" for b in data)
    while len(bits) % 6:
        bits += "0"
    out = "".join(B64_ALPHABET[int(bits[i:i + 6], 2)] for i in range(0, len(bits), 6))
    return out + "=" * ((-len(out)) % 4)


def b64_custom_decode(text: str) -> bytes:
    s = text.rstrip("=")
    bits = "".join(f"{_B64_INDEX[c]:06b}" for c in s)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits) // 8 * 8, 8))


def rc4(key: bytes, data: bytes) -> bytes:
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


def encrypt_login_password(password: str, cuid: str) -> str:
    """Lul/b.e() → RC4(BaseApplication.g()=cuid) → 自定义 Base64。"""
    return b64_custom_encode(rc4(cuid.encode(), password.encode()))


def encrypt_login_phone(phone: str) -> str:
    """Lul/b.f() → 去空格 → 自定义 Base64（非数字时原样返回）。"""
    p = phone.replace(" ", "")
    if not p or not p.isdigit():
        return p
    return b64_custom_encode(p.encode())


def sign_material(params: dict[str, str]) -> tuple[str, str]:
    """按 Java String 自然序排列 "k=v" 后拼接，返回 (原文, Base64)。

    注意：排序对象是整串 "key=value"，不是 key；sign 自身不参与。
    """
    p = {k: v for k, v in params.items() if k != "sign"}
    raw = "".join(sorted(f"{k}={v}" for k, v in p.items()))
    b64 = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    return raw, b64


def calc_sign(b64: str, M: str) -> str:
    """M = md5(g)，g 为设备级 10 字符常量。"""
    return hashlib.md5(f"8&%d*[{M}]@{b64}".encode("utf-8")).hexdigest()


def M_from_g(g: str | None = None, g_hex: str | None = None, md5_key: str | None = None) -> str:
    if md5_key:
        return md5_key
    if g_hex:
        return hashlib.md5(bytes.fromhex(g_hex)).hexdigest()
    if g:
        return hashlib.md5(g.encode()).hexdigest()
    raise ValueError("缺少签名密钥：需配置 g / g_hex / md5_key 之一")


def url_encode_value(v: str) -> str:
    """form-urlencoded 编码，与 Java URLEncoder 对 ASCII 一致。"""
    return quote(str(v), safe="-_.~")
