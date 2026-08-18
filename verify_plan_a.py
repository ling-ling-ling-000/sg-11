# -*- coding: utf-8 -*-
"""
方案A 完整链路真机测试（2026-08-09）
路径：goto_qianchuan（生产代码，落 home 页）→ 检测发布弹窗 →
      弹窗存在则尝试 Playwright 点击 .close-button（无效则移除 DOM）→
      点顶部「财务」→ 验证 URL 变为 finance 页。

说明：弹窗出现是随机的（实测 4 次 home 访问 2 次有），脚本兼容两种情况并如实记录。

使用：python verify_plan_a.py 上官
"""
import sys
import os
import time
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("verify_plan_a")

from collectors.base import create_browser_context
from collectors.shop_manager import DD_SHOP_NAME_SEL

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
TARGET_SHOP = "的派DIPAI战雷"
MODAL_SEL = ".overall-release-modal-v2-wrap"
FINANCE_NAV = '[data-e2e="oc_emptyKey_home_navigatormenu_finance"]'
# 通用弹窗检测（真机发现弹窗有多种：发布弹窗/乘方升级弹窗，位置不限 home）
MODAL_PATTERNS = [
    ".overall-release-modal-v2-wrap",
    "[class*=modal]",
    "[class*=popup]",
]

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"  {'✓' if ok else '✗'} {name} {detail}")


def has_modal(page):
    """检测可见的大尺寸弹窗（任意类型）"""
    try:
        return page.evaluate("""() => {
            const sels = ['.overall-release-modal-v2-wrap', '[class*=modal]', '[class*=popup]'];
            for (const sel of sels) {
                for (const m of document.querySelectorAll(sel)) {
                    const r = m.getBoundingClientRect();
                    if (r.width > 150 && r.height > 100) return true;
                }
            }
            return false;
        }""")
    except Exception:
        return False


def modal_info(page):
    """返回当前可见弹窗的信息（类型/按钮）"""
    try:
        return page.evaluate("""() => {
            const out = [];
            const sels = ['.overall-release-modal-v2-wrap', '[class*=modal]', '[class*=popup]'];
            for (const sel of sels) {
                for (const m of document.querySelectorAll(sel)) {
                    const r = m.getBoundingClientRect();
                    if (r.width > 150 && r.height > 100) {
                        const btns = [...m.querySelectorAll('button, [class*=btn], [class*=Btn]')]
                            .filter(b => b.getBoundingClientRect().width > 0)
                            .map(b => (b.innerText || '').trim().slice(0, 15));
                        out.push({cls: (typeof m.className === 'string' ? m.className.slice(0,60) : ''),
                                  btns: btns.slice(0, 6)});
                    }
                }
            }
            return out;
        }""")
    except Exception:
        return []


def click_text_button(page, text):
    """Playwright 点击指定文字的按钮（如「我知道了」）"""
    try:
        page.locator(f"button:has-text('{text}'), [class*=btn]:has-text('{text}')").first.click(timeout=5000)
        time.sleep(2)
        return not has_modal(page)
    except Exception:
        return False


def remove_modal(page):
    """移除所有可见弹窗 DOM（真机验证有效）"""
    try:
        page.evaluate("""() => {
            const sels = ['.overall-release-modal-v2-wrap', '[class*=modal]', '[class*=popup]'];
            for (const sel of sels) {
                for (const m of document.querySelectorAll(sel)) {
                    const r = m.getBoundingClientRect();
                    if (r.width > 150 && r.height > 100) m.remove();
                }
            }
        }""")
        time.sleep(1)
        return not has_modal(page)
    except Exception:
        return False


