#!/usr/bin/env python3
"""
用 ProxyPin HAR 里的真实 sign 样本验证 sign 算法与 M。
用法:
    python3 verify_sign.py <M的32位hex>
    python3 verify_sign.py <M> /path/to/xxx.har.txt
命中 11/11 说明 PC 可离线算 sign，可以直接填进 runtime.json 的 md5_key。
"""
import sys, json, urllib.parse, base64, hashlib, os

PREFIX, SUFFIX = "8&%d*[", "]@"

def rebuild(body):
    p = dict(urllib.parse.parse_qsl(body, keep_blank_values=True))
    p.pop("sign", None)
    raw = "".join(sorted(f"{k}={v}" for k, v in p.items()))
    return raw, base64.b64encode(raw.encode("utf-8")).decode()

def main():
    if len(sys.argv) < 2:
        print(__doc__); return 1
    arg = sys.argv[1].strip()
    # 支持三种传参：32位hex=M / 20位hex=g / 10个ASCII字符=g
    if len(arg) == 32:
        M, note = arg.lower(), "直接 M"
    elif len(arg) == 20:
        try:
            M, note = hashlib.md5(bytes.fromhex(arg)).hexdigest(), f"由 g_hex={arg} 算出"
        except ValueError:
            print("20位参数不是合法 hex"); return 1
    else:
        M, note = hashlib.md5(arg.encode()).hexdigest(), f"由 g='{arg}' 算出"
    print(f"使用 M = {M}  ({note})")
    har = sys.argv[2] if len(sys.argv) > 2 else "/data/inputs/ProxyPin12-4_21_53_29.har.txt"
    if not os.path.exists(har):
        print("找不到 HAR:", har); return 1
    d = json.load(open(har))
    rows = []
    for e in d["log"]["entries"]:
        u = e["request"]["url"]
        if "/kdchat/" not in u or not e["request"].get("postData", {}).get("text"):
            continue
        p = dict(urllib.parse.parse_qsl(e["request"]["postData"]["text"], keep_blank_values=True))
        if "sign" in p:
            _, b = rebuild(e["request"]["postData"]["text"])
            rows.append((u.split("/kdchat/")[1], p["sign"], b))
    ok = 0
    for name, sign, b64 in rows:
        got = hashlib.md5((PREFIX + M + SUFFIX + b64).encode()).hexdigest()
        flag = "OK " if got == sign else "FAIL"
        ok += got == sign
        print(f"{flag} {name:28s} 期望={sign}  实算={got}")
    print(f"\n命中 {ok}/{len(rows)}")
    print("全部命中 → 把该 M 填入 runtime.json 的 md5_key，server.py 即可纯 PC 直连")
    return 0 if ok == len(rows) else 2

if __name__ == "__main__":
    sys.exit(main())
