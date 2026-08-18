# -*- coding: utf-8 -*-
"""
登录态检测脚本（2026-08-14 修正版）
=====================================
用途：检查 storage/auth_账号.json 登录态是否真实有效。
修正原因（2026-08-14）：旧检测只凭「URL 是否含 login + 页面前 60 字有无'扫码'」判断，
  踩过坑：SPA 页面 URL 是工作台路径但实际渲染登录界面（fxg 路由不跳转）→ 误判为有效。
修正方案：
  1. 取【完整 body 文本】检测登录页特征词（手机登录/邮箱登录/发送验证码/扫码/收不到验证码…）
  2. 登录页特征词命中 → 失效；未命中 → 再校验工作台特征（切换组织/店铺名/首页）
  3. 双特征校验 + 完整文本 → 结果与真实一致

用法：
  python auth_check.py 账号名 [账号名...]
  python auth_check.py 上官 上官-2        # 检查多个
  python auth_check.py all                # 检查 storage/ 下全部 auth_*.json
"""
import sys
import os
import json
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STORAGE = os.path.join(BASE_DIR, "storage")

# 登录页特征词（命中任一 → 未登录/失效）
LOGIN_KEYWORDS = [
    "手机登录", "邮箱登录", "发送验证码", "扫码登录", "扫码",
    "收不到验证码", "登录即代表同意", "其他登录方式", "验证码登录",
    "手机号首次登录", "登录/注册", "立即登录",
]
# 工作台特征词（命中 → 已登录；登录词全不命中且这些命中 → 有效）
WORKBENCH_KEYWORDS = [
    "切换组织", "工作台", "首页", "店铺管理", "商品", "订单", "店铺",
]


def check_auth(name, headless=True, wait=8):
    """用 headless 浏览器加载登录态访问抖商工作台，返回 (状态, 证据)"""
    from playwright.sync_api import sync_playwright

    fp = os.path.join(STORAGE, f"auth_{name}.json")
    if not os.path.exists(fp):
        return "文件缺失", f"storage/auth_{name}.json 不存在"

    p = sync_playwright().start()
    b = None
    try:
        b = p.chromium.launch(headless=headless)
        ctx = b.new_context(storage_state=fp, viewport={"width": 1280, "height": 800})
        pg = ctx.new_page()
        pg.goto("https://fxg.jinritemai.com/ffa/mshop/homepage/index",
                wait_until="domcontentloaded", timeout=30000)
        time.sleep(wait)  # SPA 渲染等待
        url = pg.url
        try:
            body = pg.inner_text("body")
        except Exception:
            body = ""
        # ① 登录页特征词（完整文本扫描）
        hit_login = [w for w in LOGIN_KEYWORDS if w in body]
        # ② 工作台特征词
        hit_work = [w for w in WORKBENCH_KEYWORDS if w in body]
        if hit_login:
            return "失效(需重新登录)", f"检测到登录页特征词={hit_login[:3]} | URL={url[:45]}"
        if hit_work:
            return "有效", f"检测到工作台特征词={hit_work[:3]} | URL={url[:45]}"
        return "不确定", f"未命中任何特征词 | URL={url[:45]} | body前60字={body[:60]}"
    except Exception as e:
        return "检测异常", f"{type(e).__name__}: {str(e)[:60]}"
    finally:
        try:
            if b:
                b.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass


def main():
    args = sys.argv[1:]
    if not args:
        print("用法: python auth_check.py 账号名 [账号名...] 或 all")
        return
    if args[0] == "all":
        names = [f[5:-5] for f in os.listdir(STORAGE) if f.startswith("auth_") and f.endswith(".json")]
        names.sort()
    else:
        names = args
    print("=== 登录态检测（完整文本特征词法） ===")
    for n in names:
        status, evidence = check_auth(n)
        print(f"{n}: {status} | {evidence}", flush=True)
        time.sleep(2)  # 会话间隔


if __name__ == "__main__":
    main()
