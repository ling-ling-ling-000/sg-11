# browser_control.py — 受控浏览器（扫码登录 + 命令文件驱动，不脱离控制）
# ============================================================
# 用途：打开带登录态的浏览器供扫码登录；登录后保持【在 AI 控制下】，
#       通过命令文件驱动操作（goto/click/dump/shot/eval/status/done），
#       结果写入结果文件。浏览器窗口由用户手动关闭时脚本退出。
# 用法：python browser_control.py 账号名
# ============================================================

import os
import sys
import time
import json

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
CTRL_DIR = os.path.join(BASE, "output", "probe", "control")
os.makedirs(CTRL_DIR, exist_ok=True)
CMD_FILE = os.path.join(CTRL_DIR, "cmd.json")
RESULT_FILE = os.path.join(CTRL_DIR, "result.json")

# ★ 升级（2026-08-08 用户确认）：带远程调试端口启动，浏览器独立于脚本存活。
#   即使本脚本退出，浏览器窗口仍保持，可用 browser_attach.py 随时重连控制。
DEBUG_PORT = 9222

# 清理旧的命令/结果
for f in (CMD_FILE, RESULT_FILE):
    try:
        if os.path.exists(f):
            os.remove(f)
    except Exception:
        pass


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def write_result(data):
    try:
        with open(RESULT_FILE, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "data": data}, f, ensure_ascii=False)
    except Exception as e:
        log(f"写结果失败: {e}")


from collectors.base import create_browser_context

# 2026-08-18 账号标签隔离：启动挂牌/退出摘牌（标签=浏览器当前账号的确定性登记）。
#   任何复用 9222 前先对牌子（service._verify_browser_tag）——牌上是谁只放行谁。
from service import _write_browser_tag, _clear_browser_tag


def _browser_pid(browser):
    """取浏览器进程 PID（launch 模式有 process；异常返回 0 不影响挂牌）"""
    try:
        p = browser.process
        return p.pid if p else 0
    except Exception:
        return 0


