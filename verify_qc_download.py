# -*- coding: utf-8 -*-
"""
千川流水对账下载功能验证（2026-08-09）
验证：点击下载按钮 → 捕获下载文件 → 读取内容 → 与页面明细记录数据对比一致性。

使用：python verify_qc_download.py 上官
"""
import sys
import os
import time
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("verify_qc_download")

from collectors.base import create_browser_context
from collectors.shop_manager import DD_SHOP_NAME_SEL

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
TARGET_SHOP = "回力轩艾专卖店"
DOWNLOAD_DIR = os.path.join(BASE, "output", "probe", "real")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"  {'✓' if ok else '✗'} {name} {detail}")


def get_finance_frame(page):
    for f in page.frames:
        try:
            if "cg_trade/finance" in (f.url or ""):
                return f
        except Exception:
            continue
    return None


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
                body = page.inner_text("body")[:1200]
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
        try:
            print(f"  body 摘要: {(page.inner_text('body') or '')[:200]!r}")
        except Exception:
            pass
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


def read_page_rows(frame):
    """读取页面明细记录表格（基准数据）"""
    try:
        rows = frame.query_selector_all("table tbody tr")
        return [r.inner_text().replace("\t", "|") for r in rows]
    except Exception as e:
        print(f"  读取页面表格失败: {e}")
        return []


