# test_real.py — 真机核心链路测试（复用登录态，不重新登录；单会话）
# ============================================================
# 覆盖：
#   ① 发现店铺（Path B roleItem 修复后真机验证，预期 18 家）
#   ② 切店读ID（新逻辑：店铺ID标签→弹窗容器；纯抖店读ID + 千川绑定店保留）
#   ③ 涉税季度采集（季度标签点击 + 动态表格解析）
#   ④ 资金账单表格结构 dump
#   ⑤ 千川财务→流水对账（处理发布弹窗后 dump 结构）
# ★ 测试结束不关闭浏览器（用户偏好），keep_open 挂起
# 用法：python test_real.py 账号名
# ============================================================

import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
OUT = os.path.join(BASE, "output", "probe", "real")
os.makedirs(OUT, exist_ok=True)

PASS = 0
FAIL = 0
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
        page.screenshot(path=os.path.join(OUT, name))
        log(f"  截图: {name}")
    except Exception as e:
        log(f"  截图失败 {name}: {e}")


def dump_structure(page, label, keywords, max_el=30):
    log(f"--- DOM({label}) URL={page.url} ---")
    try:
        data = page.evaluate("""() => {
            const out = [];
            for (const el of document.querySelectorAll('input,button,table,tbody,tr,th,td,[class*="date"],[class*="query"],[class*="search"],[placeholder],[data-e2e]')) {
                if (out.length >= 100) break;
                const cls = (typeof el.className === 'string') ? el.className : '';
                const t = (el.innerText || '').trim().replace(/\\n+/g, ' ').slice(0, 40);
                out.push({tag: el.tagName, cls: cls.slice(0, 70), text: t});
            }
            return out;
        }""")
        kws = [k.lower() for k in keywords]
        n = 0
        for d in data:
            hay = (d['cls'] + ' ' + d['text']).lower()
            if any(k in hay for k in kws):
                log(f"  <{d['tag']}> cls={d['cls']!r}" + (f" text={d['text']!r}" if d['text'] else ""))
                n += 1
        if n == 0:
            log("  (无匹配元素)")
    except Exception as e:
        log(f"  DOM 探测失败: {e}")


def close_modal_if_any(page):
    """关闭千川等页面可能弹出的发布/公告浮层（2026-08-08 探查发现拦截点击）"""
    try:
        body = page.inner_text("body")
        if "立即体验" in body or "知道了" in body or "发布" in body:
            # 先按 Esc
            try:
                page.keyboard.press("Escape")
                time.sleep(1)
            except Exception:
                pass
            # 找关闭按钮
            for sel in ("[class*='close']", "[aria-label='close']", "text=关闭", "text=知道了"):
                try:
                    if page.locator(sel).count() > 0:
                        page.locator(sel).first.click(timeout=3000)
                        time.sleep(1)
                        break
                except Exception:
                    continue
            log("[弹窗] 已尝试关闭拦截浮层")
    except Exception:
        pass


def keep_open(context):
    log("=" * 60)
    log("测试完成。浏览器保持打开（按用户偏好，不主动关闭）。")
    log("=" * 60)
    while True:
        alive = []
        try:
            for pg in context.pages:
                try:
                    pg.title()
                    alive.append(pg)
                except Exception:
                    continue
        except Exception:
            break
        if not alive:
            break
        try:
            alive[0].wait_for_event("close", timeout=10000)
        except Exception:
            time.sleep(1)
            continue
        time.sleep(1)


from collectors.base import create_browser_context, human_pause, check_kicked
from collectors import shop_manager as sm
from collectors.tax_report import date_to_quarter, QUARTER_LABELS, _parse_table


