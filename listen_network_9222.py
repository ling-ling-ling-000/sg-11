# -*- coding: utf-8 -*-
"""
监听受控浏览器指定页面的网络请求（Network.requestWillBeSent）
用途：探测资金账单查询接口（点击「查询」时捕获后端 API）
用法：先运行本脚本（监听模式），再在受控浏览器点击「查询」。
"""
import sys
import os
import time
import json

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from playwright.sync_api import sync_playwright

p = sync_playwright().start()
try:
    browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
    ctx = browser.contexts[0]

    # 找目标页面（优先 fund-detail-bill，其次第一个非 chrome:// 页面）
    target = None
    for pg in ctx.pages:
        if "fund-detail-bill" in pg.url:
            target = pg
            break
    if target is None:
        for pg in ctx.pages:
            if not pg.url.startswith("chrome://"):
                target = pg
                break
    if target is None:
        print("❌ 未找到目标页面")
        browser.close()
        p.stop()
        sys.exit(1)

    print(f"🎯 监听页面: {target.url[:80]}")
    session = ctx.new_cdp_session(target)

    requests = []

    def on_request(params):
        req = params.get("request", {})
        url = req.get("url", "")
        method = req.get("method", "")
        # 过滤静态资源
        if any(x in url for x in (".js?", ".css", ".png", ".svg", ".jpg", ".woff", "verifyFp", "msToken", "a_bogus")):
            if ".js?" in url:
                return
            if "verifyFp" in url:
                return
        if method in ("POST", "GET"):
            requests.append((method, url))
            print(f"🟢 {method} {url[:200]}")
            post = req.get("postData", "")
            if post:
                print(f"   POST data: {post[:300]}")

    session.on("Network.requestWillBeSent", on_request)

    # 监听 XHR/fetch 完成（拿响应）
    responses = {}

    def on_response(params):
        rid = params.get("requestId")
        res = params.get("response", {})
        url = res.get("url", "")
        status = res.get("status")
        mime = res.get("mimeType", "")
        if status and mime and ("json" in mime or "x-www" in mime):
            responses[rid] = {"url": url, "status": status}
            print(f"📥 {status} {url[:180]} [{mime[:30]}]")

    session.on("Network.responseReceived", on_response)

    print("⏳ 监听中（45 秒窗口）... 请现在在页面触发查询")
    deadline = time.time() + 45
    while time.time() < deadline:
        time.sleep(0.5)
    print(f"\n捕获请求数: {len(requests)} | 响应数: {len(responses)}")

    # 输出汇总：接口列表
    print("\n=== 请求汇总 ===")
    for m, u in requests:
        print(f"{m} {u[:160]}")
    if not requests:
        print("(无请求捕获——查询未触发)")
    browser.close()
except Exception as e:
    print(f"❌ 监听失败: {e}")
finally:
    p.stop()
