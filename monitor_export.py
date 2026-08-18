# -*- coding: utf-8 -*-
"""监控 8012 上官-6 全量账号中心导出任务（2026-08-17 用户要求：未采完即暂停则自动诊断）。
轮询 /api/status 直到任务结束；异常中断（成功<20店）时输出诊断信息（最近日志）。
"""
import json
import time
import urllib.request

LOG = r"D:\测试\down_bill_software\log\error_20260817.log"
STATUS_URL = "http://127.0.0.1:8012/api/status"
TOTAL_SHOPS = 20
TIMEOUT_MIN = 25  # 超过 25 分钟强制结束监控（正常应 10 分钟左右）

start = time.time()
last_progress = -1
while time.time() - start < TIMEOUT_MIN * 60:
    try:
        d = json.loads(urllib.request.urlopen(STATUS_URL, timeout=5).read())["data"]
    except Exception as e:
        print(f"[监控] 查询失败: {e}")
        time.sleep(10)
        continue
    running = d.get("running")
    rs = (d.get("last_result") or {}).get("results") or []
    ok = [r for r in rs if r.get("success") and r.get("task") == "account_center"
          and r.get("shop") != "多店铺盘点"]
    fail = [r for r in rs if not r.get("success")]
    n = len(ok)
    if n != last_progress:
        print(f"[监控] {time.strftime('%H:%M:%S')} 进度 {n}/{TOTAL_SHOPS} running={running} 失败={len(fail)}")
        last_progress = n
    if not running:
        if n >= TOTAL_SHOPS:
            print("[监控] ✅ 任务正常完成（全部店铺采集成功）")
        else:
            print(f"[监控] ❌ 任务提前结束！成功 {n}/{TOTAL_SHOPS}，失败 {len(fail)}")
            print("===== 最近关键日志（诊断） =====")
            try:
                lines = open(LOG, encoding="utf-8").readlines()
                # 取最后 60 行中有关键词的
                keys = ("失败", "ERROR", "超时", "校验", "被踢", "风控", "全局锁", "Exception", "error")
                tail = [l.strip() for l in lines[-80:] if any(k in l for k in keys)]
                for l in tail[-25:]:
                    print(" ", l[:160])
            except Exception as e:
                print("  日志读取失败:", e)
        break
    time.sleep(20)
else:
    print(f"[监控] ⏰ 超时 {TIMEOUT_MIN} 分钟仍 running={running}，人工介入")
print("[监控] 监控结束")
