# -*- coding: utf-8 -*-
"""
从 9222 受控浏览器完整导出登录态（cookies via CDP + localStorage），重建 auth_*.json。
CDP attach 的 context.storage_state() 拿不到 cookies（已知限制），改用 CDP 协议。

使用：python export_auth_from_9222.py 上官
浏览器窗口不受影响（仅连接读取）。
"""
import sys
import os
import json

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
PORT = sys.argv[2] if len(sys.argv) > 2 else "9222"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")

from playwright.sync_api import sync_playwright

p = sync_playwright().start()
try:
    browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
    ctx = browser.contexts[0]

    # 找一个已登录的页面（非 login URL）
    target_page = None
    for pg in ctx.pages:
        try:
            if "login" not in pg.url and "jinritemai" in pg.url:
                target_page = pg
                break
        except Exception:
            continue
    if target_page is None:
        print("⚠️ 未找到已登录页面（可能仍是登录页），不导出")
        browser.close()
        p.stop()
        sys.exit(1)

    print(f"目标页面: {target_page.url[:80]}")

    # ① cookies：CDP 原生协议 Network.getAllCookies
    session = ctx.new_cdp_session(target_page)
    ck_result = session.send("Network.getAllCookies")
    cookies = ck_result.get("cookies", [])
    # 转成 Playwright storage_state cookies 格式
    state_cookies = []
    for c in cookies:
        state_cookies.append({
            "name": c.get("name", ""),
            "value": c.get("value", ""),
            "domain": c.get("domain", ""),
            "path": c.get("path", "/"),
            "expires": c.get("expires", -1),
            "httpOnly": c.get("httpOnly", False),
            "secure": c.get("secure", False),
            "sameSite": c.get("sameSite", "Lax"),
        })
    print(f"cookies 导出: {len(state_cookies)} 个")
    jt = [c for c in state_cookies if "jinritemai" in c["domain"] or "bytedance" in c["domain"] or "bytetcc" in c["domain"]]
    print(f"  平台相关: {len(jt)} 个")

    # ② localStorage：eval 遍历各平台页面（fxg / qianchuan / rmc.bytedance 等）
    # 2026-08-17 修复（审查P2关联）：提取前等待 localStorage 就绪——
    #   登录后立即提取时 SPA 页面 localStorage 未完全生成（实测 109 键 vs 就绪后 385 键，
    #   缺 SYSTEM_LATEST_UID → UID 校验失败）。等待关键 UID key 出现或超时 8s。
    origins = []
    seen_origins = set()
    for pg in ctx.pages:
        try:
            if "login" in pg.url:
                continue
            # 等待当前页面 localStorage 就绪（fxg 域含 SYSTEM_LATEST_UID 视为就绪）
            try:
                pg.wait_for_function(
                    """() => {
                        if (localStorage.getItem('SYSTEM_LATEST_UID')) return true;
                        return localStorage.length > 100;
                    }""",
                    timeout=8000,
                )
            except Exception:
                pass  # 超时也继续（个别页面可能无此 key）
            data = pg.evaluate("""() => {
                const o = {};
                for (let i = 0; i < localStorage.length; i++) {
                    const k = localStorage.key(i);
                    o[k] = localStorage.getItem(k);
                }
                return o;
            }""")
            origin = pg.evaluate("location.origin")
            # 只保留 http(s) origin（chrome:// 等特殊协议写入 storage_state 会导致
            # Playwright Browser.new_context 报 ERR_INVALID_URL，登录态整体无法加载）
            if not (origin.startswith("http://") or origin.startswith("https://")):
                continue
            if origin in seen_origins:
                continue
            seen_origins.add(origin)
            ls = [{"name": k, "value": v} for k, v in data.items()]
            origins.append({"origin": origin, "localStorage": ls})
            print(f"localStorage: {origin} → {len(ls)} 键")
        except Exception as e:
            print(f"  页面 localStorage 读取失败: {e}")

    # ③ 写入 storage_state 文件
    state = {"cookies": state_cookies, "origins": origins}
    with open(AUTH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    print(f"✅ 已写入 {AUTH}（{os.path.getsize(AUTH)} 字节）")

    browser.close()
    print("CDP 连接已断开（浏览器窗口未动）")
except Exception as e:
    import traceback
    print(f"❌ 导出失败: {e}")
    traceback.print_exc()
finally:
    p.stop()
