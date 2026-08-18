# -*- coding: utf-8 -*-
"""
通过 9222 调试端口保存当前受控浏览器的登录态（不动浏览器窗口，仅断开连接）。
使用：python save_auth_from_9222.py 上官
"""
import sys
import os
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")

from playwright.sync_api import sync_playwright

p = sync_playwright().start()
try:
    browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
    ctx = browser.contexts[0]
    # 确认已登录（URL 非 login）再保存
    logged_in = False
    for pg in ctx.pages:
        try:
            if "login" not in pg.url:
                logged_in = True
                break
        except Exception:
            continue
    if not logged_in:
        print("⚠️ 未检测到已登录页面，不保存（避免覆盖有效登录态）")
    else:
        ctx.storage_state(path=AUTH)
        print(f"✅ ��录态已保存: {AUTH}（{os.path.getsize(AUTH)} 字节）")
    browser.close()  # 仅断开 CDP 连接，浏览器窗口保持打开
    print("CDP 连接已断开（浏览器窗口未动）")
except Exception as e:
    print(f"❌ 保存失败: {e}")
finally:
    p.stop()
