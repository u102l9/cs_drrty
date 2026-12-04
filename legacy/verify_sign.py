#!/usr/bin/env python3
"""用抓包里的真实 sign 校验算法。

    python verify_sign.py                       # 自动找 /data/inputs 下的 HAR
    python verify_sign.py a.har b.har           # 指定文件
    python verify_sign.py 5a4e43476d4661526367  # 直接给 g_hex
"""
from __future__ import annotations

import base64
import glob
import hashlib
import json
import os
import sys
from urllib.parse import parse_qsl, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kdproxy import crypto  # noqa: E402

M = crypto.M_from_g(g_hex="5a4e43476d4661526367")


def check_har(path: str) -> tuple[int, int]:
    d = json.load(open(path, encoding="utf-8"))
    ok = tot = 0
    for e in d["log"]["entries"]:
        path = urlparse(e["request"]["url"]).path
        if not path.startswith("/kdchat/"):
            continue          # /abengine 等业务使用另一套签名规则，不在本项目范围
        pd = e["request"].get("postData", {})
        text = pd.get("text", "")
        if "sign=" not in text or "kakorrhaphiophobia=" not in text:
            continue
        p = dict(parse_qsl(text, keep_blank_values=True))
        expect = p.get("sign")
        if not expect:
            continue
        _, b64 = crypto.sign_material(p)
        got = crypto.calc_sign(b64, M)
        tot += 1
        ok += got == expect
        if got != expect:
            print("  FAIL", urlparse(e["request"]["url"]).path, expect, got)
    return ok, tot


def main():
    args = sys.argv[1:]
    hars = [a for a in args if not (len(a) == 20 and all(c in "0123456789abcdef" for c in a))]
    if args and len(args) == 1 and len(args[0]) == 20 and all(c in "0123456789abcdef" for c in args[0]):
        global M
        M = crypto.M_from_g(g_hex=args[0])
        hars = []
    if not hars:
        hars = sorted(glob.glob("/data/inputs/ProxyPin*.har*"))
    if not hars:
        print("未找到 HAR；用法: python verify_sign.py <har文件或g_hex>")
        return 1
    print(f"使用 M = {M}\n")
    O = T = 0
    for h in hars:
        o, t = check_har(h)
        O += o; T += t
        print(f"{os.path.basename(h):42s} {o}/{t}")
    print(f"\n合计 {O}/{T} —— {'全部命中 ✓' if O == T and T else '存在不匹配 ✗'}")
    return 0 if O == T and T else 1


if __name__ == "__main__":
    sys.exit(main())