def handle(cmd, page, context):
    """执行一条命令，返回结果 dict"""
    action = cmd.get("action", "")
    args = cmd.get("args", {})
    try:
        if action == "status":
            url = page.url
            return {"ok": True, "url": url,
                    "login": ("login" in url or "passport" in url),
                    "title": page.title() if page.title() else ""}
        if action == "goto":
            page.goto(args.get("url", ""), wait_until="domcontentloaded", timeout=45000)
            time.sleep(3)
            return {"ok": True, "url": page.url}
        if action == "click_text":
            t = args.get("text", "")
            page.locator(f"text={t}").first.click(timeout=8000)
            time.sleep(2)
            return {"ok": True, "url": page.url}
        if action == "click_sel":
            sel = args.get("selector", "")
            page.locator(sel).first.click(timeout=8000)
            time.sleep(2)
            return {"ok": True, "url": page.url}
        if action == "hover":
            sel = args.get("selector", "")
            page.locator(sel).first.hover(timeout=8000)
            time.sleep(2)
            return {"ok": True}
        if action == "eval":
            js = args.get("js", "")
            return {"ok": True, "result": page.evaluate(js)}
        if action == "shot":
            name = args.get("name", "shot.png")
            path = os.path.join(CTRL_DIR, name)
            page.screenshot(path=path)
            return {"ok": True, "path": path}
        if action == "dump":
            # 输出页面含关键词的元素（只读）
            kws = [k.lower() for k in args.get("keywords", [])]
            data = page.evaluate("""() => {
                const out = [];
                for (const el of document.querySelectorAll('input,button,div,span,a,li,th,td,table,[data-e2e],[class*="nav"],[class*="menu"],[class*="modal"]')) {
                    if (out.length >= 150) break;
                    const cls = (typeof el.className === 'string') ? el.className.slice(0, 70) : '';
                    const t = (el.innerText || '').trim().replace(/\\n+/g, ' ').slice(0, 40);
                    if (cls || t) out.push({tag: el.tagName, cls: cls, text: t});
                }
                return out;
            }""")
            matched = []
            for d in data:
                hay = (d["cls"] + " " + d["text"]).lower()
                if not kws or any(k in hay for k in kws):
                    matched.append(d)
            return {"ok": True, "count": len(matched), "items": matched[:60], "url": page.url}
        if action == "done":
            return {"ok": True, "msg": "done"}
        return {"ok": False, "error": f"未知命令: {action}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def main():
    log(f"账号: {ACCOUNT} | 受控浏览器启动（扫码后保持 AI 可控）")
    if not os.path.exists(AUTH):
        log(f"⚠️ 登录态不存在: {AUTH}（将打开无登录态浏览器，需扫码）")

    p = browser = None
    try:
        if os.path.exists(AUTH):
            p, browser, context, page = create_browser_context(
                AUTH, headless=False, slow_mo=250,
                launch_args=[f"--remote-debugging-port={DEBUG_PORT}"],
            )
        else:
            # 2026-08-10 修复：无登录态时直接 launch（create_browser_context 要求登录态存在）
            from playwright.sync_api import sync_playwright
            p = sync_playwright().start()
            browser = p.chromium.launch(
                headless=False, slow_mo=250,
                args=[f"--remote-debugging-port={DEBUG_PORT}"],
            )
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            )
            page = context.new_page()
        log(f"★ 调试端口已开启: http://127.0.0.1:{DEBUG_PORT}（脚本退出后可用 browser_attach.py 重连控制）")
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=45000)
        time.sleep(4)
        log(f"初始 URL: {page.url}")

        # 等待登录（若跳登录页）：最多 10 分钟，供扫码
        login_wait = 0
        while ("login" in page.url or "passport" in page.url) and login_wait < 600:
            if login_wait == 0:
                log("⚠️ 检测到登录页：请在弹出的浏览器窗口中【扫码登录】...")
            time.sleep(2)
            login_wait += 2
        if "login" in page.url or "passport" in page.url:
            log("❌ 等待登录超时（10分钟），退出")
            return
        if login_wait > 0:
            log("✅ 检测到登录成功，会话已在浏览器中（未写入 auth 文件，如需保存可告知）")
        # 2026-08-18 账号标签隔离：启动即挂牌（后续复用 9222 以此为准）
        _write_browser_tag(ACCOUNT, DEBUG_PORT, _browser_pid(browser))
        log(f"✅ 受控浏览器就绪（已挂牌：{ACCOUNT}）：等待命令文件驱动（AI 控制中，窗口请勿关闭）")

        # ============ 命令循环（不脱离控制；升级：浏览器级检测+页面自动重建） ============
        while True:
            # 浏览器进程退出（用户关窗口/异常）→ 才结束；页面关闭不再误退
            try:
                if not browser.is_connected():
                    # 2026-08-18 账号标签隔离：浏览器退出 → 自动摘牌
                    _clear_browser_tag(DEBUG_PORT)
                    log("浏览器进程已退出，脚本结束（已摘牌）")
                    break
            except Exception:
                log("浏览器连接异常，脚本结束")
                _clear_browser_tag(DEBUG_PORT)
                break
            # 页面可能被关闭 → 自动重建继续控制（2026-08-08 升级）
            try:
                page.title()
            except Exception:
                log("⚠️ 当前页面已关闭，自动重建页面...")
                try:
                    page = context.new_page()
                    page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                              wait_until="domcontentloaded", timeout=45000)
                    log(f"✅ 页面已重建: {page.url}")
                except Exception as e:
                    log(f"页面重建失败（浏览器可能异常）: {e}")
                    time.sleep(2)
                    continue
            # 读取命令
            if os.path.exists(CMD_FILE):
                try:
                    with open(CMD_FILE, encoding="utf-8") as f:
                        cmd = json.load(f)
                    log(f"执行命令: {cmd.get('action')} {cmd.get('args', {})}")
                    result = handle(cmd, page, context)
                    write_result(result)
                    log(f"命令结果: ok={result.get('ok')} "
                        + (f"url={result.get('url')}" if "url" in result else "")
                        + (f" count={result.get('count')}" if "count" in result else "")
                        + (f" error={result.get('error')}" if result.get("error") else ""))
                    if cmd.get("action") == "done":
                        log("收到 done 命令，结束受控会话")
                        break
                except Exception as e:
                    write_result({"ok": False, "error": f"命令处理异常: {e}"})
                finally:
                    try:
                        os.remove(CMD_FILE)
                    except Exception:
                        pass
            time.sleep(0.4)
    finally:
        # 结束时不主动关闭浏览器（窗口由用户管理）；仅清理 playwright 通道（浏览器窗口仍存活）
        try:
            if browser:
                log("受控会话结束（浏览器窗口保持打开，由用户关闭）")
        except Exception:
            pass


if __name__ == "__main__":
    main()
