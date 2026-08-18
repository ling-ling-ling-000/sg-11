# -*- coding: utf-8 -*-
"""
千川流水对账 - 跨月翻月真机验证 v3（2026-08-09）
复用生产代码 _set_query_time_and_reconcile（含翻月逻辑），
用「上官」登录态验证跨大范围月份选择（2026-01-01 ~ 2026-12-30，强翻月场景）。

v3 改进（解决 v2 失败：goto_qianchuan 返回 None）：
  ① goto 后台后先 wait_page_ready（分步等待，避免页面未就绪就切店）
  ② 确认当前店铺 = 有千川权限的「的派DIPAI战雷」后再跳千川
  ③ 增加诊断输出（页面状态/店铺名/入口检查）

使用：python verify_qc_flip.py 上官
验证结束浏览器自动关闭（本脚本为一次性验证，不保持打开）。
"""
import sys
import os
import time
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("verify_qc_flip")

from collectors.base import create_browser_context
from collectors.qianchuan_bill import (
    _get_finance_frame,
    _set_query_time_and_reconcile,
)
from collectors.shop_manager import DD_SHOP_NAME_SEL

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
TARGET_SHOP = "的派DIPAI战雷"  # 有千川权限的店铺（8/8 受控浏览器确认）

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"  {'✓' if ok else '✗'} {name} {detail}")


def wait_page_ready(page, timeout=25000):
    """等待数据就绪：出现「请选择店铺」或工作台店铺名（分步等待，混合选择器会解析失败）"""
    deadline = time.time() + timeout / 1000
    try:
        page.wait_for_selector("text=请选择店铺", timeout=8000)
        print("  页面就绪：出现「请选择店铺」选择页")
        return "select_page"
    except Exception:
        pass
    try:
        page.wait_for_selector(DD_SHOP_NAME_SEL, timeout=15000)
        print("  页面就绪：出现工作台店铺名(.headerShopName)")
        return "workbench"
    except Exception:
        while time.time() < deadline:
            try:
                body = page.inner_text("body")[:1500]
                if "请选择店铺" in body:
                    print("  页面就绪（body轮询）：请选择店铺页")
                    return "select_page"
                if page.locator(DD_SHOP_NAME_SEL).count() > 0:
                    print("  页面就绪（body轮询）：工作台")
                    return "workbench"
            except Exception:
                pass
            time.sleep(1)
        print(f"  ⚠️ {timeout/1000:.0f}s 内未就绪（页面可能异常）")
        return "unknown"


def current_shop_name(page):
    """读取右上角当前店铺名"""
    try:
        els = page.locator(DD_SHOP_NAME_SEL)
        if els.count() > 0:
            return els.first.inner_text().strip()
    except Exception:
        pass
    return ""