def main():
    print(f"账号: {ACCOUNT} | 方案A 完整链路测试（目标店铺: {TARGET_SHOP}）")
    if not os.path.exists(AUTH):
        print(f"⚠️ 登录态不存在: {AUTH}")
        return
    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH, headless=False, slow_mo=200)
        # ① 进入抖店后台 → 切到有千川权限的店铺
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

        # ② goto_qianchuan（生产代码路径，落 home 页）
        #    先等待「巨量千川」入口出现（切店后 SPA 未渲染完会导致误判无入口）
        try:
            page.wait_for_selector("text=巨量千川", timeout=20000)
            print("  ✅ 巨量千川入口已出现")
        except Exception:
            print("  ⚠️ 20s 内未见「巨量千川」入口（页面可能加载慢）")
        qc_page = goto_qianchuan(page)
        check("goto_qianchuan 返回页面", qc_page is not None, "")
        if qc_page is None:
            print("  无千川入口，停止")
            return
        time.sleep(6)
        url0 = qc_page.url
        check("落地页面含 aavid", "aavid" in url0, url0[:70])
        landed_home = "/home" in url0
        print(f"  落地: {'home 首页' if landed_home else '其他: ' + url0[:60]}")

        # ③ 检测弹窗
        modal_now = has_modal(qc_page)
        if modal_now:
            print(f"  弹窗信息: {modal_info(qc_page)}")
        check("检测弹窗（随机出现）", True, f"本次弹窗={'有' if modal_now else '无'}")

        # ④ 弹窗处理（方案A 核心，三级处理）
        if modal_now:
            # 第一级：点「我知道了」类文字按钮
            closed_by_text = click_text_button(qc_page, "我知道了") or click_text_button(qc_page, "我知道了")
            check("点击「我知道了」关闭弹窗", closed_by_text,
                  "有效" if closed_by_text else "无效/未找到（继续下一级）")
            # 第二级：点 .close-button
            if not closed_by_text:
                closed_by_btn = False
                try:
                    btn = qc_page.locator("[class*=modal] .close-button, [class*=popup] .close-button").first
                    btn.click(timeout=5000)
                    time.sleep(2)
                    closed_by_btn = not has_modal(qc_page)
                except Exception:
                    pass
                check("点击 close-button 关闭弹窗", closed_by_btn,
                      "有效" if closed_by_btn else "无效（走移除兜底）")
            # 第三级：移除弹窗 DOM
            if not (closed_by_text or (locals().get("closed_by_btn"))):
                ok_rm = remove_modal(qc_page)
                check("移除弹窗 DOM（兜底）", ok_rm, "")

        # ⑤ 点顶部「财务」
        try:
            qc_page.locator(FINANCE_NAV).first.click(timeout=8000)
            print("  ✅ 财务点击成功")
        except Exception as e:
            check("点击财务（不被拦截）", False, str(e)[:80])
        time.sleep(6)
        check("进入 finance 页", "/finance" in qc_page.url, qc_page.url[:75])

        # ⑥ 等待财务 iframe 就绪（最多 60 秒，含诊断）
        frame = None
        for i in range(20):
            for f in qc_page.frames:
                if "cg_trade/finance" in (f.url or ""):
                    frame = f
                    break
            if frame:
                break
            time.sleep(3)
        if frame is None:
            # 诊断：iframe 标签是否存在、页面文本
            try:
                diag = qc_page.evaluate("""() => {
                    const iframes = [...document.querySelectorAll('iframe')].map(f => (f.src||'').slice(0,60));
                    return {iframeCount: document.querySelectorAll('iframe').length, iframes, url: location.href.slice(0,70)};
                }""")
                print(f"  iframe 诊断: {diag}")
            except Exception as e:
                print(f"  iframe 诊断失败: {e}")
        check("财务 iframe 就绪", frame is not None,
              f"frames={len(qc_page.frames)}" if frame is None else (frame.url or "")[:50])

        # ⑦ 截图留证
        try:
            os.makedirs(os.path.join(BASE, "output", "probe", "real"), exist_ok=True)
            qc_page.screenshot(path=os.path.join(BASE, "output", "probe", "real", "plan_a_test.png"))
            print("  截图: output/probe/real/plan_a_test.png")
        except Exception as e:
            print(f"  截图失败: {e}")

        print("\n=== 汇总 ===")
        ok_n = sum(1 for _, ok in results if ok)
        print(f"通过: {ok_n}/{len(results)}")
        for name, ok in results:
            print(f"  {'✓' if ok else '✗'} {name}")
    except Exception as e:
        logger.error(f"测试失败: {e}")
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
    print("测试结束")


if __name__ == "__main__":
    main()
