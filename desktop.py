#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pywebview 桌面窗口：把 Flask 界面包成原生 macOS 窗口（双击运行版）。

启动方式：
    .venv/bin/python desktop.py
打包后：
    双击 dist/报销凭证归集.app
"""
import os
import sys
import time
import threading
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import webview
from web.app import app, _free_port


def _wait_url(url: str, tries: int = 50):
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except Exception:
            time.sleep(0.2)
    return False


def main():
    port = _free_port()
    url = f"http://127.0.0.1:{port}"

    # 后台跑 Flask
    server = threading.Thread(
        target=lambda: app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=False),
        daemon=True,
    )
    server.start()

    if not _wait_url(url):
        print("❌ Flask 启动失败", file=sys.stderr)
        sys.exit(1)

    webview.create_window("报销凭证归集", url, width=1280, height=840, min_size=(900, 600))
    webview.start()


if __name__ == "__main__":
    main()
