# probe_all_in_one.py
# 一体化全量探测（单账号 · 单次登录 · 单浏览器会话）
# ============================================================
# 目的：一次登录完成所有探测，避免为每个探测点反复打开浏览器/退出登录。
# 流程（同一会话内顺序执行）：
#   ① 抖店后台（店铺选择页 → 全部店铺）
#   ② 抖店工作台（右上角店铺名/头像结构）
#   ③ 跳转千川（SSO 自动登录）
#   ④ 千川账户信息页（绑定店铺 + ID + 千川账号ID）
#   ⑤ 千川「财务 → 流水对账」页结构（日期控件/表格）
#   ⑥ 返回抖店 → 资金账单页结构
#   ⑦ 涉税信息报送页结构
#   ⑧ 汇总报告 + 全部截图
#
# 用法：python probe_all_in_one.py 账号名
# 示例：python probe_all_in_one.py 上官
# ============================================================

import os
import sys
import time
import json
import re

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH_FILE = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
PROBE_DIR = os.path.join(BASE, "output", "probe", "allinone")
os.makedirs(PROBE_DIR, exist_ok=True)

LOG = []
def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.append(line)

def shot(page, name):
    """截图（失败不影响流程）"""
    try:
        page.screenshot(path=os.path.join(PROBE_DIR, f"{ACCOUNT}_{name}.png"))
    except Exception:
        pass

def dump_filtered(page, title, keywords, max_els=50):
    """输出含关键词的元素结构（class/文本/属性）"""
    log(f"--- DOM: {title} ---")
    try:
        data = page.evaluate("""() => {
            const out = [];
            for (const el of document.querySelectorAll('[class],[data-testid],[id]')) {
                if (out.length >= 60) break;
                const cls = (typeof el.className === 'string') ? el.className : '';
                const attrs = [];
                for (const a of el.attributes) attrs.push(a.name + '=' + (a.value||'').slice(0,25));
                const t = (el.innerText || '').trim().replace(/\\n+/g, ' ').slice(0, 60);
                out.push({cls: cls.slice(0, 85), text: t, tag: el.tagName,
                          attrs: attrs.join(' ').slice(0, 70), id: el.id || ''});
            }
            return out;
        }""")
        kws = [k.lower() for k in keywords]
        n = 0
        for d in data:
            hay = (d['cls'] + ' ' + d['text'] + ' ' + d['attrs'] + ' ' + d['id']).lower()
            if any(k in hay for k in kws):
                log(f"  <{d['tag']}#{d['id']}> cls={d['cls']!r}")
                if d['text']: log(f"       text={d['text']!r}")
                if d['attrs']: log(f"       attrs={d['attrs']!r}")
                n += 1
        if n == 0:
            log("  (无匹配元素)")
    except Exception as e:
        log(f"  DOM 探测失败: {e}")

def dump_text_around(page, keyword, before=30, after=120):
    """输出页面中含关键词的上下文文本"""
    try:
        body = page.inner_text("body")
        if keyword in body:
            idx = body.find(keyword)
            log(f"  含「{keyword}」: ...{body[max(0,idx-before):idx+after]!r}")
            return True
    except Exception:
        pass
    return False


from playwright.sync_api import sync_playwright

