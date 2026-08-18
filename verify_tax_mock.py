# verify_tax_mock.py — 涉税信息报送导出功能 空账号测试
# ============================================================
# 目的：不碰真实账号（上官风控静默期），用【本地模拟涉税页 + 真实 Chromium +
#       真实生产代码（tax_report._parse_table + exporter.export_tax_report）】
#       验证涉税「解析 + 双模式导出」完整链路。
# 说明：collect_tax_report 内部 goto 真实域名无法 mock，本测试聚焦其核心产出部分
#       （表格解析 + 导出），导航/URL 链路已由资金账单 e2e（同 navigate_to_bill_page）验证。
# 用法：python verify_tax_mock.py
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
MOCK_HTML = os.path.join(VERIFY_DIR, "mock_tax.html")
DUMMY_AUTH = os.path.join(VERIFY_DIR, "dummy_auth.json")
OUT_DIR = os.path.join(VERIFY_DIR, "tax_mock_out")
os.makedirs(VERIFY_DIR, exist_ok=True)
os.makedirs(OUT_DIR, exist_ok=True)

# 虚拟登录态（空 cookie）
with open(DUMMY_AUTH, "w", encoding="utf-8") as f:
    json.dump({"cookies": [], "origins": []}, f)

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


from collectors.base import create_browser_context
from collectors.tax_report import _parse_table
from exporter import export_tax_report
from openpyxl import load_workbook


def main():
    log("=" * 60)
    log("涉税信息报送导出功能 空账号测试（模拟页 + 真实代码，零风控）")
    log("=" * 60)
    p = browser = None
    try:
        p, browser, context, page = create_browser_context(DUMMY_AUTH, headless=False, slow_mo=120)

        # ① 加载模拟涉税页
        page.goto(f"http://127.0.0.1:{PORT}/mock_tax.html", wait_until="load", timeout=15000)
        time.sleep(1.5)
        log(f"① 模拟涉税页已加载: {page.url}")
        body = page.inner_text("body")
        check("页面含涉税标题", "涉税信息报送数据" in body)
        check("页面含数据明细", "数据明细" in body)
        check("说明文案(季度)存在", "第二季度（4-6月）" in body)

        # ② 真实代码解析模拟表格
        log("② _parse_table 解析数据明细表格...")
        records = _parse_table(page)
        check("解析 6 行数据", len(records) == 6, f"{len(records)} 行")
        if records:
            check("表头含报送数据时间", "报送数据时间" in records[0],
                  str(list(records[0].keys())))
            check("首行值正确", records[0].get("报送数据时间") == "2026-04-01"
                  and records[0].get("收入净额合计") == "12000.00",
                  f"{records[0].get('报送数据时间')} 净额={records[0].get('收入净额合计')}")

        # ③ 导出：季度汇总（mode=quarter）
        log("③ export_tax_report mode=quarter 季度汇总...")
        outs_q = export_tax_report(records, "回力轩艾专卖店", "49960681", OUT_DIR,
                                   mode="quarter", quarter="2026Q2")
        check("季度汇总=1个文件", len(outs_q) == 1,
              str([os.path.basename(f) for f in outs_q]))
        check("季度汇总命名", os.path.basename(outs_q[0]) == "涉税信息报送数据-回力轩艾专卖店-49960681-软件.xlsx",
              os.path.basename(outs_q[0]))
        wb = load_workbook(outs_q[0], data_only=True)
        ws = wb.active
        check("季度汇总行数=表头+6", ws.max_row == 7, f"max_row={ws.max_row}")
        check("季度汇总列数=7", ws.max_column == 7, f"max_column={ws.max_column}")

        # ④ 导出：按月拆分（mode=month）
        log("④ export_tax_report mode=month 按月拆分...")
        outs_m = export_tax_report(records, "回力轩艾专卖店", "49960681", OUT_DIR,
                                   mode="month", quarter="2026Q2")
        names_m = sorted(os.path.basename(f) for f in outs_m)
        check("按月拆分=3个文件(4/5/6月)", len(outs_m) == 3, str(names_m))
        check("4月文件命名含月份", any("2026-04" in n for n in names_m), str(names_m))
        check("5月文件命名含月份", any("2026-05" in n for n in names_m), str(names_m))
        check("6月文件命名含月份", any("2026-06" in n for n in names_m), str(names_m))
        # 4月文件内容 = 2 行
        p_apr = [f for f in outs_m if "2026-04" in os.path.basename(f)][0]
        wb_m = load_workbook(p_apr, data_only=True)
        check("4月文件行数=表头+2", wb_m.active.max_row == 3, f"max_row={wb_m.active.max_row}")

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

    log("=" * 60)
    log(f"涉税空账号测试：通过 {PASS} 项，失败 {FAIL} 项")
    log("=" * 60)
    report = os.path.join(VERIFY_DIR, "verify_tax_mock_report.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(LOG))
    log(f"报告: {report}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
