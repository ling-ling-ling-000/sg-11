# -*- coding: utf-8 -*-
"""
列出各千川账户的流水活跃日期（有实际流水的日期）

原理（2026-08-12）：
  1. attach 9222（零新会话）→ 千川 finance 页 → 「选择账户」面板提取全部账户清单
  2. 对有绑定店铺的账户：页面内 fetch 官方下载 API（全量数据）→ 统计有流水的日期
  3. 输出：账户名(店铺名) | 使用天数 | 有流水日期列表

用法：python list_qc_usage.py [start] [end] [max_accounts]
"""
import sys
import os
import re
import io
import time
import base64
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("list_qc_usage")

END = sys.argv[2] if len(sys.argv) > 2 else time.strftime("%Y-%m-%d")
START = sys.argv[1] if len(sys.argv) > 1 else time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
MAX_ACCOUNTS = int(sys.argv[3]) if len(sys.argv) > 3 else 99

FETCH_JS = """async (api) => {
    const resp = await fetch(api, {method: 'GET', credentials: 'include'});
    if (!resp.ok) {
        const txt = await resp.text().catch(() => '');
        return {ok: false, status: resp.status, body: txt.slice(0, 200)};
    }
    const buf = await resp.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = '';
    const CHUNK = 0x8000;
    for (let i = 0; i < bytes.length; i += CHUNK)
        bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
    return {ok: true, status: resp.status, len: bytes.length, b64: btoa(bin)};
}"""


def fetch_official_api(page, aadvid):
    """页面内 fetch 官方下载 API → 返回行列表 [[...], ...]"""
    api = (f"https://qianchuan.jinritemai.com/cg_trade/finance/backend/finance/transaction/download"
           f"?start_day={START}&end_day={END}&aadvid={aadvid}")
    res = page.evaluate(FETCH_JS, api)
    if not res.get("ok") or res["len"] < 500:
        return None
    raw = base64.b64decode(res["b64"])
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(raw), data_only=True)
    ws = wb.active
    rows = []
    for row in ws.iter_rows(values_only=True):
        vals = [str(v) if v is not None else "" for v in row]
        if any(vals):
            rows.append(vals)
    return rows


def parse_usage_days(rows):
    """从官方文件行解析"有流水的日期"列表
    判定口径（2026-08-12 修正）：只看【交易行为列】= 列名含 消耗/存入/转入/转出，
    排除余额类列（总余额/赠款余额/非赠款余额——账户有钱≠当天有交易）。"""
    headers = rows[0] if rows else []
    # 交易行为列索引（跳过首列日期）
    money_cols = [i for i, h in enumerate(headers[1:], start=1)
                  if any(k in h for k in ("消耗", "存入", "转入", "转出"))]
    usage_days = []
    for r in rows[1:]:
        if not r:
            continue
        date = r[0].strip()
        if len(date) != 10 or "-" not in date:
            continue  # 跳过总计行等
        vals = [r[i] if i < len(r) else "" for i in money_cols]
        if any(v not in ("", "0", "0.0", "-", "None") for v in vals):
            usage_days.append(date)
    return usage_days


def main():
    print(f"千川流水活跃日期统计 | 范围: {START} ~ {END}")
    from playwright.sync_api import sync_playwright
    p = sync_playwright().start()
    browser = None
    try:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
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
            return
        print(f"✓ 使用页面: {page.url[:70]}")

        # ① 提取账户清单：访问 finance 页触发「选择账户」面板
        page.goto("https://qianchuan.jinritemai.com/finance", wait_until="domcontentloaded", timeout=30000)
        time.sleep(6)
        body = page.inner_text("body")
        pairs = re.findall(r"([^\n]{2,40})\nID[:：]\s*(\d+)", body)
        accounts = []
        seen = set()
        for name, aid in pairs:
            name = name.strip()
            if not name or name.startswith("【停用】"):
                continue
            key = (name, aid)
            if key in seen:
                continue
            seen.add(key)
            m = re.search(r"ID[:：]\s*(\d+)", name)
            if m:
                shop_name = re.sub(r"ID[:：]\s*\d+", "", name)
                shop_name = re.sub(r"[【】\[\]]", "", shop_name).strip(" -")
                accounts.append({"name": shop_name or name, "shop_id": m.group(1),
                                 "qc_account_id": aid, "valid": True})
            else:
                accounts.append({"name": name, "shop_id": "", "qc_account_id": aid, "valid": False})
        valid = [a for a in accounts if a["valid"]]
        print(f"✓ 账户清单: 共 {len(accounts)} 个，有绑定店铺 {len(valid)} 个")

        # ② 逐账户 fetch 官方 API（一个会话内，页面内请求）
        results = []
        for i, acc in enumerate(valid[:MAX_ACCOUNTS], start=1):
            time.sleep(1)  # 请求间隔
            rows = fetch_official_api(page, acc["qc_account_id"])
            if rows is None:
                results.append((acc["name"], acc["shop_id"], "API失败", []))
                print(f"[{i}/{len(valid[:MAX_ACCOUNTS])}] {acc['name']}: 官方API失败")
                continue
            days = parse_usage_days(rows)
            results.append((acc["name"], acc["shop_id"], len(days), days))
            status = f"{len(days)}天使用" if days else "无流水"
            print(f"[{i}/{len(valid[:MAX_ACCOUNTS])}] {acc['name']} (店铺ID {acc['shop_id']}): {status}"
                  + (f" {days[:3]}{'...' if len(days)>3 else ''}" if days else ""))

        # ③ 汇总输出
        print()
        print("=" * 78)
        print(f"{'店铺名':<26s} {'店铺ID':<12s} {'使用天数':<6s} 有流水日期")
        print("-" * 78)
        for name, sid, n, days in sorted(results, key=lambda x: -x[2]):
            dstr = "、".join(days[5:]) if len(days) > 5 else "、".join(days)
            if len(days) > 5:
                dstr = "、".join(days[:5]) + f"…(+{len(days)-5}天)"
            print(f"{name:<26s} {sid:<12s} {n:<6d} {dstr}")
        print("=" * 78)
    except Exception as e:
        import traceback
        logger.error(f"执行失败: {e}")
        traceback.print_exc()
    finally:
        if browser:
            try:
                browser.close()  # 仅断开连接
            except Exception:
                pass
        try:
            p.stop()
        except Exception:
            pass


if __name__ == "__main__":
    main()
