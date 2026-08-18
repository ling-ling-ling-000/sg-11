# -*- coding: utf-8 -*-
"""
诊断 9222 受控浏览器的登录态存储情况（只读，不动浏览器）
检查 cookies / localStorage / 各页 URL，判断登录态存放位置。
"""
import sys
import os
import json

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from playwright.sync_api import sync_playwright

p = sync_playwright().start()
try:
    browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
    ctx = browser.contexts[0]
    print(f"contexts: {len(browser.contexts)}, pages: {len(ctx.pages)}")
    for i, pg in enumerate(ctx.pages):
        try:
            print(f"  page{i}: {pg.url[:90]}")
        except Exception:
            print(f"  page{i}: (closed)")
    # cookies
    try:
        cks = ctx.cookies()
        print(f"\ncookies 总数: {len(cks)}")
        dom = {}
        for c in cks[:20]:
            dom[c.get("domain", "")] = dom.get(c.get("domain", ""), 0) + 1
        print(f"cookie 域名分布: {dict(list(dom.items())[:8])}")
        fxg = [c for c in cks if "jinritemai" in c.get("domain", "")]
        print(f"jinritemai cookies: {len(fxg)}")
        for c in fxg[:8]:
            print(f"    {c.get('name')[:40]} = {str(c.get('value'))[:30]}")
    except Exception as e:
        print(f"cookies 读取失败: {e}")
    # localStorage（抖店域）
    try:
        for pg in ctx.pages:
            try:
                if "jinritemai" in pg.url:
                    ls = pg.evaluate("() => { const o = {}; for (let i=0;i<localStorage.length;i++){const k=localStorage.key(i); o[k]=String(localStorage.getItem(k)).slice(0,40);} return o; }")
                    keys = list(ls.keys())
                    print(f"\nlocalStorage 键数: {len(keys)}（page: {pg.url[:60]}）")
                    for k in keys[:10]:
                        print(f"    {k[:50]} = {ls[k][:40]}")
                    break
            except Exception as e:
                print(f"  localStorage 读取失败({pg.url[:40]}): {e}")
    except Exception as e:
        print(f"localStorage 检查失败: {e}")
    browser.close()
except Exception as e:
    print(f"❌ 诊断失败: {e}")
finally:
    p.stop()
