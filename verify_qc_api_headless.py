# -*- coding: utf-8 -*-
"""
方案3验证：完全独立官方 API（不依赖 9222）

背景（2026-08-12 用户需求）：不通过 9222 做中间过渡，直接使用官方 API。
关键发现：auth_*.json 的关键 cookie 未过期；之前 APIRequestContext 独立请求
被拒（"登录鉴权失败"）疑似因"无页面请求"缺浏览器指纹被风控，而非 cookie 失效。
本脚本验证：headless 浏览器（auth 文件）→ 打开千川 finance 页 → 页面内 fetch
官方下载 API。若成功 → 完全独立全自动方案成立。

⚠️ 风控：headless 会话是风控消耗，单次测试，勿重复跑。

用法：python verify_qc_api_headless.py [账号] [aadvid] [start] [end]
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
logger = logging.getLogger("verify_qc_api_headless")

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AADVID = sys.argv[2] if len(sys.argv) > 2 else "1775030035856384"
END = sys.argv[4] if len(sys.argv) > 4 else time.strftime("%Y-%m-%d")
START = sys.argv[3] if len(sys.argv) > 3 else time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))

AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
SAVE_DIR = os.path.join(BASE, "output", "probe", "qc_api")
os.makedirs(SAVE_DIR, exist_ok=True)
SAVE = os.path.join(SAVE_DIR, f"headless_{ACCOUNT}_{START}_{END}.xlsx")

API = ("https://qianchuan.jinritemai.com/cg_trade/finance/backend/finance/transaction/download"
       f"?start_day={START}&end_day={END}&aadvid={AADVID}")
FINANCE_URL = f"https://qianchuan.jinritemai.com/finance?aavid={AADVID}"

FETCH_JS = """async (api) => {
    const resp = await fetch(api, {method: 'GET', credentials: 'include'});
    if (!resp.ok) {
        const txt = await resp.text().catch(() => '');
        return {ok: false, status: resp.status, body: txt.slice(0, 300)};
    }
    const buf = await resp.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = '';
    const CHUNK = 0x8000;
    for (let i = 0; i < bytes.length; i += CHUNK)
        bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
    return {ok: true, status: resp.status, ct: resp.headers.get('content-type') || '',
            len: bytes.length, b64: btoa(bin)};
}"""


def main():
    print(f"方案3验证（headless 独立）| 账号: {ACCOUNT} | aadvid: {AADVID} | {START} ~ {END}")
    print(f"登录态: {AUTH}（存在={os.path.exists(AUTH)}）")
    if not os.path.exists(AUTH):
        print("✗ 登录态不存在")
        return

    from playwright.sync_api import sync_playwright
    p = sync_playwright().start()
    browser = None
    try:
        browser = p.chromium.launch(headless=True, slow_mo=100)
        context = browser.new_context(
            storage_state=AUTH,
            viewport={"width": 1440, "height": 900},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
        )
        page = context.new_page()
        # 直接 goto 千川 finance 页（URL 驱动，免导航）
        page.goto(FINANCE_URL, wait_until="domcontentloaded", timeout=30000)
        time.sleep(6)

        # 登录态判断：URL 是否跳登录 / body 是否有账户信息
        url = page.url
        body = ""
        try:
            body = page.inner_text("body")[:1500]
        except Exception:
            pass
        if "login" in url or "passport" in url:
            print(f"✗ headless 打开千川跳登录页: {url[:80]}")
            print("  → auth 文件 cookie 在页面级也失效，独立方案暂不可行（需重新导出登录态）")
            browser.close()
            p.stop()
            return
        has_acct = "财务" in body or "账户" in body or "余额" in body or "数据中心" in body
        print(f"✓ headless 千川页可访问（未跳登录）: {url[:70]}")
        print(f"  页面含千川内容: {has_acct} | body 前80字: {body[:80]!r}")

        # 页面内 fetch 官方 API
        res = page.evaluate(FETCH_JS, API)
        if not res.get("ok"):
            print(f"✗ fetch HTTP {res.get('status')}: {res.get('body','')[:200]}")
            browser.close()
            p.stop()
            return
        print(f"✓ fetch 成功: HTTP {res['status']} | {res.get('ct','')} | {res['len']} 字节")
        if res["len"] < 500:
            print("✗ 内容过小（可能鉴权失败返回 JSON）")
            browser.close()
            p.stop()
            return

        raw = base64.b64decode(res["b64"])
        with open(SAVE, "wb") as f:
            f.write(raw)
        # 解析行数
        import io
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), data_only=True)
        ws = wb.active
        n = ws.max_row
        print(f"✓ 已保存: {SAVE}")
        print(f"✓ 官方文件行数: {n}（含表头/总计）| 列数: {ws.max_column}")
        print("✅ 方案3验证成功：headless + auth文件 可独立调用官方 API（零 9222 依赖）")
    except Exception as e:
        import traceback
        logger.error(f"验证异常: {e}")
        traceback.print_exc()
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        try:
            p.stop()
        except Exception:
            pass


if __name__ == "__main__":
    main()
