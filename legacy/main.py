#!/usr/bin/env python3
"""打包入口：pyinstaller kuaidui-proxy.spec / python main.py --port 8787"""
from kdproxy.server import main

if __name__ == "__main__":
    main()
