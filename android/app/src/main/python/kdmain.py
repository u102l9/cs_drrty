# -*- coding: utf-8 -*-
"""快对 AI 端口反代 · 启动入口（Windows exe / Android Chaquopy / 直接 python 通用）"""
import json
import os
import sys
import threading
import time

import kdcore
import kdserver


def banner(cfg):
    key = cfg.get("api_key") or "(未设置，鉴权关闭)"
    port = cfg.get("port", 8787)
    host = cfg.get("host", "0.0.0.0")
    ip = kdcore.local_ip()
    print("=" * 62)
    print("  快对 AI 端口反代  KdProxy v1.0")
    print("=" * 62)
    print(f"  本机      : http://127.0.0.1:{port}")
    print(f"  局域网    : http://{ip}:{port}")
    print(f"  上游      : {cfg.get('upstream')}")
    print(f"  API Key   : {key}")
    print(f"  登录态    : {'已内置 KDUSS' if cfg.get('kduss') else '未设置（先登录或热更新）'}")
    print(f"  做题台    : http://127.0.0.1:{port}/")
    print(f"  OpenAI端点: http://127.0.0.1:{port}/v1/chat/completions")
    print("=" * 62)
    print("  Ctrl+C 停止\n", flush=True)


def _relogin_loop(cfg: dict, interval: int):
    """后台定时重登，让 KDUSS 自动保鲜，不用再手动抓包。"""
    interval = max(300, int(interval))
    while True:
        time.sleep(interval)
        try:
            k = kdcore.do_login(cfg)
            kdserver.update_runtime({"kduss": k})
            print(f"[+] 定时重登成功，KDUSS={k[:12]}...", flush=True)
        except Exception as e:
            # 失败不退出、不改现有登录态，下一轮再试
            print(f"[!] 定时重登失败（沿用现有登录态）: {e}", flush=True)


def prepare(cfg: dict) -> dict:
    # 环境变量优先级最高，方便 exe / Android 传参
    if os.environ.get("KDPROXY_PORT"):
        cfg["port"] = int(os.environ["KDPROXY_PORT"])
    if os.environ.get("KDPROXY_HOST"):
        cfg["host"] = os.environ["KDPROXY_HOST"]
    if os.environ.get("KDPROXY_API_KEY"):
        cfg["api_key"] = os.environ["KDPROXY_API_KEY"]

    acct = cfg.get("account", {})
    can_login = bool(acct.get("phone") and acct.get("password"))
    if can_login and acct.get("auto_login"):
        try:
            print("[*] 自动登录中 ...", flush=True)
            k = kdcore.do_login(cfg)
            kdcore.save_runtime(cfg)
            print(f"[+] 登录成功，KDUSS={k[:12]}...", flush=True)
        except Exception as e:
            print(f"[!] 自动登录失败，继续使用内置登录态: {e}", flush=True)

    interval = int(acct.get("relogin_interval") or 0)
    if can_login and interval > 0:
        threading.Thread(target=_relogin_loop, args=(cfg, interval),
                         daemon=True, name="kd-relogin").start()
        print(f"[*] 已开启自动保鲜：每 {max(300, interval)} 秒重登一次", flush=True)
    return cfg


def start(cfg: dict | None = None):
    """供 Chaquopy 调用：后台启动，立即返回 server 对象"""
    cfg = prepare(cfg or kdcore.load_config())
    return kdserver.start_background(cfg)


def main():
    cfg = prepare(kdcore.load_config())
    banner(cfg)
    srv = kdserver.make_server(cfg)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[*] 已停止")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print("[FATAL]", e)
        # Windows 双击 exe 时不闪退
        if sys.platform == "win32":
            try:
                input("按回车退出 ...")
            except Exception:
                pass
        sys.exit(1)
