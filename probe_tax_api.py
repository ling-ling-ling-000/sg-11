# -*- coding: utf-8 -*-
"""
涉税接口探测 v3（2026-08-12）：CDP Network 全量捕获 + 响应体扫描

目的：确认涉税表格数据来源——是独立 XHR 接口，还是 SSR 嵌入 HTML。
方法：attach 9222 → CDP Network.enable → reload 涉税页 → 捕获全部网络响应
      → 扫描响应体包含「报送数据时间」/表格数据的请求。
"""
import sys
import os
import time
import json
import logging

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("probe_tax_api_v3")

URL = "https://fxg.jinritemai.com/ffa/fxg-bill/tax-bill?date_type=quarter&tax_time=2026Q2"
MARKERS = ["报送数据时间", "收入净额合计", "佣金/服务费"]


def main():
    print("涉税接口探测 v3（CDP 全量网络捕获）")
    from playwright.sync_api import sync_playwright
    p = sync_playwright().start()
    browser = None
    try:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        page = None
        for c in browser.contexts:
            for pg in c.pages:
                if "fxg-bill" in pg.url or ("fxg.jinritemai.com" in pg.url and "login" not in pg.url):
                    page = pg
                    break
            if page:
                break
        if page is None:
            print("✗ 无可用页面")
            return
        print(f"✓ 使用页面: {page.url[:90]}")

        # CDP Network 全量捕获
        session = page.context.new_cdp_session(page)
        all_reqs = {}

        def on_loading_finished(event):
            rid = event.get("requestId", "")
            try:
                resp = session.send("Network.getResponseBody", {"requestId": rid})
                body = resp.get("body", "")
                for mk in MARKERS:
                    if mk in body:
                        req = all_reqs.get(rid, {})
                        print(f"  ★ 响应含[{mk}]: {req.get('url','')[:110]} len={len(body)}")
                        with open(os.path.join(BASE, "output", "probe", "tax_api_hit.json"),
                                  "a", encoding="utf-8") as f:
                            f.write(json.dumps({"url": req.get("url", ""),
                                                "method": req.get("method", ""),
                                                "body_head": body[:2000]},
                                               ensure_ascii=False) + "\n")
                        break
            except Exception:
                pass

        def on_request_will_be_sent(event):
            req = event.get("request", {})
            rid = event.get("requestId", "")
            all_reqs[rid] = {"url": req.get("url", ""), "method": req.get("method", ""),
                             "post": (req.get("postData") or "")[:300]}

        session.on("Network.requestWillBeSent", on_request_will_be_sent)
        session.on("Network.loadingFinished", on_loading_finished)
        session.send("Network.enable")

        # reload 涉税页触发全量请求
        print(f"\n→ reload: {URL[:80]}")
        try:
            page.goto(URL, wait_until="load", timeout=45000)
        except Exception as e:
            print(f"  goto 异常: {type(e).__name__}（继续等请求）")
        time.sleep(12)

        # 输出所有捕获的 XHR/fetch/script 请求（去重）
        print(f"\n捕获请求总数: {len(all_reqs)}")
        api_reqs = [v for v in all_reqs.values()
                    if any(m in v["url"] for m in ("/b/", "/api/", "report", "tax", "quarter", "settle", "bill"))]
        print(f"候选 API 请求: {len(api_reqs)}")
        print("=" * 100)
        for v in api_reqs:
            print(f"  {v['method']} {v['url'][:100]}")
            if v["post"]:
                print(f"    body: {v['post'][:200]}")
    except Exception as e:
        import traceback
        logger.error(f"探测异常: {e}")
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
    print("\n探测结束")


if __name__ == "__main__":
    main()
