# -*- coding: utf-8 -*-
"""Chaquopy 入口：由 MainActivity 调用 start(config_json) 启动反代服务。"""
import json
import os
import sys


def start(config_json=None):
    import os
    import kdcore
    import kdmain

    asset = json.loads(config_json or "{}")
    # Java 传入应用私有目录，让自动登录刷新后的 KDUSS 能跨启动持久化
    rp = asset.pop("_runtime_path", None)
    if rp:
        os.environ["KDPROXY_RUNTIME"] = rp

    cfg = kdcore.load_config()          # 默认值 + 上次落盘的运行态
    saved_kduss = cfg.get("kduss")
    kdcore._deep_merge(cfg, asset)      # assets/config.json 里的内置快照
    if saved_kduss:                     # 运行态优先，别被旧快照覆盖回去
        cfg["kduss"] = saved_kduss

    cfg["host"] = "0.0.0.0"
    cfg["port"] = int(os.environ.get("KDPROXY_PORT", "8787"))
    print("[KdProxy] starting on %s:%d" % (cfg["host"], cfg["port"]), flush=True)
    srv = kdmain.start(cfg)
    print("[KdProxy] ready, api_key=%s" % cfg.get("api_key", ""), flush=True)
    return True
