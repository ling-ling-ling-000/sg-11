# -*- coding: utf-8 -*-
"""诊断 headless 模式下：进后台→切店→导航 各阶段页面状态"""
import sys
import os
import time
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

from collectors.base import create_browser_context
from collectors.shop_manager import switch_shop

AUTH = os.path.join(BASE, "storage", "auth_上官.json")
SHOP = {"name": "回力轩艾专卖店", "shop_id": ""}

p, browser, context, page = create_browser_context(AUTH, headless=True)
try:
    # ① 进后台
    page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
              wait_until="domcontentloaded", timeout=45000)
    time.sleep(8)
    print(f"① 进后台 URL: {page.url[:80]}")
    body = page.inner_text("body")
    print(f"   登录态: {'login' not in page.url}")
    print(f"   body 前200字: {body[:200].replace(chr(10), ' ')}")
    print(f"   含「账单管理」: {'账单管理' in body}")

    # ② 切店
    print("\n② 切店到回力轩艾...")
    try:
        switch_shop(page, SHOP)
        print(f"   切店后 URL: {page.url[:80]}")
        print(f"   shop_id: {SHOP.get('shop_id')}")
    except Exception as e:
        print(f"   切店失败: {e}")
    time.sleep(4)
    body2 = page.inner_text("body")
    print(f"   切店后 body 前200字: {body2[:200].replace(chr(10), ' ')}")
    print(f"   含「账单管理」: {'账单管理' in body2}")
    try:
        page.screenshot(path="output/probe/real/diag_headless_after_switch.png")
        print("   截图: output/probe/real/diag_headless_after_switch.png")
    except Exception as e:
        print(f"   截图失败: {e}")

    # ③ 导航
    print("\n③ 点击「账单管理」...")
    from collectors.bill_nav import open_bill_manage, FUND_BILL_TAB_TXT
    try:
        bp = open_bill_manage(page)
        print(f"   账单管理打开, URL: {bp.url[:80]}")
    except Exception as e:
        print(f"   打开失败: {str(e)[:120]}")
finally:
    browser.close()
    p.stop()
