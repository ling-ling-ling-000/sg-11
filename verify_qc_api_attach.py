# -*- coding: utf-8 -*-
"""
方案2验证（attach 版）：在 9222 受控浏览器页面上下文内 fetch 官方下载 API

背景：auth_*.json 文件 cookie 已失效（8/12 实测 API 返回"登录鉴权失败"），
      但 9222 受控浏览器实时会话有效（16:51 导出成功）。
      页面内 fetch = 浏览器原生请求（自动携带全部 cookie/头/指纹），
      零新会话（attach 复用），风控最优。

用法：python verify_qc_api_attach.py [aadvid] [start_day] [end_day]
默认：aadvid=1775030035856384（回力轩艾），日期=近30天
输出：output/probe/qc_api/{aadvid}_{start}_{end}.xlsx
"""
import sys
import os
import time
import json
import base64
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("verify_qc_api_attach")

AADVID = sys.argv[1] if len(sys.argv) > 1 else "1775030035856384"
END = sys.argv[3] if len(sys.argv) > 3 else time.strftime("%Y-%m-%d")
START = sys.argv[2] if len(sys.argv) > 2 else time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))

SAVE_DIR = os.path.join(BASE, "output", "probe", "qc_api")
os.makedirs(SAVE_DIR, exist_ok=True)
SAVE = os.path.join(SAVE_DIR, f"{AADVID}_{START}_{END}.xlsx")

API = ("https://qianchuan.jinritemai.com/cg_trade/finance/backend/finance/transaction/download"
       f"?start_day={START}&end_day={END}&aadvid={AADVID}")


def parse_download_file(path):
    """解析下载文件，返回 (行数, 前3行)"""
    rows = []
    try:
        if path.lower().endswith((".xlsx", ".xls")):
            from openpyxl import load_workbook
            wb = load_workbook(path, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) if v is not None else "" for v in row]
                if any(vals):
                    rows.append("|".join(vals))
        elif path.lower().endswith(".csv"):
            import csv
            with open(path, encoding="utf-8-sig", newline="") as f:
                for row in csv.reader(f):
                    if any(row):
                        rows.append("|".join(row))
        else:
            with open(path, "rb") as f:
                head = f.read(200)
            print(f"  未知格式文件头: {head[:60]}")
            return 0, []
    except Exception as e:
        print(f"  解析失败: {e}")
        return 0, []
    return len(rows), rows[:3]


def main():
    print(f"方案2 attach 验证 | aadvid: {AADVID} | 范围: {START} ~ {END}")
    print(f"API: {API[:130]}...")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        # 找千川 finance/home 页面（同源发起 fetch）
        page = None
        for c in browser.contexts:
            for pg in c.pages:
                if "qianchuan.jinritemai.com" in pg.url:
                    page = pg
                    break
            if page:
                break
        if page is None:
            print("✗ 9222 中无千川页面")
            browser.close()
            return
        print(f"✓ 使用页面: {page.url[:80]}")

        # 页面内 fetch 下载 → base64 传回
        t0 = time.time()
        js = """async (api) => {
            const resp = await fetch(api, {method: 'GET', credentials: 'include'});
            if (!resp.ok) {
                const txt = await resp.text().catch(() => '');
                return {ok: false, status: resp.status, body: txt.slice(0, 300)};
            }
            const ct = resp.headers.get('content-type') || '';
            const buf = await resp.arrayBuffer();
            // 转 base64（分块避免栈溢出）
            const bytes = new Uint8Array(buf);
            let bin = '';
            const CHUNK = 0x8000;
            for (let i = 0; i < bytes.length; i += CHUNK) {
                bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
            }
            return {ok: true, status: resp.status, ct: ct, len: bytes.length,
                    b64: btoa(bin)};
        }"""
        try:
            res = page.evaluate(js, API)
        except Exception as e:
            print(f"✗ 页面执行异常: {type(e).__name__}: {e}")
            browser.close()
            return
        cost = time.time() - t0

        if not res.get("ok"):
            print(f"✗ HTTP {res.get('status')}: {res.get('body', '')[:200]}")
            browser.close()
            return

        print(f"✓ HTTP {res['status']} | content-type: {res.get('ct','')} | {res['len']} 字节（{cost:.1f}s）")
        if res["len"] < 500:
            print("✗ 内容过小，可能仍是 JSON 错误")
            browser.close()
            return

        raw = base64.b64decode(res["b64"])
        with open(SAVE, "wb") as f:
            f.write(raw)
        print(f"✓ ��保存: {SAVE}")

        n, head = parse_download_file(SAVE)
        if n:
            print(f"✓ 文件行数: {n}（含表头/总计）")
            for line in head:
                print(f"    {line[:120]}")
        else:
            print("⚠️ 文件存在但未能解析出行（查看文件头判断格式）")
        browser.close()  # 仅断开连接，不关浏览器窗口


if __name__ == "__main__":
    main()