def main():
    if not os.path.exists(AUTH_FILE):
        log(f"❌ 登录态不存在: {AUTH_FILE}")
        return
    log(f"账号: {ACCOUNT} | 一体化全量探测开始（单会话）")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, slow_mo=350)
        context = browser.new_context(
            storage_state=AUTH_FILE,
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )
        page = context.new_page()

        # ============ ① 抖店后台 + 店铺选择页 ============
        log("① 访问抖店后台...")
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        time.sleep(6)
        log(f"   URL: {page.url} | 登录态: {'有效' if 'login' not in page.url else '失效'}")
        if "login" in page.url:
            log("   ❌ 登录态失效，停止（不重新扫码）")
            browser.close()
            return
        shot(page, "01_doudian_backend")

        # 防御性读取 body（SPA 导航中可能失败，重试）
        body0 = ""
        for _try in range(3):
            try:
                body0 = page.inner_text("body", timeout=10000)
                break
            except Exception:
                time.sleep(3)
        if "请选择店铺" in body0:
            log("   检测到店铺选择页，提取全部店铺...")
            try:
                shops = page.evaluate("""() => {
                    const out = [];
                    for (const el of document.querySelectorAll('[class*="roleItem"]')) {
                        const name = el.querySelector('[class*="introName"]');
                        const descs = el.querySelectorAll('[class*="introDescItem"]');
                        if (name) out.push({name: name.innerText.trim(),
                            desc: Array.from(descs).map(d => d.innerText.trim()).join('/')});
                    }
                    return out;
                }""")
                log(f"   发现店铺 {len(shops)} 家:")
                for s in shops:
                    log(f"     - {s['name']} | {s['desc']}")
                with open(os.path.join(PROBE_DIR, f"{ACCOUNT}_shops.json"), "w", encoding="utf-8") as f:
                    json.dump(shops, f, ensure_ascii=False, indent=2)
                # 选第一个进入工作台
                try:
                    page.locator('[class*="roleItem"]').first.click(timeout=5000)
                    time.sleep(5)
                    log("   已进入第一个店铺工作台")
                except Exception as e:
                    log(f"   进入工作台失败: {e}")
            except Exception as e:
                log(f"   提取店铺失败: {e}")
            shot(page, "02_shop_select")
        else:
            log("   未出现店铺选择页（单店铺账号）")

        # ============ ② 抖店工作台结构 ============
        log("② 抖店工作台结构...")
        dump_filtered(page, "工作台店铺名/头像", ["headerShopName", "userIcon", "shopName", "avatar", "userName"])
        dump_text_around(page, "巨量千川")
        shot(page, "03_doudian_workbench")

        # ============ ③ 跳转千川 ============
        log("③ 跳转千川...")
        qc_page = None
        try:
            nav_count = page.locator("text=巨量千川").count()
            if nav_count == 0:
                log("   无「巨量千川」导航（该账号无千川权限），跳过千川部分")
            else:
                page.locator("text=巨量千川").first.click(timeout=10000)
                time.sleep(2)
                try:
                    page.locator(".index_floatLayer", has_text="资金管理").first.click(timeout=5000)
                except Exception:
                    page.locator("text=资金管理").first.click(timeout=5000)
                time.sleep(7)
                if len(context.pages) > 1:
                    qc_page = context.pages[-1]
                else:
                    qc_page = page
                log(f"   千川URL: {qc_page.url}")
                shot(qc_page, "04_qianchuan_home")
        except Exception as e:
            log(f"   跳转千川失败: {e}")

        # ============ ④ 千川账户信息页 ============
        if qc_page:
            log("④ 千川账户信息页...")
            try:
                qc_page.locator('[class*="avatar"]').first.click(timeout=6000)
                time.sleep(3)
                shot(qc_page, "05_qianchuan_account")
                for kw in ["账户名称", "主体名称", "绑定店铺", "我的角色", "账户ID"]:
                    dump_text_around(qc_page, kw)
            except Exception as e:
                log(f"   账户信息页失败: {e}")

            # ============ ⑤ 千川财务 → 流水对账 ============
            # 用户确认路径（2026-08-07）：打开千川 → 点击顶部导航栏「财务」
            # → 新页面 → 【左边导航栏】找「流水对账」按钮
            log("⑤ 千川财务 → 流水对账（顶部「财务」→ 左侧「流水对账」）...")
            try:
                # ① 点击千川顶部导航「财务」
                try:
                    qc_page.click("#firstTitle_finance", timeout=6000)
                    time.sleep(4)
                except Exception:
                    qc_page.locator("text=财务").first.click(timeout=6000)
                    time.sleep(4)
                shot(qc_page, "06_qianchuan_finance")
                log(f"   财务页URL: {qc_page.url}")
                dump_filtered(qc_page, "财务页左侧导航", ["流水对账", "账户余额", "充值", "转账", "账单", "资金", "对账", "财务"])
                # ② 点击【左边导航栏】的「流水对账」
                try:
                    qc_page.locator("text=流水对账").first.click(timeout=6000)
                    time.sleep(5)
                    shot(qc_page, "07_qianchuan_bill")
                    log(f"   流水对账页URL: {qc_page.url}")
                    dump_filtered(qc_page, "流水对账页", ["日期", "时间", "金额", "类型", "状态", "导出", "查询", "流水"])
                    dump_text_around(qc_page, "流水对账")
                except Exception as e:
                    log(f"   未找到「流水对账」入口: {e}")
                    dump_filtered(qc_page, "财务页全部文本", ["财务", "对账", "流水", "账单", "充值", "余额"])
            except Exception as e:
                log(f"   财务页探测失败: {e}")

        # ============ ⑥ 抖店资金账单（用户路径：左侧导航「账单管理」） ============
        log("⑥ 抖店资金账单（账单管理→资金账单）...")
        bill_page = None
        try:
            # 显式切换到抖商标签页（按域名匹配，绝不误用千川页）
            dd_pages = [pg for pg in context.pages if "fxg.jinritemai" in pg.url]
            if dd_pages:
                page = dd_pages[0]
                page.bring_to_front()
                log(f"   已切回抖商标签页: {page.url}")
            else:
                log("   ⚠️ 未找到抖商标签页，导航到抖商后台")
                page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                          wait_until="domcontentloaded", timeout=20000)
                time.sleep(5)
            from collectors.bill_nav import open_bill_manage, click_bill_tab, FUND_BILL_TAB_TXT, TAX_REPORT_TAB_TXT
            bill_page = open_bill_manage(page)
            log(f"   账单管理界面URL: {bill_page.url}")
            shot(bill_page, "08_bill_manage")
            dump_filtered(bill_page, "账单管理顶部导航", ["资金账单", "涉税", "账单", "账户", "导出", "提现"])
            click_bill_tab(bill_page, FUND_BILL_TAB_TXT)
            shot(bill_page, "08_doudian_bill")
            log(f"   资金账单页URL: {bill_page.url}")
            dump_filtered(bill_page, "资金账单页", ["日期", "金额", "订单", "类型", "状态", "查询", "导出", "账期"])
            dump_text_around(bill_page, "资金账单")
        except Exception as e:
            log(f"   资金账单页失败: {e}")

        # ============ ⑦ 涉税信息报送（账单管理→涉税） ============
        log("⑦ 涉税信息报送（账单管理→涉税）...")
        try:
            if bill_page:
                click_bill_tab(bill_page, TAX_REPORT_TAB_TXT)
                shot(bill_page, "09_doudian_tax")
                dump_filtered(bill_page, "涉税信息页", ["涉税", "日期", "金额", "报送", "单据", "查询", "导出"])
                dump_text_around(bill_page, "涉税")
            else:
                log("   账单管理界面未打开，跳过")
        except Exception as e:
            log(f"   涉税信息页失败: {e}")

        browser.close()

    report = os.path.join(PROBE_DIR, f"probe_allinone_{ACCOUNT}_report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(LOG))
    log(f"一体化探测完成，报告: {report}")
    log("截图目录: " + PROBE_DIR)

if __name__ == "__main__":
    main()
