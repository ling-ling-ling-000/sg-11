# browser_attach.py — 重连已存活的受控浏览器（CDP，命令文件驱动）
# ============================================================
# 用途：browser_control.py 启动的浏览器带 --remote-debugging-port=9222，
#       即使控制脚本退出，浏览器窗口仍存活；本脚本通过 CDP 重连，
#       恢复命令文件驱动控制（与 browser_control.py 同一命令协议）。
# 用法：python browser_attach.py
# ============================================================

import os
import sys
import time
import json

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

CTRL_DIR = os.path.join(BASE, "output", "probe", "control")
os.makedirs(CTRL_DIR, exist_ok=True)
# ★ 用独立命令文件（cmd2），避免与 browser_control 的 cmd.json 冲突（双端共存）
CMD_FILE = os.path.join(CTRL_DIR, "cmd2.json")
RESULT_FILE = os.path.join(CTRL_DIR, "result2.json")
DEBUG_PORT = 9222


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def write_result(data):
    try:
        with open(RESULT_FILE, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "data": data}, f, ensure_ascii=False)
    except Exception as e:
        log(f"写结果失败: {e}")


def get_page(browser):
    """取第一个可用 page；没有则新建"""
    try:
        for ctx in browser.contexts:
            for pg in ctx.pages:
                try:
                    pg.title()
                    return pg
                except Exception:
                    continue
    except Exception:
        pass
    try:
        ctx = browser.contexts[0]
        return ctx.new_page()
    except Exception:
        return None


def main():
    from playwright.sync_api import sync_playwright
    from browser_control import handle  # 复用同一命令协议

    log(f"尝试连接受控浏览器 http://127.0.0.1:{DEBUG_PORT} ...")
    p = sync_playwright().start()
    try:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{DEBUG_PORT}")
    except Exception as e:
        log(f"❌ 连接失败（浏览器未存活？）: {e}")
        p.stop()
        sys.exit(1)
    page = get_page(browser)
    if page is None:
        log("❌ 无可用页面")
        p.stop()
        sys.exit(1)
    log(f"✅ 已重连受控浏览器，当前页面: {page.url}")

    # 命令循环（与 browser_control 相同协议）
    while True:
        try:
            if not browser.is_connected():
                log("浏览器已关闭，脚本退出")
                break
            page.title()
        except Exception:
            log("页面已关闭，脚本退出")
            break
        if os.path.exists(CMD_FILE):
            try:
                with open(CMD_FILE, encoding="utf-8") as f:
                    cmd = json.load(f)
                log(f"执行命令: {cmd.get('action')} {cmd.get('args', {})}")
                # 页面切换类命令：主循环处理（需要更换活动 page）
                if cmd.get("action") == "list_pages":
                    pages_info = []
                    for pg in browser.contexts[0].pages:
                        try:
                            pages_info.append({"idx": len(pages_info), "url": pg.url})
                        except Exception:
                            pages_info.append({"idx": len(pages_info), "url": "(closed)"})
                    result = {"ok": True, "pages": pages_info}
                    write_result(result)
                elif cmd.get("action") == "switch_page":
                    idx = int(cmd.get("args", {}).get("index", -1))
                    alive = [pg for pg in browser.contexts[0].pages]
                    if 0 <= idx < len(alive):
                        try:
                            page = alive[idx]
                            result = {"ok": True, "url": page.url, "title": page.title()}
                            write_result(result)
                        except Exception as e:
                            result = {"ok": False, "error": str(e)}
                            write_result(result)
                    else:
                        result = {"ok": False, "error": f"index 越界: {idx}"}
                        write_result(result)
                elif cmd.get("action") == "frame_click":
                    # iframe 内 Playwright 真实点击（选择器匹配 iframe 内元素）
                    selector = cmd.get("args", {}).get("selector", "")
                    fnum = int(cmd.get("args", {}).get("frame", 0))
                    try:
                        frames = [f for f in page.frames if f != page.main_frame]
                        if not frames:
                            result = {"ok": False, "error": "无子框架"}
                        else:
                            fr = frames[fnum] if fnum < len(frames) else frames[0]
                            fr.locator(selector).first.click(timeout=8000)
                            result = {"ok": True, "frame_url": (fr.url or "")[:60]}
                    except Exception as e:
                        result = {"ok": False, "error": str(e)}
                    write_result(result)
                elif cmd.get("action") == "frame_eval":
                    # iframe 内 JS 执行（只读/操作 iframe 文档）
                    js = cmd.get("args", {}).get("js", "")
                    fnum = int(cmd.get("args", {}).get("frame", 0))
                    try:
                        frames = [f for f in page.frames if f != page.main_frame]
                        if not frames:
                            result = {"ok": False, "error": "无子框架"}
                        else:
                            fr = frames[fnum] if fnum < len(frames) else frames[0]
                            data = fr.evaluate(js)
                            result = {"ok": True, "result": data}
                    except Exception as e:
                        result = {"ok": False, "error": str(e)}
                    write_result(result)
                elif cmd.get("action") == "fill":
                    # 主页面 Playwright fill（React 受控组件需真实输入序列）
                    selector = cmd.get("args", {}).get("selector", "")
                    value = cmd.get("args", {}).get("value", "")
                    try:
                        page.locator(selector).first.fill(value, timeout=8000)
                        result = {"ok": True}
                    except Exception as e:
                        result = {"ok": False, "error": str(e)}
                    write_result(result)
                else:
                    result = handle(cmd, page, None)
                    write_result(result)
                log(f"命令结果: ok={result.get('ok')}"
                    + (f" url={result.get('url')}" if "url" in result else "")
                    + (f" count={result.get('count')}" if "count" in result else "")
                    + (f" error={result.get('error')}" if result.get("error") else ""))
                if cmd.get("action") == "done":
                    log("收到 done 命令，结束重连会话")
                    break
            except Exception as e:
                write_result({"ok": False, "error": f"命令处理异常: {e}"})
            finally:
                try:
                    os.remove(CMD_FILE)
                except Exception:
                    pass
        time.sleep(0.4)
    try:
        p.stop()
    except Exception:
        pass
    log("重连会话结束（浏览器窗口保持打开）")


if __name__ == "__main__":
    main()