def main():
    print(f"账号: {ACCOUNT} | 千川翻月验证 v3（目标店铺: {TARGET_SHOP}，跨月 2026-01-01 ~ 2026-12-30）")
    if not os.path.exists(AUTH):
        print(f"⚠️ 登录态不存在: {AUTH}（需先保存有效登录态）")
        return
    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH, headless=False, slow_mo=200)
        # ① 进入抖店后台
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        print(f"  初始 URL: {page.url[:80]}")

        # ①.5 登录检测：登录态失效时等待用户扫码（成功后保存新登录态）
        try:
            body0 = page.inner_text("body")[:600]
        except Exception:
            body0 = ""
        if "login" in page.url or "手机登录" in body0 or "扫码登录" in body0:
            print("⚠️ 登录态失效，请在浏览器窗口中【扫码登录】（等待最长 5 分钟）...")
            try:
                page.wait_for_url(lambda url: "login" not in url, timeout=300000)
                print("✅ 检测到登录成功")
            except Exception:
                print("❌ 等待登录超时，停止")
                return
            time.sleep(5)  # 等 SPA 稳定
            print(f"  登录后 URL: {page.url[:80]}")
            try:
                context.storage_state(path=AUTH)
                print(f"✅ 新登录态已保存: {AUTH}")
            except Exception as e:
                print(f"  ⚠️ 登录态保存失败: {e}")

        state = wait_page_ready(page)
        check("页面就绪", state in ("select_page", "workbench"), f"状态={state}")
        if state == "unknown":
            try:
                body = page.inner_text("body")[:400]
                print(f"  body 摘要: {body!r}")
            except Exception:
                pass
            print("  页面未就绪，停止（若显示登录页说明登录态失效，需扫码）")
            return

        # ② 切到目标店铺（有千川权限）
        from collectors.shop_manager import switch_shop, goto_qianchuan
        try:
            switch_shop(page, {"name": TARGET_SHOP, "shop_id": ""})
        except Exception as e:
            print(f"  切店异常: {e}")
        time.sleep(2)
        cur = current_shop_name(page)
        check(f"当前店铺={TARGET_SHOP}", TARGET_SHOP in cur or "DIPAI" in cur.upper() or "战雷" in cur,
              f"读到={cur!r}")

        # ③ 检查「巨量千川」入口
        qc_nav_count = 0
        try:
            qc_nav_count = page.locator("text=巨量千川").count()
        except Exception:
            pass
        check("存在巨量千川入口", qc_nav_count > 0, f"count={qc_nav_count}")

        # ④ 跳转千川
        qc_page = goto_qianchuan(page)
        check("跳转千川(带aavid)", qc_page is not None and "aavid" in (qc_page.url or ""),
              (qc_page.url if qc_page else "")[:80])
        if qc_page is None:
            print("  无千川入口，停止")
            return
        time.sleep(6)

        # ⑤ 顶部「财务」
        try:
            qc_page.locator('[data-e2e="oc_emptyKey_home_navigatormenu_finance"]').first.click(timeout=8000)
            print("  已点击顶部「财务」")
        except Exception:
            qc_page.locator("text=财务").first.click(timeout=8000)
        time.sleep(6)
        check("进入财务页", "finance" in qc_page.url, qc_page.url[:80])

        # ⑥ 定位财务 iframe
        frame = _get_finance_frame(qc_page)
        check("定位财务 iframe", frame is not None,
              f"frames={len(qc_page.frames)}" if frame is None else (frame.url or "")[:60])
        if frame is None:
            print("  未找到 iframe，停止")
            return

        # ⑦ 进入流水对账
        try:
            frame.locator("text=流水对账").first.click(timeout=5000)
            time.sleep(4)
        except Exception:
            pass

        # ⑧ 跨月强测：2026-01-01 ~ 2026-12-30（需多次翻月）
        start_date, end_date = "2026-01-01", "2026-12-30"
        print(f"\n执行 _set_query_time_and_reconcile({start_date} ~ {end_date}) ...")
        _set_query_time_and_reconcile(frame, start_date, end_date)

        # ⑨ 验证输入框值
        time.sleep(1)
        val = ""
        try:
            inp = frame.locator('input[placeholder*="开始时间"]').first
            val = inp.input_value()
        except Exception as e:
            print(f"  读取输入框失败: {e}")
        print(f"\n输入框值: {val!r}")
        expect = f"{start_date} ~ {end_date}"
        check(f"输入框已更新为 {expect}", val.strip() == expect, val.strip())

        # ⑩ 截图留证
        try:
            os.makedirs(os.path.join(BASE, "output", "probe", "real"), exist_ok=True)
            page.screenshot(path=os.path.join(BASE, "output", "probe", "real", "qc_flip_test.png"))
            print("  截图: output/probe/real/qc_flip_test.png")
        except Exception as e:
            print(f"  截图失败: {e}")

        print("\n=== 汇总 ===")
        ok_n = sum(1 for _, ok in results if ok)
        print(f"通过: {ok_n}/{len(results)}")
        for name, ok in results:
            print(f"  {'✓' if ok else '✗'} {name}")
    except Exception as e:
        logger.error(f"验证失败: {e}")
        import traceback
        traceback.print_exc()
    finally:
        try:
            if browser:
                browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass
    print("验证结束")


if __name__ == "__main__":
    main()
