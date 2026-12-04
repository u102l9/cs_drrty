#!/usr/bin/env python3
"""把根目录的 Python 核心 / 配置 / 静态页同步进 Android 模块（Chaquopy 打包用）。

修改 kdcore.py、kdserver.py、kdmain.py、config.json、static/ 后，
在构建 APK 前运行一次：python sync_android.py
GitHub Actions 的 android-apk job 会自动调用。
"""
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
PY_DIR = os.path.join(ROOT, "android", "app", "src", "main", "python")
ASSET_DIR = os.path.join(ROOT, "android", "app", "src", "main", "assets")

FILES = ["kdcore.py", "kdserver.py", "kdmain.py"]


def main():
    os.makedirs(PY_DIR, exist_ok=True)
    os.makedirs(ASSET_DIR, exist_ok=True)
    os.makedirs(os.path.join(PY_DIR, "static"), exist_ok=True)

    # 用 copyfile（不复制 mtime），避免部分沙盒/只读文件系统 utime 受限
    for f in FILES:
        shutil.copyfile(os.path.join(ROOT, f), os.path.join(PY_DIR, f))
        print("[sync] python/%s" % f)

    html_path = os.path.join(ROOT, "static", "index.html")
    shutil.copyfile(html_path, os.path.join(PY_DIR, "static", "index.html"))
    print("[sync] python/static/index.html")

    # Chaquopy 里 __file__ 指向 APK assets，不是真实路径，open() 读不到
    # static/index.html。把同一份 HTML 编成 Python 字符串常量，
    # kdserver._serve_static() 会优先读文件、读不到时回退到这个常量。
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()
    with open(os.path.join(PY_DIR, "static_page.py"), "w", encoding="utf-8") as f:
        f.write("# -*- coding: utf-8 -*-\n")
        f.write("# 由 sync_android.py 自动生成，请勿手改。\n")
        f.write("# 供 Chaquopy(Android) 环境下 kdserver._serve_static() 兜底使用。\n")
        f.write("INDEX_HTML = " + repr(html) + "\n")
    print("[sync] python/static_page.py  (%d 字符 HTML 常量)" % len(html))

    shutil.copyfile(os.path.join(ROOT, "config.json"),
                    os.path.join(ASSET_DIR, "config.json"))
    print("[sync] assets/config.json")

    # Chaquopy 会把 src/main/python 下的非 .py 资源一起打进包，
    # 同时给 kdserver 一个可用的 static 目录（相对于 kdserver.py）
    print("[sync] done")


if __name__ == "__main__":
    main()
