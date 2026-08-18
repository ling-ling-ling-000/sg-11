# -*- coding: utf-8 -*-
"""
资金账单方案B 端到端测试（2026-08-09）
流程 = 生产代码完整链路：进后台 → 切店(回力轩艾) → 导航资金账单
     → 接口直调拉全 633 条 → 字段映射 → 导出 xlsx → 验证文件内容
"""
import sys
import os
import time
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("e2e")

AUTH = os.path.join(BASE, "storage", "auth_上官.json")
SHOP = {"name": "回力轩艾专卖店", "shop_id": ""}
START, END = "2026-07-01", "2026-07-31"

results = []
def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"  {'✅' if ok else '❌'} {name} {detail}")

from collectors.fund_bill import collect_fund_bill
from exporter import export_fund_bill
from openpyxl import load_workbook

print("=" * 60)
print("资金账单方案B 端到端测试（回力轩艾 2026-07-01 ~ 07-31）")
print("=" * 60)

t0 = time.time()
records = collect_fund_bill(AUTH, SHOP, START, END, headless=True)
elapsed = time.time() - t0
print(f"\n采集耗时: {elapsed:.1f}s")

check("采集返回记录数=633", len(records) == 633, f"{len(records)} 条")
if records:
    check("首条含动账时间", "动账时间" in records[0], list(records[0].keys())[:3])
    check("金额已转元", isinstance(records[0].get("动账金额(元)"), float),
          str(records[0].get("动账金额(元)")))

# 导出
out = export_fund_bill(records, SHOP["name"], "49960681", "output")
print(f"\n导出文件: {out}")
check("导出文件存在", os.path.exists(out), f"{os.path.getsize(out)} 字节")

# 验证文件内容
wb = load_workbook(out, data_only=True)
ws = wb.active
check("文件行数=634(表头+633)", ws.max_row == 634, f"max_row={ws.max_row}")
check("文件列数=21", ws.max_column == 21, f"max_column={ws.max_column}")
dates = set()
amounts = []
for row in ws.iter_rows(min_row=2, values_only=True):
    if row and row[0]:
        dates.add(str(row[0])[:10])
    if row and row[4] is not None:
        amounts.append(row[4])
print(f"\n日期覆盖: {len(dates)} 天（{min(dates)} ~ {max(dates)}）")
check("日期覆盖7月", "2026-07-01" in dates and "2026-07-31" in dates,
      f"{min(dates)}~{max(dates)}")
check("金额非全零", any(a != 0 for a in amounts),
      f"非零金额 {sum(1 for a in amounts if a != 0)} 条，总额 {round(sum(a for a in amounts if isinstance(a,(int,float))),2)}")

print("\n" + "=" * 60)
ok = sum(1 for _, o in results if o)
print(f"端到端测试：通过 {ok}/{len(results)}")
print("=" * 60)
sys.exit(0 if ok == len(results) else 1)