def main():
    print(f"账号: {ACCOUNT} | 下载功能验证（店铺: {TARGET_SHOP}，查询 2026-08-01 ~ 2026-08-08）")
    if not os.path.exists(AUTH):
        print(f"⚠️ 登录态不存在: {AUTH}")
        return
    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH, headless=False, slow_mo=200,
                                                           accept_downloads=True)
        # ① 进抖店 → 等页面就绪 → 切到目标店铺
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        state = wait_page_ready(page)
        if state == "unknown":
            print("  页面未就绪，停止（若显示登录页说明登录态失效）")
            return
        from collectors.shop_manager import switch_shop, goto_qianchuan
        if state == "select_page":
            # 选择页：直接点目标店铺进入
            try:
                page.locator(f"[class*=roleItem]:has-text('{TARGET_SHOP}')").first.click(timeout=8000)
                print(f"  选择页直接进入 {TARGET_SHOP}")
                time.sleep(5)
            except Exception as e:
                print(f"  选择页点店铺失败: {e}")
        else:
            try:
                switch_shop(page, {"name": TARGET_SHOP, "shop_id": ""})
            except Exception as e:
                print(f"  切店异常: {e}")
        time.sleep(2)
        cur = current_shop_name(page)
        check(f"当前店铺={TARGET_SHOP}", TARGET_SHOP in cur, f"读到={cur[:30]!r}")
        try:
            page.wait_for_selector("text=巨量千川", timeout=20000)
            print("  ✅ 巨量千川入口已出现")
        except Exception:
            print("  ⚠️ 巨量千川入口未出现（可能当前店铺无权限）")
        qc_page = goto_qianchuan(page)
        check("跳转千川", qc_page is not None and "aavid" in (qc_page.url or ""),
              (qc_page.url if qc_page else "")[:70])
        if qc_page is None:
            return
        time.sleep(6)

        # ② 点「财务」
        try:
            qc_page.locator('[data-e2e="oc_emptyKey_home_navigatormenu_finance"]').first.click(timeout=8000)
        except Exception:
            qc_page.locator("text=财务").first.click(timeout=8000)
        time.sleep(6)
        check("进入财务页", "/finance" in qc_page.url, qc_page.url[:70])

        # ③ 定位 iframe → 点「流水对账」
        frame = get_finance_frame(qc_page)
        check("财务 iframe", frame is not None, "")
        if frame is None:
            return
        try:
            frame.locator("text=流水对账").first.click(timeout=8000)
            time.sleep(4)
        except Exception:
            pass

        # ④ 选日期（面板）2026-08-01 ~ 2026-08-08
        inp = frame.locator('input[placeholder*="开始时间"]').first
        inp.click(timeout=8000)
        time.sleep(1.5)
        ok1 = _pick_date(frame, "2026年8月", "1")
        time.sleep(0.5)
        ok2 = _pick_date(frame, "2026年8月", "8")
        check("面板选日期", ok1 and ok2, f"8月1日={ok1} 8月8日={ok2}")
        time.sleep(1)

        # ⑤ 点「立刻开始该时间段对账」
        try:
            frame.locator("text=立刻开始该时间段对账").first.click(timeout=8000)
            print("  ✅ 已点对账")
        except Exception as e:
            print(f"  点对账失败: {e}")
        time.sleep(6)

        # ⑥ 读取页面明细记录（基准）
        page_rows = read_page_rows(frame)
        check("页面表格有数据", len(page_rows) > 1, f"{len(page_rows)} 行")
        print(f"  页面基准行数: {len(page_rows)}")
        for r in page_rows[:3]:
            print(f"    {r[:80]}")

        # ⑦ 监听下载 → 点击下载按钮
        dl_path = os.path.join(DOWNLOAD_DIR, "qc_download_test")
        try:
            with qc_page.expect_download(timeout=30000) as dl_info:
                frame.locator("[class*=download-wrap]").first.click(timeout=8000)
            dl = dl_info.value
            print(f"  下载文件名: {dl.suggested_filename}")
            dl_path = os.path.join(DOWNLOAD_DIR, dl.suggested_filename)
            dl.save_as(dl_path)
            check("下载成功并保存", os.path.exists(dl_path), os.path.basename(dl_path))
        except Exception as e:
            check("下载捕获", False, str(e)[:100])

        # ⑧ 读取下载文件内容
        file_rows = []
        if os.path.exists(dl_path):
            fname = dl_path.lower()
            if fname.endswith((".xlsx", ".xls")):
                from openpyxl import load_workbook
                wb = load_workbook(dl_path, data_only=True)
                ws = wb.active
                for row in ws.iter_rows(values_only=True):
                    vals = [str(v) if v is not None else "" for v in row]
                    if any(vals):
                        file_rows.append("|".join(vals))
            elif fname.endswith(".csv"):
                import csv
                with open(dl_path, encoding="utf-8-sig", newline="") as f:
                    for row in csv.reader(f):
                        if any(row):
                            file_rows.append("|".join(row))
            else:
                # 未知格式：读前 2000 字节判断
                with open(dl_path, "rb") as f:
                    head = f.read(2000)
                print(f"  文件头(hex): {head[:60]}")
                check("文件内容读取", False, "未知格式，仅打印头部")
            print(f"  文件内容行数: {len(file_rows)}")
            for r in file_rows[:3]:
                print(f"    {r[:100]}")

            # ⑨ 对比一致性
            if file_rows and page_rows:
                # 对比：页面数据行 vs 文件数据行（忽略表头/总计行差异，按日期行对比）
                page_dates = {}
                for r in page_rows:
                    parts = r.split("|")
                    if parts and len(parts[0]) == 10 and "-" in parts[0]:
                        page_dates[parts[0]] = r
                file_dates = {}
                for r in file_rows:
                    parts = r.split("|")
                    for p in parts:
                        if len(p) == 10 and "-" in p:
                            file_dates[p] = r
                            break
                common = set(page_dates) & set(file_dates)
                same = all(page_dates[d] == file_dates[d] for d in common)
                check("下载内容与页面数据一致", len(common) > 0 and same,
                      f"共同日期 {len(common)} 个，内容一致={same}")
                if common and not same:
                    for d in list(common)[:2]:
                        print(f"    页面: {page_dates[d][:80]}")
                        print(f"    文件: {file_dates[d][:80]}")
            else:
                check("下载内容与页面数据一致", False, "文件或页面无数据可比")
        else:
            check("文件内容读取", False, "文件不存在")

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


def _pick_date(frame, month_label, day):
    """在日期面板内点日期（Playwright 真实点击）"""
    try:
        view = frame.locator(
            f".byted-finance-date-view:has(.byted-finance-date-title:text-is(\"{month_label}\"))")
        cell = view.locator(f"span:text-is(\"{day}\"), div:text-is(\"{day}\")").first
        cell.click(timeout=5000)
        return True
    except Exception:
        return False


if __name__ == "__main__":
    main()
