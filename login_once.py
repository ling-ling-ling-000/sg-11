# -*- coding: utf-8 -*-
"""
login_once.py — 单次扫码登录并立即保存登录态（v2，浏览器断开自动兜底）
用法: python login_once.py 账号名
v2 改进（2026-08-14 21:20）：
  1. URL 离开 /login 立即保存（不等页面特征词，避免用户提前关窗丢登录态）
  2. 浏览器断开（用户关窗）时自动触发最后一次 storage_state 尝试
  3. 每 0.5s 高频轮询，登录成功瞬间保存，窗口期最小化
"""
import os
import sys
import time
import json

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from playwright.sync_api import sync_playwright

LOGIN_URL_DOUDIAN = "https://fxg.jinritemai.com/login"
# 2026-08-15 修复：绝对路径（消除 cwd 依赖，与 login_helper 一致）
STORAGE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "storage")


def main():
    account = sys.argv[1] if len(sys.argv) > 1 else "默认"
    auth_file = os.path.join(STORAGE_DIR, f"auth_{account}.json")
    os.makedirs(STORAGE_DIR, exist_ok=True)

    print(f"=== 抖店登录助手（自动保存v2） - [{account}] ===", flush=True)
    print("即将打开浏览器，请扫码登录；登录成功后登录态将自动保存。", flush=True)
    print("⚠️ 提示：扫码成功后【不要立刻关闭浏览器】，等待出现保存成功提示。", flush=True)

    p = None
    browser = None
    saved = False
    try:
        p = sync_playwright().start()
        browser = p.chromium.launch(headless=False, slow_mo=300)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        page.goto(LOGIN_URL_DOUDIAN, wait_until="domcontentloaded")
        print("已打开登录页，请扫码...", flush=True)

        deadline = time.time() + 600  # 10 分钟上限
        while time.time() < deadline:
            # 浏览器连接检测：用户关闭窗口 → 立即兜底保存并退出
            try:
                if not browser.is_connected():
                    print("⚠️ 浏览器已断开（窗口被关闭），尝试兜底保存当前登录态...", flush=True)
                    try:
                        context.storage_state(path=auth_file)
                        saved = True
                        print(f"✅ 兜底保存成功: {auth_file}", flush=True)
                    except Exception as e:
                        print(f"❌ 浏览器关闭，登录态无法保存: {e}", flush=True)
                        print("   请重新扫码，并在登录成功后保持浏览器打开 3 秒。", flush=True)
                    break
            except Exception:
                pass

            # 检测登录成功：URL 离开 /login 立即保存（不等特征词）
            try:
                url = page.url
                if url and "/login" not in url and "passport" not in url:
                    # 页面可能还在跳转/加载，先存一次（storage_state 与页面状态无关，取 context cookies）
                    print(f"检测到登录跳转（URL={url[:60]}），立即保存登录态...", flush=True)
                    context.storage_state(path=auth_file)
                    saved = True
                    print(f"✅ 登录态已保存至: {auth_file}", flush=True)
                    # 短暂停留确认后关闭浏览器（脚本退出，窗口留给用户确认）
                    try:
                        time.sleep(1.5)
                    except Exception:
                        pass
                    break
            except Exception:
                pass
            time.sleep(0.5)

        if not saved:
            # 10 分钟超时兜底：保存一次当前状态
            try:
                context.storage_state(path=auth_file)
                saved = True
                print(f"⚠️ 超时兜底保存至: {auth_file}（请用 auth_check.py 校验真实性）", flush=True)
            except Exception as e:
                print(f"❌ 超时兜底保存失败: {e}", flush=True)
    except Exception as e:
        print(f"❌ 登录流程异常: {type(e).__name__}: {e}", flush=True)
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if p:
            try:
                p.stop()
            except Exception:
                pass
        print("登录流程结束。", flush=True)


if __name__ == "__main__":
    main()
