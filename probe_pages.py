# probe_pages.py — 真实页面结构探查（用户授权；探查结束不关闭浏览器）
# ============================================================
# 目的：一次性真机探查 4 项内容：
#   ① 切店读ID新逻辑真机验证（hover 头像弹窗 → 店铺ID 标签行）
#   ② 资金账单页结构（日期控件/查询/表格选择器）
#   ③ 涉税信息报送页结构
#   ④ 千川财务→流水对账页结构
# 流程：登录（必要时扫码）→ 保存登录态 → 逐项探查 dump → 报告
# ★探查结束【不关闭浏览器】——脚本挂起等待用户手动关闭窗口
# 用法：python probe_pages.py 账号名
# ============================================================

import os
import sys
import time
import json

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
OUT = os.path.join(BASE, "output", "probe", "pages")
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


def dump_structure(page, label, keywords, max_el=40):
    """输出页面含关键词的元素结构（class/文本/标签），定位选择器用"""
    log(f"--- DOM({label}) URL={page.url} ---")
    try:
        data = page.evaluate("""() => {
            const out = [];
            for (const el of document.querySelectorAll('input,button,table,tbody,tr,th,td,[class*="date"],[class*="query"],[class*="search"],[class*="filter"],[placeholder],[data-testid],[id]')) {
                if (out.length >= 120) break;
                const cls = (typeof el.className === 'string') ? el.className : '';
                const attrs = [];
                for (const a of el.attributes) {
                    if (['class','id'].includes(a.name)) continue;
                    attrs.push(a.name + '=' + (a.value || '').slice(0, 30));
                }
                const t = (el.innerText || '').trim().replace(/\\n+/g, ' ').slice(0, 50);
                out.push({tag: el.tagName, cls: cls.slice(0, 80), id: el.id || '',
                          attrs: attrs.join(' ').slice(0, 80), text: t});
            }
            return out;
        }""")
        kws = [k.lower() for k in keywords]
        n = 0
        for d in data:
            hay = (d['cls'] + ' ' + d['text'] + ' ' + d['attrs'] + ' ' + d['id']).lower()
            if any(k in hay for k in kws):
                log(f"  <{d['tag']}#{d['id']}> cls={d['cls']!r}")
                if d['text']:
                    log(f"       text={d['text']!r}")
                if d['attrs']:
                    log(f"       attrs={d['attrs']!r}")
                n += 1
        if n == 0:
            log("  (无匹配元素)")
    except Exception as e:
        log(f"  DOM 探测失败: {e}")


def wait_key(page, texts, timeout=15):
    """等待页面出现任一文本（数据就绪判定）"""
    import re
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            body = page.inner_text("body")
            for t in texts:
                if t in body:
                    return t
        except Exception:
            pass
        time.sleep(1)
    return ""


def dump_popup(page, label):
    """hover 头像后输出弹窗原始文本（验证新提取逻辑读取到的内容）"""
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
        time.sleep(1.8)
        texts = []
        for sel in (POPUP_DESC_SEL, "[class*='desc']"):
            els = page.query_selector_all(sel)
            for el in els[-5:]:
                try:
                    t = el.inner_text().strip()
                    if t:
                        texts.append(f"<{sel}> {t[:150]!r}")
                except Exception:
                    pass
        if texts:
            log(f"弹窗 descContent/desc 文本({label}):")
            for t in texts:
                log("  " + t)
        else:
            log(f"弹窗 descContent/desc 文本({label}): (无)")
    except Exception as e:
        log(f"弹窗文本({label}) 读取失败: {e}")


from collectors.base import create_browser_context, human_pause, check_kicked
from collectors import shop_manager as sm


def keep_open(context):
    """探查阶段结束：保持浏览器打开（用户要求），等待用户自行关闭窗口"""
    log("=" * 60)
    log("浏览器保持打开（按用户要求，不主动关闭）。")
    log("需要关闭时请直接关闭浏览器窗口，或告诉我。")
    log("=" * 60)
    import playwright.sync_api as _p
    # 只等待仍存活的页面；已关闭页面跳过（避免 wait 立即返回导致脚本退出后浏览器被回收）
    while True:
        alive = []
        try:
            for pg in context.pages:
                try:
                    pg.title()  # 触碰确认存活
                    alive.append(pg)
                except Exception:
                    continue
        except Exception:
            break
        if not alive:
            break  # 所有窗口都已关闭
        try:
            alive[0].wait_for_event("close", timeout=10000)
        except _p.Error as e:
            if "Target closed" in str(e) or "has been closed" in str(e):
                continue
            # 超时（10s 无关闭事件）：重新检测存活页面
        except Exception:
            time.sleep(1)
            continue
        # close 事件触发 → 继续循环，检查是否还有窗口
        time.sleep(1)


