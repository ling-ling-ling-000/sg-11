# -*- coding: utf-8 -*-
"""
监听受控浏览器的下载事件（Browser.downloadWillBegin / downloadProgress）
验证：点击下载按钮时，下载请求是否真的发出、去了哪里。
用法：先运行本脚本（监听模式），再发 frame_click 命令点下载按钮。
"""
import sys
import os
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from playwright.sync_api import sync_playwright

p = sync_playwright().start()
try:
    browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
    ctx = browser.contexts[0]
    pg = ctx.pages[0]
    session = ctx.new_cdp_session(pg)

    events = []

    def on_download_will_begin(params):
        events.append(("downloadWillBegin", params))
        print(f"🟢 downloadWillBegin: url={params.get('url','')[:100]}")
        print(f"    suggestedFilename={params.get('suggestedFilename')}")

    def on_download_progress(params):
        state = params.get("state")
        if state == "completed":
            print(f"✅ downloadProgress: completed, 已接收 {params.get('receivedBytes')} 字节")
        elif state == "canceled":
            print(f"⚠️ downloadProgress: canceled")

    session.on("Browser.downloadWillBegin", on_download_will_begin)
    session.on("Browser.downloadProgress", on_download_progress)

    print("⏳ 监听中（15 秒窗口）... 请现在触发下载点击")
    deadline = time.time() + 15
    while time.time() < deadline:
        time.sleep(0.5)
    print(f"\n捕获事件数: {len(events)}")
    if not events:
        print("未捕获到下载事件——下载请求可能未发出或被拦截")
    browser.close()
except Exception as e:
    print(f"❌ 监听失败: {e}")
finally:
    p.stop()
