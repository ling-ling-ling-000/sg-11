# verify_mock.py — 虚拟账号真实浏览器模拟（本地模拟页 + 真实 Chromium + 真实采集代码）
# ============================================================
# 目的：不碰任何真实账号/平台，在【真实浏览器】中执行我们的真实代码
#       （discover_doudian_shops / switch_shop / read_current_shop_id），
#       验证代码逻辑链路与页面交互是否自洽（模拟页严格复现 8/7 探测记录的平台行为）。
# 用法：python verify_mock.py
# ============================================================

import os
import sys
import time
import json
import threading
import functools
import http.server
import socketserver

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

VERIFY_DIR = os.path.join(BASE, "output", "probe", "verify")
MOCK_HTML = os.path.join(VERIFY_DIR, "mock_doudian.html")
DUMMY_AUTH = os.path.join(VERIFY_DIR, "dummy_auth.json")
os.makedirs(VERIFY_DIR, exist_ok=True)

# 虚拟登录态（空 cookie，仅让浏览器上下文可创建；不访问真实平台）
with open(DUMMY_AUTH, "w", encoding="utf-8") as f:
    json.dump({"cookies": [], "origins": []}, f)

# 本地静态服务（模拟页托管）
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=VERIFY_DIR)
httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
PORT = httpd.server_address[1]
threading.Thread(target=httpd.serve_forever, daemon=True).start()

PASS, FAIL = 0, 0
LOG = []


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.append(line)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        log(f"  ✓ {name}" + (f"  ({detail})" if detail else ""))
    else:
        FAIL += 1
        log(f"  ✗ {name}" + (f"  ({detail})" if detail else ""))


def shot(page, name):
    try:
        page.screenshot(path=os.path.join(VERIFY_DIR, name))
        log(f"  截图: {name}")
    except Exception as e:
        log(f"  截图失败: {e}")


from collectors.base import create_browser_context
from collectors import shop_manager as sm

# 模拟页是本地页面，跳过拟人化等待（仅节省时间，不改变被验证逻辑）
_orig_pause = sm.human_pause
sm.human_pause = lambda *a, **k: None

from playwright.sync_api import sync_playwright


def main():
    log("=" * 60)
    log("虚拟账号真实浏览器模拟开始（真实 Chromium + 真实代码，不访问真实平台）")
    log("=" * 60)
    p = browser = None
    try:
        p, browser, context, page = create_browser_context(DUMMY_AUTH, headless=False, slow_mo=120)

        # ============ ① 加载模拟页 ============
        page.goto(f"http://127.0.0.1:{PORT}/mock_doudian.html", wait_until="load", timeout=15000)
        time.sleep(1.5)
        log(f"① 模拟页已加载: {page.url}")
        body = page.inner_text("body")
        check("数据就绪标记(账号中心)存在", "账号中心" in body)
        shot(page, "m1_workbench_initial.png")

        # ============ ② 发现店铺（工作台 Path B） ============
        log("② discover_doudian_shops（工作台→点头像店铺名→切换组织→列表）...")
        dd = sm.discover_doudian_shops(page)
        check("发现店铺 18 家", len(dd) == 18, f"{len(dd)} 家")
        names = [s["name"] for s in dd]
        check("店铺名完整", "YEAE听曼专卖店" in names and "TIFICY洽禾专卖店" in names and "店铺1" in names,
              f"前3: {names[:3]}")
        shot(page, "m2_after_discover.png")

        # ============ ③ switch_shop 切到 店铺1（发现后弹窗仍开 → Path A 分支） ============
        log("③ switch_shop → 店铺1（此时「请选择店铺」弹窗仍开）...")
        shop1 = {"name": "店铺1", "shop_id": ""}
        try:
            sm.switch_shop(page, shop1)
            check("店铺1 切店后读到ID", shop1["shop_id"] == "90000001", f"shop_id={shop1['shop_id']!r}")
        except Exception as e:
            check("店铺1 切换", False, f"异常: {type(e).__name__}: {e}")
        shot(page, "m3_after_switch_shop1.png")

        # ============ ④ switch_shop 切到 店铺5（工作台 Path B 分支） ============
        log("④ switch_shop → 店铺5（工作台内，弹窗已关 → Path B 分支）...")
        shop5 = {"name": "店铺5", "shop_id": ""}
        try:
            sm.switch_shop(page, shop5)
            check("店铺5 切店后读到ID", shop5["shop_id"] == "90000005", f"shop_id={shop5['shop_id']!r}")
            check("页面当前店铺=店铺5", "店铺5" in page.locator(".headerShopName").first.inner_text())
        except Exception as e:
            check("店铺5 切换", False, f"异常: {type(e).__name__}: {e}")
        shot(page, "m4_after_switch_shop5.png")

        # ============ ⑤ switch_shop 切到 YEAE听曼（已有ID，验证不覆盖） ============
        log("⑤ switch_shop → YEAE听曼专卖店（已有 shop_id=290166323，验证不覆盖）...")
        qc = {"name": "YEAE听曼专卖店", "shop_id": "290166323"}
        try:
            sm.switch_shop(page, qc)
            check("YEAE听曼 已有ID不被覆盖", qc["shop_id"] == "290166323", f"shop_id={qc['shop_id']!r}")
            check("页面当前店铺=YEAE听曼", "YEAE听曼专卖店" in page.locator(".headerShopName").first.inner_text())
        except Exception as e:
            check("YEAE听曼 切换", False, f"异常: {type(e).__name__}: {e}")
        shot(page, "m5_after_switch_yee.png")

        # ============ ⑥ switch_shop 再切 店铺2（连续工作台切换） ============
        log("⑥ switch_shop → 店铺2（再次工作台 Path B）...")
        shop2 = {"name": "店铺2", "shop_id": ""}
        try:
            sm.switch_shop(page, shop2)
            check("店铺2 切店后读到ID", shop2["shop_id"] == "90000002", f"shop_id={shop2['shop_id']!r}")
        except Exception as e:
            check("店铺2 切换", False, f"异常: {type(e).__name__}: {e}")
        shot(page, "m6_after_switch_shop2.png")

        # ============ ⑦ read_current_shop_id 直接读当前店（店铺2） ============
        log("⑦ read_current_shop_id（当前店=店铺2）...")
        sid = sm.read_current_shop_id(page, "店铺2")
        check("直接读当前店ID", sid == "90000002", f"sid={sid!r}")
        sid_bad = sm.read_current_shop_id(page, "SENMA森马伟苏专卖店")
        check("期望店铺名不符拒绝", sid_bad == "", f"sid={sid_bad!r}")
        shot(page, "m7_popup.png")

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
        httpd.shutdown()
        sm.human_pause = _orig_pause

    log("=" * 60)
    log(f"模拟结果：通过 {PASS} 项，失败 {FAIL} 项")
    log("=" * 60)
    report = os.path.join(VERIFY_DIR, "verify_mock_report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(LOG))
    log(f"报告: {report}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
