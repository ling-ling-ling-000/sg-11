# -*- coding: utf-8 -*-
"""
通过 CDP 给受控浏览器设置下载保存路径（Browser.setDownloadBehavior）
不改浏览器窗口，不重启。之后点击下载按钮时文件会保存到指定目录。

使用：python set_download_dir_9222.py
"""
import sys
import os

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

DOWNLOAD_DIR = os.path.join(BASE, "output", "probe", "real")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

from playwright.sync_api import sync_playwright

p = sync_playwright().start()
try:
    browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
    ctx = browser.contexts[0]
    done = 0
    for pg in ctx.pages:
        try:
            session = ctx.new_cdp_session(pg)
            session.send("Browser.setDownloadBehavior", {
                "behavior": "allow",
                "downloadPath": DOWNLOAD_DIR,
                "eventsEnabled": True,
            })
            done += 1
        except Exception as e:
            print(f"  page {pg.url[:40]} 设置失败: {str(e)[:80]}")
    print(f"✅ 已为 {done} 个页面设置下载目录: {DOWNLOAD_DIR}")
    browser.close()
except Exception as e:
    print(f"❌ 设置失败: {e}")
finally:
    p.stop()