def main():
    log(f"账号: {ACCOUNT} | 真机核心链路测试开始（复用登录态，不重新登录）")
    if not os.path.exists(AUTH):
        log(f"❌ 登录态文件不存在: {AUTH}")
        return

    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH, headless=False, slow_mo=300)

        # ============ ① 进后台（必要时扫码） ============
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        time.sleep(5)
        log(f"① URL: {page.url}")
        need_login = ("login" in page.url or "passport" in page.url)
        if need_login:
            log("⚠️ 登录态失效，请扫码登录（等待最多 5 分钟）...")
            try:
                page.wait_for_url(lambda url: "login" not in url and "passport" not in url,
                                  timeout=300000)
                log("✅ 登录成功")
            except Exception:
                log("❌ 等待登录超时")
                keep_open(context)
                return
            time.sleep(4)
            context.storage_state(path=AUTH)
            log("✅ 登录态已重新保存")
        check("进入后台成功", "login" not in page.url, page.url)

        # ============ ② 发现店铺 ============
        log("② 发现店铺（Path B roleItem 修复验证）...")
        dd = sm.discover_doudian_shops(page)
        check("发现店铺≥15家", len(dd) >= 15, f"{len(dd)} 家")
        log(f"   店铺列表: {[s['name'] for s in dd]}")
        shot(page, "01_discover.png")
        human_pause()

        # ============ ③ 切店读ID ============
        if dd:
            log("③ 切店读ID验证...")
            # 纯抖店（排除已知千川绑定店）：取前 2 家
            known_qc = {"YEAE听曼专卖店", "SENMA森马伟苏专卖店"}
            pure = [s for s in dd if s["name"] not in known_qc][:2]
            for s in pure:
                shop = {"name": s["name"], "shop_id": ""}
                try:
                    sm.switch_shop(page, shop)
                    log(f"   [{shop['name']}] 切换后 shop_id={shop.get('shop_id', '')!r}")
                    check(f"切店读ID({shop['name']})", bool(shop.get("shop_id")),
                          f"shop_id={shop.get('shop_id', '')!r}")
                except Exception as e:
                    log(f"   [{shop['name']}] 切换异常: {e}")
                    check(f"切店读ID({shop['name']})", False, str(e))
                human_pause()
            # 千川绑定店保留已有ID
            qc_shop = {"name": "YEAE听曼专卖店", "shop_id": "290166323"}
            try:
                sm.switch_shop(page, qc_shop)
                check("千川绑定店ID保留", qc_shop["shop_id"] == "290166323",
                      f"shop_id={qc_shop['shop_id']!r}")
            except Exception as e:
                log(f"   YEAE听曼 切换异常: {e}")
            human_pause()

        # ============ ④ 涉税季度采集 ============
        log("④ 涉税季度采集（动态表格解析）...")
        try:
            from collectors.bill_nav import open_bill_manage, click_bill_tab, TAX_REPORT_TAB_TXT
            bill_page = open_bill_manage(page)
            click_bill_tab(bill_page, TAX_REPORT_TAB_TXT)
            time.sleep(4)
            # 点第二季度（4-6月，7/5 已生成，大概率有数据）
            try:
                bill_page.locator("text=第二季度 (4-6月)").first.click(timeout=8000)
                log("   已选择第二季度 (4-6月)")
                time.sleep(4)
            except Exception as e:
                log(f"   季度标签点击失败: {e}")
            records = _parse_table(bill_page)
            log(f"   涉税 Q2 解析 {len(records)} 行")
            if records:
                check("涉税表格解析到数据", True, f"{len(records)} 行, 列={list(records[0].keys())}")
            else:
                check("涉税表格解析到数据", False, "0 行（可能真实结构非标准 table 或季度无数据）")
            shot(bill_page, "02_tax_q2.png")
        except Exception as e:
            log(f"   涉税采集异常: {e}")
        human_pause()

        # ============ ⑤ 资金账单结构 ============
        log("⑤ 资金账单表格结构...")
        try:
            from collectors.bill_nav import click_bill_tab, FUND_BILL_TAB_TXT
            click_bill_tab(bill_page, FUND_BILL_TAB_TXT)
            time.sleep(4)
            dump_structure(bill_page, "资金账单", ["日期", "查询", "动账", "金额", "table", "tbody"])
            shot(bill_page, "03_fund_bill.png")
        except Exception as e:
            log(f"   资金账单探测异常: {e}")
        human_pause()

        # ============ ⑥ 千川财务→流水对账 ============
        log("⑥ 千川财务→流水对账（处理弹窗后）...")
        try:
            qc_page = sm.goto_qianchuan(page)
            if not qc_page:
                log("   无千川入口")
            else:
                close_modal_if_any(qc_page)
                try:
                    qc_page.click("#firstTitle_finance", timeout=8000)
                except Exception:
                    qc_page.locator("text=财务").first.click(timeout=8000)
                time.sleep(4)
                close_modal_if_any(qc_page)
                try:
                    qc_page.locator("text=流水对账").first.click(timeout=8000)
                except Exception:
                    log("   未找到流水对账入口")
                time.sleep(5)
                log(f"   流水对账页: {qc_page.url}")
                dump_structure(qc_page, "千川流水对账", ["日期", "对账", "消耗", "金额", "table", "tbody"])
                shot(qc_page, "04_qianchuan_bill.png")
        except Exception as e:
            log(f"   千川探测异常: {e}")

        # ============ 汇总 + 保持浏览器 ============
        log("=" * 60)
        log(f"真机测试结果：通过 {PASS} 项，失败 {FAIL} 项")
        log("=" * 60)
        keep_open(context)

    finally:
        pass  # 不关闭浏览器（用户偏好）

    report = os.path.join(OUT, "test_real_report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(LOG))
    log(f"报告: {report}")


if __name__ == "__main__":
    main()
