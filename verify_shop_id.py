# verify_shop_id.py — 「切店后读取本店ID」真实环境验证（单会话·单账号）
# ============================================================
# v2（2026-08-08）：吸取 8/8 14:41 首跑失败教训（.headerShopName 8s 超时、无截图证据）
#   - 进后台后立即【截图 + body 摘要 + 关键元素探测】（再失败也有视觉证据）
#   - 用 wait_for_selector 等待页面就绪，替代固定 sleep(6)
#   - 按页面实际状态选择路径（请选择店铺 / 工作台 / 未知）
# 流程（同一会话顺序执行）：
#   ① 进抖店后台 → 诊断页面状态（截图/文本/元素）
#   ② 等待就绪 → 发现全部店铺
#   ③ 选 2 家纯抖店铺 + 1 家千川绑定店
#   ④ 逐店 switch_shop → 记录 shop_id → 抓弹窗文本 → 截图
# 用法：python verify_shop_id.py 账号名
# ============================================================

import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
OUT = os.path.join(BASE, "output", "probe", "verify")
os.makedirs(OUT, exist_ok=True)

LOG = []


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.append(line)


def shot(page, name):
    try:
        page.screenshot(path=os.path.join(OUT, name))
        log(f"  截图: {name}")
    except Exception as e:
        log(f"  截图失败 {name}: {e}")


def diag_page(page, label):
    """诊断页面状态：截图 + body 摘要 + 关键元素存在性（失败也有证据）"""
    log(f"--- 诊断({label}) ---")
    shot(page, f"diag_{label}.png")
    try:
        body = page.inner_text("body")
        log(f"  body 摘要: {body.replace(chr(10), ' ')[:300]!r}")
        for kw in ["请选择店铺", "账号中心", "登录", "风险", "安全验证"]:
            if kw in body:
                log(f"  含标记: {kw}")
    except Exception as e:
        log(f"  body 读取失败: {e}")
    probes = {
        "店铺选择页(text=请选择店铺)": "text=请选择店铺",
        "工作台店铺名(.headerShopName)": ".headerShopName",
        "头像(.userIconContainer)": ".userIconContainer",
        "店铺项([class*=roleItem])": '[class*="roleItem"]',
    }
    for name, sel in probes.items():
        try:
            n = page.locator(sel).count()
            log(f"  {name}: {n} 个")
        except Exception:
            log(f"  {name}: 探测异常")
    log(f"  URL: {page.url}")


def wait_page_ready(page, timeout=20000):
    """等待数据就绪：出现「请选择店铺」或工作台店铺名任一项（URL就绪≠数据就绪）
    注：text= 与 css 选择器不能逗号混用（Playwright 解析问题），分步等待"""
    from collectors.shop_manager import DD_SHOP_NAME_SEL
    try:
        page.wait_for_selector("text=请选择店铺", timeout=8000)
        log("页面就绪：出现「请选择店铺」选择页")
        return "select_page"
    except Exception:
        pass
    try:
        page.wait_for_selector(DD_SHOP_NAME_SEL, timeout=15000)
        log("页面就绪：出现工作台店铺名(.headerShopName)")
        return "workbench"
    except Exception:
        log(f"⚠️ {timeout / 1000:.0f}s 内未出现「请选择店铺」或 .headerShopName（页面可能异常）")
        return "unknown"


def dump_popup(page, label):
    """hover 头像后输出弹窗原始文本（确认真实格式，供解析比对）"""
    try:
        from collectors.shop_manager import DD_AVATAR_SEL, POPUP_DESC_SEL
        for sel in (DD_AVATAR_SEL, ".headerShopName"):
            try:
                loc = page.locator(sel).first
                loc.wait_for(state="visible", timeout=3000)
                loc.hover(timeout=3000)
                break
            except Exception:
                continue
        time.sleep(1.5)
        texts = []
        for sel in (POPUP_DESC_SEL, "[class*='desc']"):
            els = page.query_selector_all(sel)
            for el in els[-3:]:
                try:
                    t = el.inner_text().strip()
                    if t:
                        texts.append(f"<{sel}> {t[:200]!r}")
                except Exception:
                    pass
        if texts:
            log(f"弹窗文本({label}):")
            for t in texts:
                log("  " + t)
        else:
            log(f"弹窗文本({label}): (未找到 descContent/desc 元素)")
    except Exception as e:
        log(f"弹窗文本({label}) 读取失败: {e}")


from collectors.base import create_browser_context, human_pause, check_kicked
from collectors import shop_manager as sm


def main():
    if not os.path.exists(AUTH):
        log(f"❌ 登录态不存在: {AUTH}")
        return
    log(f"账号: {ACCOUNT} | 切店读ID 真实验证开始（v2）")

    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH, headless=False, slow_mo=300)

        # ============ ① 进抖店后台 + 诊断 ============
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        time.sleep(3)
        log(f"① URL: {page.url} | 登录态: {'有效' if 'login' not in page.url else '失效'}")
        if "login" in page.url:
            diag_page(page, "login_redirect")
            log("❌ 登录态失效，停止（不重新扫码）")
            return
        diag_page(page, "01_after_load")

        # ============ ② 等待页面就绪 ============
        state = wait_page_ready(page)
        diag_page(page, "02_after_ready_wait")
        if state == "unknown":
            log("⚠️ 页面就绪异常，仍尝试发现店铺（结果会如实记录）")

        # ============ ③ 发现店铺 ============
        dd = sm.discover_doudian_shops(page)
        log(f"③ 发现抖店店铺 {len(dd)} 家: {[s['name'] for s in dd]}")
        if not dd:
            diag_page(page, "03_discover_empty")
            log("❌ 店铺发现为空，停止")
            return

        # ============ ④ 选取测试店铺 ============
        pure = [s for s in dd]
        test_shops = []
        for name in ("店铺1", "店铺5"):
            m = next((s for s in pure if s["name"] == name), None)
            if m:
                test_shops.append(m)
        if len(test_shops) < 2:
            for s in pure:
                if s not in test_shops and len(test_shops) < 2:
                    test_shops.append(s)
        qc_shop = {"name": "YEAE听曼专卖店", "shop_id": "290166323"}
        targets = test_shops + [qc_shop]
        log(f"④ 验证目标 {len(targets)} 家: {[(s['name'], s.get('shop_id', '')) for s in targets]}")

        # ============ ⑤ 逐店切换 + 读ID ============
        for i, shop in enumerate(targets, start=1):
            if check_kicked(page):
                log("🚨 检测到被踢/风控，立即停止")
                break
            log(f"⑤.{i} 切换到店铺: {shop['name']} (原 shop_id={shop.get('shop_id', '')!r})")
            try:
                sm.switch_shop(page, shop)
                log(f"     切换后 shop_id={shop.get('shop_id', '')!r}")
                dump_popup(page, shop["name"])
                shot(page, f"after_switch_{i}_{shop['name']}.png")
            except Exception as e:
                log(f"     切换失败: {e}")
            human_pause()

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

    report = os.path.join(OUT, "verify_report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(LOG))
    log(f"验证完成，报告: {report}")


if __name__ == "__main__":
    main()