def main():
    log(f"账号: {ACCOUNT} | 页面结构探查开始（探查结束不关闭浏览器）")
    if not os.path.exists(AUTH):
        log(f"⚠️ 登录态文件不存在: {AUTH}（将以无登录态打开，需扫码）")

    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH if os.path.exists(AUTH) else None,
                                                           headless=False, slow_mo=300)
        # ============ ① 登录（必要时扫码；登录成功后才保存登录态） ============
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        time.sleep(5)  # 等 SPA 稳定（URL 就绪≠数据就绪，登录页跳转可能延迟发生）
        log(f"① URL: {page.url}")
        # 检测登录页：URL 含 login/passport 或 body 含「扫码登录」等
        body_hint = ""
        try:
            body_hint = page.inner_text("body")[:800]
        except Exception:
            pass
        need_login = ("login" in page.url or "passport" in page.url
                      or "扫码登录" in body_hint or "手机登录" in body_hint)
        if need_login:
            log("⚠️ 检测到登录页：请在弹出的浏览器窗口中【扫码登录】（等待最多 5 分钟）...")
            try:
                page.wait_for_url(lambda url: "login" not in url and "passport" not in url,
                                  timeout=300000)
                log("✅ 检测到登录成功")
            except Exception:
                log("❌ 等待登录超时（浏览器保持打开，可自行扫码或关闭窗口）")
                keep_open(context)
                return
            time.sleep(4)  # 登录后 SPA 跳转稳定
            log(f"   登录后 URL: {page.url}")
        # ✅ 确认已登录后才保存登录态（2026-08-08 修复：不能把未登录状态写入 auth 文件）
        try:
            context.storage_state(path=AUTH)
            log(f"✅ 登录态已保存: {AUTH}")
        except Exception as e:
            log(f"⚠️ 登录态保存失败: {e}")
        if check_kicked(page):
            log("🚨 被踢/风控（浏览器保持打开，等待人工处理）")
            keep_open(context)
            return

        # ============ ② 发现店铺 + 切店读ID真机验证 ============
        log("② 发现店铺...")
        dd = sm.discover_doudian_shops(page)
        log(f"   发现 {len(dd)} 家: {[s['name'] for s in dd][:6]}...")
        if dd:
            test_shop = {"name": dd[1]["name"], "shop_id": ""}  # 取第二家（纯抖店概率大）
            log(f"   切店读ID验证 → {test_shop['name']}")
            try:
                sm.switch_shop(page, test_shop)
                log(f"   切换后 shop_id={test_shop.get('shop_id', '')!r}")
                dump_popup(page, test_shop["name"])
            except Exception as e:
                log(f"   切店读ID验证失败: {e}")
        shot(page, "02_after_switch.png")
        human_pause()

        # ============ ③ 资金账单页结构 ============
        log("③ 资金账单（账单管理→资金账单）...")
        try:
            from collectors.bill_nav import open_bill_manage, click_bill_tab, FUND_BILL_TAB_TXT
            bill_page = open_bill_manage(page)
            log(f"   账单管理界面: {bill_page.url}")
            click_bill_tab(bill_page, FUND_BILL_TAB_TXT)
            time.sleep(4)
            log(f"   资金账单页: {bill_page.url}")
            wait_key(bill_page, ["资金账单", "查询", "导出"])
            dump_structure(bill_page, "资金账单",
                           ["日期", "开始", "结束", "查询", "导出", "table", "tbody", "订单", "金额", "状态", "账期", "时间"])
            shot(bill_page, "03_fund_bill.png")
        except Exception as e:
            log(f"   资金账单探查失败: {e}")
        human_pause()

        # ============ ④ 涉税信息页结构 ============
        log("④ 涉税信息（账单管理→涉税信息报送数据）...")
        try:
            from collectors.bill_nav import click_bill_tab, TAX_REPORT_TAB_TXT
            click_bill_tab(bill_page, TAX_REPORT_TAB_TXT)
            time.sleep(4)
            wait_key(bill_page, ["涉税", "报送", "查询"])
            dump_structure(bill_page, "涉税信息",
                           ["日期", "开始", "结束", "查询", "导出", "table", "tbody", "单据", "金额", "状态", "报送", "时间"])
            shot(bill_page, "04_tax_report.png")
        except Exception as e:
            log(f"   涉税探查失败: {e}")
        human_pause()

        # ============ ⑤ 千川流水对账页结构 ============
        log("⑤ 千川财务→流水对账...")
        try:
            qc_page = sm.goto_qianchuan(page)
            if not qc_page:
                log("   该账号无千川入口，跳过")
            else:
                # 点击顶部导航「财务」
                try:
                    qc_page.click("#firstTitle_finance", timeout=6000)
                except Exception:
                    qc_page.locator("text=财务").first.click(timeout=6000)
                time.sleep(4)
                # 左侧导航「流水对账」
                try:
                    qc_page.locator("text=流水对账").first.click(timeout=8000)
                except Exception:
                    log("   未找到「流水对账」入口")
                time.sleep(5)
                log(f"   流水对账页: {qc_page.url}")
                wait_key(qc_page, ["流水", "日期", "对账"])
                dump_structure(qc_page, "千川流水对账",
                               ["日期", "开始", "结束", "查询", "导出", "table", "tbody", "流水", "金额", "余额", "时间", "类型"])
                shot(qc_page, "05_qianchuan_bill.png")
        except Exception as e:
            log(f"   千川探查失败: {e}")

        # ============ ⑥ 探查完成，浏览器保持打开（用户要求） ============
        keep_open(context)
    finally:
        # ★ 不调用 p.stop()/browser.close()——探查浏览器必须保持打开（用户要求）。
        #   脚本通过 keep_open 挂起等待用户关闭窗口；此处仅兜底清理日志
        pass

    report = os.path.join(OUT, "probe_pages_report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(LOG))
    log(f"报告: {report}")


if __name__ == "__main__":
    main()
