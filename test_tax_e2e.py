# -*- coding: utf-8 -*-
"""
涉税信息报送数据导出 端到端测试（2026-08-09）
流程 = 生产代码完整链路：进后台 → 切店(回力轩艾) → 导航涉税
     → URL 驱动选季度(2026Q2) → 动态表格解析 → 双模式导出 → 验证
"""
import sys
import os
import time
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("tax_e2e")

AUTH = os.path.join(BASE, "storage", "auth_上官.json")
SHOP = {"name": "回力轩艾专卖店", "shop_id": ""}
# 2026-04-01 → 2026Q2（4-6月，涉税按季度报送；7月5日已生成 Q2 数据）
START = "2026-04-01"

results = []
def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"  {'✅' if ok else '❌'} {name} {detail}")

from collectors.tax_report import collect_tax_report, date_to_quarter
from exporter import export_tax_report
from openpyxl import load_workbook

print("=" * 60)
print("涉税信息报送数据导出 端到端测试（回力轩艾 2026Q2）")
print("=" * 60)

y, q = date_to_quarter(START)
print(f"季度换算: {START} → {y}Q{q}")
check("季度换算正确", (y, q) == (2026, 2), f"{y}Q{q}")

t0 = time.time()
result = collect_tax_report(AUTH, SHOP, START, START, headless=True)
elapsed = time.time() - t0
print(f"\n采集耗时: {elapsed:.1f}s")
quarter = result.get("quarter", "")
records = result.get("records", [])
print(f"季度: {quarter} | 记录数: {len(records)}")
check("返回季度=2026Q2", quarter == "2026Q2", quarter)
check("采集到数据", len(records) > 0, f"{len(records)} 条")
if records:
    check("首条含报送日期列", any("时间" in k or "日期" in k or "月份" in k for k in records[0].keys()),
          str(list(records[0].keys())[:6]))
    print(f"列名: {list(records[0].keys())}")

# 导出：季度汇总（默认）
outs_q = export_tax_report(records, SHOP["name"], "49960681", "output", mode="quarter", quarter=quarter)
print(f"\n季度汇总导出: {outs_q}")
check("季度汇总=1个文件", len(outs_q) == 1, str([os.path.basename(p) for p in outs_q]))
if outs_q:
    check("季度汇总文件存在", os.path.exists(outs_q[0]), f"{os.path.getsize(outs_q[0])} 字节")

# 导出：按月拆分
outs_m = export_tax_report(records, SHOP["name"], "49960681", "output", mode="month", quarter=quarter)
print(f"按月拆分导出: {[os.path.basename(p) for p in outs_m]}")
check("按月拆分文件数>0", len(outs_m) > 0, f"{len(outs_m)} 个")

# 验证季度汇总文件内容
if outs_q:
    wb = load_workbook(outs_q[0], data_only=True)
    ws = wb.active
    check("季度汇总行数=表头+记录", ws.max_row == len(records) + 1, f"max_row={ws.max_row}")
    check("季度汇总列数>0", ws.max_column > 0, f"{ws.max_column} 列")

print("\n" + "=" * 60)
ok = sum(1 for _, o in results if o)
print(f"涉税端到端测试：通过 {ok}/{len(results)}")
print("=" * 60)
sys.exit(0 if ok == len(results) else 1)
