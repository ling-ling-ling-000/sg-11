# check_qc_button.py — 只读检查千川「流水对账」按钮（不点击、不操作）
# ============================================================
# 目的：复用登录态打开千川财务页，仅【读取 DOM】确认「流水对账」按钮
#      的位置/元素信息（用于核对定位选择器）。全程不点击任何元素、
#      不导出、不做任何操作。检查完浏览器保持打开（用户偏好）。
# 用法：python check_qc_button.py 账号名
# ============================================================

import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "上官"
AUTH = os.path.join(BASE, "storage", f"auth_{ACCOUNT}.json")
OUT = os.path.join(BASE, "output", "probe", "real")
os.makedirs(OUT, exist_ok=True)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


from collectors.base import create_browser_context


def find_liushui_elements(page):
    """只读：找出所有含「流水对账」文本的元素（tag/class/data-e2e/位置）"""
    try:
        data = page.evaluate("""() => {
            const out = [];
            for (const el of document.querySelectorAll('*')) {
                // 取叶子元素文本；innerText 可能为 undefined（SVG 等）→ 安全兜底
                const raw = el.childElementCount === 0 ? (el.innerText || '') : '';
                const t = raw.trim();
                if (t === '流水对账' || t === '流水对账 ') {
                    const r = el.getBoundingClientRect();
                    out.push({
                        tag: el.tagName,
                        cls: (typeof el.className === 'string') ? el.className.slice(0, 80) : '',
                        e2e: el.getAttribute('data-e2e') || '',
                        text: t,
                        x: Math.round(r.x), y: Math.round(r.y),
                        w: Math.round(r.width), h: Math.round(r.height)
                    });
                }
            }
            return out;
        }""")
        return data
    except Exception as e:
        log(f"  读取失败: {e}")
        return []


def find_panels(page):
    """只读：找出页面上的面板/弹窗（选择账户、发布弹窗等）的标题与文本"""
    try:
        data = page.evaluate("""() => {
            const out = [];
            const sels = ['[class*="modal"]', '[class*="Modal"]', '[class*="panel"]', '[class*="Panel"]',
                          '[class*="popup"]', '[class*="Popup"]', '[class*="dialog"]', '[class*="select-account"]'];
            const seen = new Set();
            for (const sel of sels) {
                for (const el of document.querySelectorAll(sel)) {
                    const r = el.getBoundingClientRect();
                    if (r.width < 50 || r.height < 50) continue;   // 忽略不可见小元素
                    const cls = (typeof el.className === 'string') ? el.className.slice(0, 90) : '';
                    if (seen.has(cls)) continue;
                    seen.add(cls);
                    const t = (el.innerText || '').trim().replace(/\\n+/g, ' ').slice(0, 120);
                    if (t) out.push({cls: cls, text: t, x: Math.round(r.x), y: Math.round(r.y)});
                }
            }
            return out;
        }""")
        return data
    except Exception as e:
        log(f"  面板读取失败: {e}")
        return []


def main():
    log(f"账号: {ACCOUNT} | 只读检查千川「流水对账」按钮（不点击、不操作）")
    if not os.path.exists(AUTH):
        log(f"❌ 登录态不存在: {AUTH}")
        return

    p = browser = None
    try:
        p, browser, context, page = create_browser_context(AUTH, headless=False, slow_mo=300)
        # 只读导航：直接到千川财务页（不点击顶部导航）
        page.goto("https://qianchuan.jinritemai.com/finance",
                  wait_until="domcontentloaded", timeout=45000)
        time.sleep(6)
        log(f"页面 URL: {page.url}")
        log(f"登录状态: {'需登录' if 'login' in page.url or 'passport' in page.url else '已登录'}")

        # 只读：找「流水对账」元素
        els = find_liushui_elements(page)
        log(f"「流水对账」文本元素: {len(els)} 个")
        for el in els:
            log(f"  <{el['tag']}> text={el['text']!r} cls={el['cls']!r} e2e={el['e2e']!r} "
                f"位置=({el['x']},{el['y']}) 尺寸={el['w']}x{el['h']}")
        if not els:
            # 只读：检查页面上的面板/弹窗（选择账户/发布弹窗等）
            panels = find_panels(page)
            log(f"页面面板/弹窗: {len(panels)} 个")
            for p in panels:
                log(f"  cls={p['cls']!r} 位置=({p['x']},{p['y']}) 文本={p['text']!r}")
            if any("选择账户" in p["text"] for p in panels):
                log("→ 页面处于「选择账户」面板：需先选择账户（或 URL 带 aavid）才能进入财务页看到左侧导航/流水对账")
            elif any("流水对账" not in p["text"] and p["y"] < 300 for p in panels):
                log("→ 检测到顶部弹窗（可能是发布/公告弹窗，class 含 modal）：可能遮挡下方导航点击")
            # 兜底：列出左侧导航可见菜单文本（仅读取）
            try:
                menus = page.evaluate("""() => {
                    const out = [];
                    for (const el of document.querySelectorAll('[class*="navigator"], [class*="menu"], [class*="sider"], [class*="nav"]')) {
                        const t = (el.innerText || '').trim().slice(0, 60);
                        if (t) out.push({cls: (typeof el.className === 'string') ? el.className.slice(0,60) : '', text: t});
                    }
                    return out;
                }""")
                if menus:
                    log("  左侧导航/菜单文本（前10）：")
                    for m in menus[:10]:
                        log(f"    {m['text']!r}  ({m['cls']!r})")
            except Exception as e:
                log(f"  菜单读取失败: {e}")
        try:
            page.screenshot(path=os.path.join(OUT, "qc_finance_check.png"))
            log("截图: qc_finance_check.png")
        except Exception as e:
            log(f"截图失败: {e}")

        # 保持浏览器打开（用户偏好），等待用户关闭
        log("=" * 60)
        log("检查完成（未做任何点击/操作）。浏览器保持打开，等待你关闭窗口。")
        log("=" * 60)
        try:
            page.wait_for_event("close", timeout=None)
        except Exception:
            pass
    finally:
        pass  # 不关闭浏览器


if __name__ == "__main__":
    main()
