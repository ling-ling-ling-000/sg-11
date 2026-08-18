# open_browser_wait.py — 仅打开采集浏览器等待扫码登录（不做任何其他操作）
# ============================================================
# 用途：按用户要求，只打开带账号登录态的浏览器供手动扫码登录；
#       登录后不执行任何自动化操作、不关闭浏览器；
#       浏览器窗口由用户手动关闭，窗口关闭后本脚本自动退出。
# 用法：python open_browser_wait.py 账号名
# ============================================================

import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")

print(f"[{time.strftime('%H:%M:%S')}] 账号: {ACCOUNT} | 打开浏览器等待扫码登录...")
print(f"[{time.strftime('%H:%M:%S')}] 登录完成后本浏览器保持打开，不做任何操作；关闭浏览器窗口即可退出。", flush=True)

from playwright.sync_api import sync_playwright

p = sync_playwright().start()
browser = p.chromium.launch(headless=False, slow_mo=300)
context = browser.new_context(
    storage_state=AUTH if os.path.exists(AUTH) else None,
    viewport={"width": 1440, "height": 900},
    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)
page = context.new_page()
page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
          wait_until="domcontentloaded", timeout=45000)
print(f"[{time.strftime('%H:%M:%S')}] 已打开抖店后台页面，请扫码登录（登录后无需任何操作）。", flush=True)

# 保持进程存活：仅等待浏览器窗口被用户关闭，期间不做任何操作
try:
    page.wait_for_event("close", timeout=None)
except Exception:
    pass
try:
    browser.close()
except Exception:
    pass
try:
    p.stop()
except Exception:
    pass
print(f"[{time.strftime('%H:%M:%S')}] 浏览器已由用户关闭，脚本退出（未执行任何其他操作）。")
