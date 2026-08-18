# -*- coding: utf-8 -*-
"""
千川发布弹窗探测 + 关闭方式验证（2026-08-09）
进入千川首页 → dump 弹窗 DOM 结构（class/按钮/文字）→ 尝试多种关闭方式 → 验证财务可点击。

使用：python probe_qc_modal.py 上官
验证结束浏览器自动关闭（一次性探测）。
"""
import sys
import os
import time
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("probe_qc_modal")

from collectors.base import create_browser_context
from collectors.shop_manager import DD_SHOP_NAME_SEL

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
TARGET_SHOP = "的派DIPAI战雷"

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"  {'✓' if ok else '✗'} {name} {detail}")


def main():
    print(f"账号: {ACCOUNT} | 千川发布弹窗探测开始")
    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH, headless=False, slow_mo=200)
        # 进入抖店后台 → 切店
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_selector(DD_SHOP_NAME_SEL, timeout=20000)
        except Exception:
            print("  ⚠️ 等待工作台超时")
        from collectors.shop_manager import switch_shop, goto_qianchuan
        try:
            switch_shop(page, {"name": TARGET_SHOP, "shop_id": ""})
        except Exception as e:
            print(f"  切店异常: {e}")
        # 跳转千川
        qc_page = goto_qianchuan(page)
        if qc_page is None:
            print("  无千川入口，停止")
            return
        print(f"  千川 URL: {qc_page.url[:90]}")
        time.sleep(8)

        # dump 弹窗结构
        modal_info = qc_page.evaluate("""() => {
            const m = document.querySelector('.overall-release-modal-v2-wrap') ||
                      document.querySelector('[class*="modal"]') ;
            if (!m) return {hasModal: false};
            const rect = m.getBoundingClientRect();
            const btns = [...m.querySelectorAll('button, [class*=close], [class*=Close], [class*=btn], [class*=Btn]')]
                .filter(e => e.getBoundingClientRect().width > 0)
                .map(e => ({
                    tag: e.tagName,
                    cls: (typeof e.className === 'string' ? e.className.slice(0,70) : ''),
                    text: (e.innerText || '').trim().slice(0, 20),
                    w: Math.round(e.getBoundingClientRect().width),
                    h: Math.round(e.getBoundingClientRect().height)
                }));
            return {
                hasModal: true,
                cls: (typeof m.className === 'string' ? m.className.slice(0,90) : ''),
                visible: rect.width > 0 && rect.height > 0,
                w: Math.round(rect.width), h: Math.round(rect.height),
                btns: btns.slice(0, 15),
                textSample: (m.innerText || '').slice(0, 200)
            };
        }""")
        print(f"\n弹窗结构: {modal_info}")
        check("检测到发布弹窗", modal_info.get("hasModal", False),
              modal_info.get("cls", "")[:60] if modal_info.get("hasModal") else "无弹窗")

        if modal_info.get("hasModal"):
            # 尝试关闭方式①：点击关闭按钮（class 含 close 的）
            closed = qc_page.evaluate("""() => {
                const m = document.querySelector('.overall-release-modal-v2-wrap') ||
                          document.querySelector('[class*="modal"]');
                if (!m) return '无弹窗';
                // 优先 [class*=close] 元素
                const closeEl = m.querySelector('[class*="close" i], [class*="Close"], [aria-label*="关闭"], [class*="close"]');
                if (closeEl) {
                    const cls = typeof closeEl.className === 'string' ? closeEl.className.slice(0,60) : '';
                    closeEl.click();
                    return '已点击close: ' + cls;
                }
                return '无close元素';
            }""")
            print(f"  关闭方式①: {closed}")
            time.sleep(2)
            still = qc_page.evaluate("""() => !!document.querySelector('.overall-release-modal-v2-wrap')""")
            check("方式①关闭弹窗", not still, f"弹窗仍存在={still}")

            # 尝试关闭方式②：移除 DOM（兜底）
            if still:
                qc_page.evaluate("""() => {
                    const m = document.querySelector('.overall-release-modal-v2-wrap');
                    if (m) m.remove();
                }""")
                time.sleep(1)
                still2 = qc_page.evaluate("""() => !!document.querySelector('.overall-release-modal-v2-wrap')""")
                check("方式②移除DOM", not still2, f"弹窗仍存在={still2}")

        # 验证：点击「财务」
        time.sleep(2)
        try:
            qc_page.locator('[data-e2e="oc_emptyKey_home_navigatormenu_finance"]').first.click(timeout=8000)
            print("  ✅ 财务点击成功（无拦截）")
            check("财务可点击", True, "")
        except Exception as e:
            check("财务可点击", False, str(e)[:100])
            try:
                qc_page.screenshot(path=os.path.join(BASE, "output", "probe", "real", "qc_modal_test.png"))
                print("  截图: output/probe/real/qc_modal_test.png")
            except Exception:
                pass

        print("\n=== 汇总 ===")
        ok_n = sum(1 for _, ok in results if ok)
        print(f"通过: {ok_n}/{len(results)}")
        for name, ok in results:
            print(f"  {'✓' if ok else '✗'} {name}")
    except Exception as e:
        logger.error(f"探测失败: {e}")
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
    print("探测结束")


if __name__ == "__main__":
    main()
