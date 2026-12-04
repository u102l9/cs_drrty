"""运行时配置：优先读同目录 runtime.json，支持环境变量与 /api/runtime 热更新。"""
from __future__ import annotations

import copy
import json
import os
import secrets
import sys
import threading
from pathlib import Path

DEFAULT: dict = {
    # ---- 服务 ----
    "host": "0.0.0.0",          # 0.0.0.0 = 本机 + 局域网
    "port": 8787,
    "api_keys": ["kd-change-me-2026"],   # 反代 API 密钥，务必修改
    # ---- 签名（设备级常量，重新登录也不会变）----
    "g": "ZNCGmFaRcg",
    "g_hex": "5a4e43476d4661526367",
    "md5_key": "b40e9c9bb93ed859393b6096ab2edf19",
    # ---- 冷启动参数 ----
    # 实为 SystemClock.elapsedRealtime()，App 每次启动取一次并缓存。
    # sign 已覆盖该字段，服务端不校验其绝对值，锁定抓包原值最稳。
    "kakorrhaphiophobia": "16765599",
    # ---- 设备身份 ----
    "cuid": "80467AD9D3BD8ADC9E489E6361CFC1C4|0",
    "did": "051da0484ae00002841c9900400000a5",
    "adid": "40250e9c48340ccdd9b2a1d8bacdd88b6b6e7b02",
    "token": "1_XPXQH3c5HRPtFHkSwi3sCCURmT25QfxM",
    "kduss": "WumwZQ2NZz2RdRrwXsLrojLVvTe7CGB-N9BoBqNn_0HW2_8qFwf5rUEznQtyVguW",
    "dp_ticket": "",
    "user_agent": "",
    "referer": "https://www.kuaiduizuoye.com/static/hy/kd-tools/ai-home-page-3ec477b0-hycache.html",
    # ---- 模型行为 ----
    "agent_id": "100055",
    "grade": "81",
    "think_enabled": False,       # 深度思考（reasoningContent）
    "search_enabled": False,      # 联网搜索
    "mode": "home",               # home=/kdchat/api/ask  agent=/kdchat/agent/ask
    # ---- 账号密码登录（实验，详见 README）----
    "login_rc4_key": "",          # 设备级响应解密密钥，留空则无法自动取回 KDUSS
    "login_phone": "",
    "login_password": "",
}

DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 17; PLR110 Build/CP2A.260605.016; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/144.0.7559.132 "
    "Mobile Safari/537.36 scancode_vc/1750 scancode_vcname/7.3.2 "
    "scancode_cuid/{cuid} scancode_token/{token} scancode_channel/baiduzhushou "
    "pad/0 HyAppName/scancode HySdkVer/1.0.14-beta14 SubAppId/scancode "
    "zyb_jsBridge/1 jsBridge_jsInterface/1 jsBridge_isNewJsBridge/1 "
    "jsBridge_vc/3.0.7 jsBridge_os_version/17"
)

_LOCK = threading.Lock()
_CFG: dict = {}


def _config_path() -> Path:
    env = os.environ.get("KDPROXY_CONFIG")
    if env:
        return Path(env)
    # PyInstaller onefile：exe 同目录优先，便于用户直接改 json
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "runtime.json"
    return Path(__file__).resolve().parent.parent / "runtime.json"


def load() -> dict:
    global _CFG
    cfg = copy.deepcopy(DEFAULT)
    p = _config_path()
    if p.exists():
        try:
            cfg.update(json.loads(p.read_text("utf-8")))
        except Exception as e:
            print(f"[warn] runtime.json 读取失败({e})，使用内置默认", file=sys.stderr)
    if not cfg.get("api_keys"):
        cfg["api_keys"] = ["kd-" + secrets.token_hex(8)]
    _CFG = cfg
    return cfg


def get() -> dict:
    if not _CFG:
        return load()
    return _CFG


def update(patch: dict) -> dict:
    """热更新并落盘。只接受已知键，避免误写入无关字段。"""
    with _LOCK:
        for k, v in patch.items():
            if k in DEFAULT:
                _CFG[k] = v
        p = _config_path()
        try:
            p.write_text(json.dumps(_CFG, ensure_ascii=False, indent=2) + "\n", "utf-8")
        except Exception as e:
            print(f"[warn] runtime.json 写入失败: {e}", file=sys.stderr)
        return copy.deepcopy(_CFG)


def public_view() -> dict:
    """给 /api/runtime GET 用，隐去敏感值。"""
    c = get()
    hide = ("kduss", "token", "dp_ticket", "login_password", "md5_key", "g", "g_hex")
    return {k: ("***" if k in hide and c.get(k) else c.get(k)) for k in c}


def ua(cfg: dict | None = None) -> str:
    c = cfg or get()
    tpl = c.get("user_agent") or DEFAULT_UA
    try:
        return tpl.format(cuid=c["cuid"], token=c["token"])
    except Exception:
        return tpl
