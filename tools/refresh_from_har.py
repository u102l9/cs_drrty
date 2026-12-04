#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键从新抓包 HAR 刷新登录态 + 推导 RC4 keystream。

登录态过期 / 换设备后：重新抓一次包（含一次账号密码登录），
跑这个脚本即可，不用手抄任何字段、不用重启服务也能继续用。

    python tools/refresh_from_har.py /path/to/ProxyPin.har
    python tools/refresh_from_har.py a.har --config config.json --no-write  # 只看不写

做了四件事：
  1. 从 /kdchat/* 请求里提取 cuid / token / did / adid / KDUSS /
     dp-ticket / User-Agent / referer / 公共参数
  2. 用抓包里的 sign 复算，确认设备签名密钥（g / md5_key）仍然有效
  3. 从 /session/submit/loginv2 的密文 + 已知 KDUSS 反推 RC4 keystream
     —— 这正是「账号密码登录自动刷新 KDUSS」能闭环的原因
  4. 深度合并回 config.json（保留 api_key / account / 端口等本地设置）

仅用于个人协议学习与自用，请遵守快对作业/作业帮用户协议。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from urllib.parse import parse_qsl, unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import kdcore  # noqa: E402

PLAIN_PREFIX = b'{"kduss":"'
PLAIN_SUFFIX = b'"}'


def log(*a):
    print(*a, flush=True)


def headers_of(entry):
    """ProxyPin 会把 Cookie 拆成多条同名 header，必须合并，否则丢 KDUSS。"""
    out = {}
    for h in entry["request"].get("headers", []):
        n, v = h["name"].lower(), h["value"]
        if n == "cookie" and n in out:
            out[n] = out[n] + "; " + v
        else:
            out[n] = v
    return out


def cookie_map(h):
    out = {}
    for part in (h.get("cookie") or "").split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            out[k] = unquote(v)
    # HAR 有时把同名 header 拆成多条，尽量兼容
    return out


def parse_har(path):
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    return d["log"]["entries"]


def pick_chat_entry(entries):
    """优先 /kdchat/api/ask，其次 create，取参数最全的一条。"""
    for suffix in ("/kdchat/api/ask", "/kdchat/agent/ask", "/kdchat/api/create"):
        for e in entries:
            if e["request"]["url"].endswith(suffix):
                return e
    return None


def params_of(entry):
    txt = (entry["request"].get("postData") or {}).get("text", "") or ""
    return dict(parse_qsl(txt, keep_blank_values=True))


def login_blob(entries):
    for e in entries:
        if "loginv2" not in e["request"]["url"]:
            continue
        body = (e["response"].get("content") or {}).get("text", "") or ""
        try:
            j = json.loads(body)
        except Exception:
            continue
        blob = (j.get("data") or {}).get("data")
        if blob and j.get("errNo") == 0:
            return blob
    return None


def login_ticket(entries):
    """登录请求用的是另一张 dp-ticket，与 /kdchat/* 的不同。"""
    for e in entries:
        if "loginv2" in e["request"]["url"]:
            t = headers_of(e).get("dp-ticket", "")
            if t:
                return t
    return ""


def derive_keystream(blob, kduss):
    """已知明文攻击：pt = {"kduss":"<KDUSS>"}，ks = ct XOR pt。

    RC4 是流密码，key 由设备级常量派生（nativeGetKey 的输入只有
    versionCode + g + APK 签名，没有 nonce），因此同一设备跨登录
    keystream 前缀固定，一次推导即可长期复用。
    """
    ct = base64.b64decode(blob)
    pt = PLAIN_PREFIX + kduss.encode("utf-8") + PLAIN_SUFFIX
    if len(ct) < len(pt):
        raise ValueError(
            "密文 %d 字节 < 预期明文 %d 字节，响应格式可能变了；"
            "请在手机 Hook nativeGetKey 把返回值填到 config.json 的 rc4_key" % (len(ct), len(pt)))
    ks = bytes(a ^ b for a, b in zip(ct, pt))
    # 回代校验
    back = bytes(a ^ b for a, b in zip(ct[:len(pt)], ks))
    if back != pt:
        raise ValueError("keystream 回代校验失败")
    return ks[:len(pt)], len(ct)


def verify_sign(entries, cfg):
    """用抓包里的真实 sign 确认设备密钥没变。"""
    probe = dict(cfg)
    ok = tot = 0
    for e in entries:
        u = e["request"]["url"]
        if "/kdchat/" not in u:
            continue
        p = params_of(e)
        if "sign" not in p:
            continue
        got = p.pop("sign")
        _, b64 = kdcore.sign_material(p)
        tot += 1
        ok += kdcore.calc_sign(b64, probe) == got
    return ok, tot


def main():
    ap = argparse.ArgumentParser(description="从 HAR 刷新快对反代登录态")
    ap.add_argument("har", help="ProxyPin / Charles 导出的 .har 或 .har.txt")
    ap.add_argument("--config", default=os.path.join(ROOT, "config.json"))
    ap.add_argument("--no-write", action="store_true", help="只打印，不写回")
    a = ap.parse_args()

    if not os.path.isfile(a.har):
        log("[!] 找不到 HAR:", a.har)
        return 1
    entries = parse_har(a.har)
    log("HAR 条目:", len(entries))

    chat = pick_chat_entry(entries)
    if not chat:
        log("[!] 没找到 /kdchat/* 请求，无法提取登录态")
        return 1
    h = headers_of(chat)
    p = params_of(chat)
    ck = cookie_map(h)

    with open(a.config, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    # ---- 1. 登录态与公共参数 ----
    fields = {
        "device.cuid": p.get("cuid") or ck.get("cuid") or "",
        "device.did": p.get("did") or h.get("zyb-did") or "",
        "device.adid": p.get("adid") or h.get("zyb-adid") or "",
        "device.token": p.get("token") or "",
        "device.grade": p.get("digGrade") or p.get("grade") or "",
        "device.vc": p.get("vc") or "",
        "device.vcname": p.get("vcname") or "",
        "device.feVc": p.get("feVc") or "",
        "device.appId": p.get("appId") or "scancode",
        "device.pkgName": p.get("pkgName") or "com.kuaiduizuoye.scan",
        "device.brand": p.get("brand") or "",
        "device.device": p.get("device") or "",
        "device.phoneDevice": p.get("phoneDevice") or "",
        "device.osVersion": p.get("osVersion") or "",
        "device.sdk": p.get("sdk") or "",
        "device.channel": p.get("channel") or "",
        "device.operatorid": p.get("operatorid") or "",
        "device.identityIdV2": p.get("identityIdV2") or "",
        "device.abis": p.get("abis") or "",
        "device.appBit": p.get("appBit") or "",
        "device.isPad": p.get("isPad") or "",
        "device.nt": p.get("nt") or "",
        "device.occupationType": p.get("occupationType") or "",
        "kakorrhaphiophobia": p.get("kakorrhaphiophobia") or "",
        "dp_ticket": h.get("dp-ticket") or "",
        "login_dp_ticket": login_ticket(entries),
        "user_agent": h.get("user-agent") or "",
        "referer": h.get("referer") or "",
        "kduss": ck.get("KDUSS") or "",
    }
    changed = []
    for dotted, val in fields.items():
        if not val:
            continue
        node, key = (dotted.split(".", 1) + [None])[:2] if "." in dotted else (None, dotted)
        old = (cfg.get(node, {}) or {}).get(key) if node else cfg.get(key)
        if old != val:
            changed.append("%s: %s -> %s" % (
                dotted, (str(old)[:24] + "...") if old and len(str(old)) > 28 else old,
                (val[:24] + "...") if len(val) > 28 else val))
        if node:
            cfg.setdefault(node, {})[key] = val
        else:
            cfg[key] = val

    log("\n[1] 登录态 / 公共参数，变更 %d 项" % len(changed))
    for c in changed:
        log("   ", c)
    if not cfg.get("kduss"):
        log("[!] 未取到 KDUSS（请确认抓包里 /kdchat/* 请求带 Cookie）")
        return 1

    # ---- 2. 签名密钥仍有效？ ----
    ok, tot = verify_sign(entries, cfg)
    log("\n[2] sign 复算: %d/%d %s" % (ok, tot, "✓ 设备密钥未变" if tot and ok == tot else "✗ 需重取 g"))
    if tot and ok != tot:
        log("    设备签名密钥变了：在手机上跑 tools/get_g.sh，把 g_hex / md5_key 填回 config.json")

    # ---- 3. RC4 keystream ----
    blob = login_blob(entries)
    log("\n[3] 登录响应密文:", "找到" if blob else "本次抓包没有（保留原有 keystream）")
    if blob:
        try:
            ks, ct_len = derive_keystream(blob, cfg["kduss"])
            cfg["rc4_keystream_hex"] = ks.hex()
            # 立刻用 kdcore 自己的解密器交叉验证
            probe = json.loads(json.dumps(cfg))
            got = kdcore.decrypt_login_blob(probe, blob)
            log("    keystream %d 字节，ct %d 字节，回解 KDUSS=%s... %s" % (
                len(ks), ct_len, got[:12], "✓" if got == cfg["kduss"] else "✗"))
            if ct_len > len(ks):
                log("    [!] 响应比已知明文长 %d 字节，多出的字段解不了；" % (ct_len - len(ks)))
                log("        若以后响应格式变化，请 Hook nativeGetKey 填 rc4_key")
        except Exception as e:
            log("    [!] 推导失败:", e)

    # ---- 4. 写回 ----
    if a.no_write:
        log("\n[4] --no-write，未落盘")
    else:
        with open(a.config, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.write("\n")
        log("\n[4] 已写回", a.config)
        log("    服务无需重启：POST /v1/runtime 传同样字段即可热更新")

    # 顺带把 Cookie 里的 KDUSS 与 config 一致性再确认一次
    log("\n完成。KDUSS 前缀 =", cfg["kduss"][:16] + "...",
        "| keystream =", len(cfg.get("rc4_keystream_hex", "")) // 2, "字节")
    return 0


if __name__ == "__main__":
    sys.exit(main())
