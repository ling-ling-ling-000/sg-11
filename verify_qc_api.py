# -*- coding: utf-8 -*-
"""
方案2验证：千川官方下载 API 直调（带登录态 cookie，零新浏览器会话）

背景（2026-08-12 用户决策）：
  页面表格解析只能拿到页面渲染的行（约10天/有限行数）→ 内容不全；
  官方 API `GET /cg_trade/finance/backend/finance/transaction/download?start_day&end_day&aadvid`
  返回完整官方文件（8/9 已发现并验证下载内容与页面一致，但当时是手动点击下载）。
  本脚本验证：直接用 auth_*.json 的 cookie 调该 API，若成功 → 全自动全量导出。

用法：python verify_qc_api.py 账号名 [aadvid] [start_day] [end_day]
默认：账号=上官，aadvid=1775030035856384（回力轩艾，8/12 日志确认），日期=近30天
"""
import sys
import os
import time
import json
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("verify_qc_api")

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AADVID = sys.argv[2] if len(sys.argv) > 2 else "1775030035856384"
END = sys.argv[4] if len(sys.argv) > 4 else time.strftime("%Y-%m-%d")
START = sys.argv[3] if len(sys.argv) > 3 else time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))

AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
SAVE_DIR = os.path.join(BASE, "output", "probe", "qc_api")
os.makedirs(SAVE_DIR, exist_ok=True)
SAVE = os.path.join(SAVE_DIR, f"{ACCOUNT}_{START}_{END}_aadvid{AADVID}.xlsx")

API = ("https://qianchuan.jinritemai.com/cg_trade/finance/backend/finance/transaction/download"
       f"?start_day={START}&end_day={END}&aadvid={AADVID}")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


def parse_download_file(path):
    """解析下载文件（xlsx/csv），返回行数与前3行"""
    rows = []
    fname = path.lower()
    try:
        if fname.endswith((".xlsx", ".xls")):
            from openpyxl import load_workbook
            wb = load_workbook(path, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) if v is not None else "" for v in row]
                if any(vals):
                    rows.append("|".join(vals))
        elif fname.endswith(".csv"):
            import csv
            with open(path, encoding="utf-8-sig", newline="") as f:
                for row in csv.reader(f):
                    if any(row):
                        rows.append("|".join(row))
        else:
            with open(path, "rb") as f:
                head = f.read(500)
            print(f"  未知格式文件头(hex前80): {head[:80]}")
            return [], f"未知格式（{len(head)}字节）"
    except Exception as e:
        return [], str(e)
    return rows, ""


def main():
    print(f"账号: {ACCOUNT} | aadvid: {AADVID} | 范围: {START} ~ {END}")
    print(f"登录态: {AUTH}（存在={os.path.exists(AUTH)}）")
    if not os.path.exists(AUTH):
        print("✗ 登录态不存在，请先登录")
        return

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        # APIRequestContext：加载登录态 cookie，不打开任何页面（零会话）
        ctx = p.request.new_context(
            storage_state=AUTH,
            user_agent=UA,
            extra_http_headers={
                "Referer": "https://qianchuan.jinritemai.com/",
                "Accept": "application/octet-stream, application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
            },
        )
        print(f"\n请求: GET {API[:120]}...")
        t0 = time.time()
        try:
            r = ctx.get(API, timeout=60000)
            cost = time.time() - t0
        except Exception as e:
            print(f"✗ 请求异常: {type(e).__name__}: {e}")
            ctx.dispose()
            return

        print(f"✓ 响应 {r.status}（{cost:.1f}s）")
        ct = r.headers.get("content-type", "")
        print(f"  content-type: {ct}")
        body = r.body()
        print(f"  响应体 {len(body)} 字节")

        if r.status == 200 and len(body) > 500:
            with open(SAVE, "wb") as f:
                f.write(body)
            print(f"✓ 已保存: {SAVE}")
            rows, err = parse_download_file(SAVE)
            if err:
                print(f"✗ 解析失败: {err}")
            else:
                print(f"✓ 文件行数: {len(rows)}（含表头/总计）")
                for line in rows[:3]:
                    print(f"    {line[:120]}")
                if rows:
                    print("  ...")
                    for line in rows[-2:]:
                        print(f"    {line[:120]}")
        else:
            print(f"✗ 请求未成功或内容为空")
            txt = ""
            try:
                txt = body.decode("utf-8", "ignore")[:300]
            except Exception:
                pass
            print(f"  响应内容: {txt}")
            print("  可能原因：aadvid 错误 / cookie 过期 / 接口需其他参数")
        ctx.dispose()


if __name__ == "__main__":
    main()
