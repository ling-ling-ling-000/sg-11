# collectors/bill_nav.py
# 抖商「账单管理」导航模块（资金账单 / 涉税信息报送 共用）
#
# 用户提供的真实路径（2026-08-07 确认）：
#   抖商 → 左侧导航栏最下面【账单管理】按钮
#       → 弹出新界面
#       → 新界面顶部导航栏：含【资金账单】【涉税信息报送数据】两个按钮
#
# 设计说明：
#   - 实测直接 goto 业务页 URL 内容不渲染（SPA），必须从菜单点击进入
#   - 本模块封装「从左侧导航进入账单管理」的完整路径

import logging
import time

logger = logging.getLogger(__name__)

# 左侧导航「账单管理」按钮（在导航最下面）
BILL_MANAGE_NAV_TXT = "账单管理"
# 新界面顶部导航按钮
FUND_BILL_TAB_TXT = "资金账单"
TAX_REPORT_TAB_TXT = "涉税信息报送数据"


def remove_page_modal(page):
    """
    移除账单管理界面的平台弹窗（auxo-modal / index-module_mask 等），防止拦截「账单管理」/顶部导航点击。
    2026-08-12 实测：进入账单管理界面会弹引导弹窗拦截点击（attach 连续操作时易触发），
    2026-08-13 修复：拦截遮罩类名为 index-module_mask__VokyY（含 "mask"），选择器补 [class*=mask]
    """
    try:
        n = page.evaluate("""() => {
            let cnt = 0;
            for (const sel of ['.auxo-modal-wrap', '[class*=modal-wrap]', '[class*=modal]',
                               '[class*=dialog]', '[class*=popup]', '[class*=mask]']) {
                for (const el of document.querySelectorAll(sel)) {
                    const r = el.getBoundingClientRect();
                    if (r.width > 100 && r.height > 60 && getComputedStyle(el).display !== 'none') {
                        el.remove(); cnt++;
                    }
                }
            }
            return cnt;
        }""")
        if n:
            logger.info(f"[账单管理] 已移除 {n} 个弹窗")
            time.sleep(0.5)
    except Exception:
        pass


def open_bill_manage(page):
    """
    从抖店工作台左侧导航进入「账单管理」新界面

    ⚠️ 重要：本功能是【抖商】功能，必须在抖商界面(fxg.jinritemai.com)操作！
       若传入的 page 不在抖商域名，直接抛错，避免误在千川界面操作。

    Returns:
        账单管理新界面的 page 对象（若新开标签页则返回新页）
    """
    # 0️⃣ 域名校验：必须抖商域名
    if "fxg.jinritemai" not in page.url:
        raise RuntimeError(f"「账单管理」是抖商功能，但当前页面不是抖商域名: {page.url}")

    # 0.5️⃣ 清理弹窗（2026-08-12：引导弹窗拦截「账单管理」点击）
    remove_page_modal(page)

    # ① 点击左侧导航「账单管理」（在导航最下面，先滚动到底部确保可见）
    try:
        # 左侧导航栏滚到底部
        page.evaluate("""() => {
            const els = document.querySelectorAll('[class*="left-side-bar"], [class*="sidebar"], [class*="menu"], [class*="nav"]');
            for (const el of els) { if (el.scrollHeight > el.clientHeight) el.scrollTop = el.scrollHeight; }
        }""")
        time.sleep(1)
    except Exception:
        pass

    # ② 点击「账单管理」（先等待元素出现——切店/SPA 重新渲染后导航未就绪就点击会超时，
    #    2026-08-09 headless 端到端测试暴露：URL 就绪 ≠ 数据就绪）
    # 2026-08-11 优化：若已有账单管理页（fxg-bill）则复用，避免标签页累积
    for _pg in page.context.pages:
        if "fxg-bill" in _pg.url and _pg is not page:
            logger.info("[账单管理] 复用已有账单页，不重复开标签")
            return _pg
    try:
        nav = page.locator(f"text={BILL_MANAGE_NAV_TXT}").first
        # 2026-08-15 提速（用户要求）：「账单管理」按钮等待 15s → 7s
        nav.wait_for(state="visible", timeout=7000)
        try:
            nav.click(timeout=10000)
        except Exception:
            # 2026-08-13 修复：点击被遮罩(mask)拦截 → 清理后重试 → JS 直接点击兜底
            logger.warning("[账单管理] 首次点击被拦截（可能遮罩），清理弹窗后重试")
            remove_page_modal(page)
            time.sleep(1)
            try:
                nav.click(timeout=10000)
            except Exception:
                logger.warning("[账单管理] 常规点击仍失败，改用 JS 直接点击")
                page.evaluate(f"() => {{ const el = [...document.querySelectorAll('*')].find(e => e.innerText && e.innerText.trim() === '{BILL_MANAGE_NAV_TXT}' && e.children.length === 0); if (el) el.click(); }}")
                time.sleep(1)
        logger.info("[账单管理] 已点击「账单管理」")
    except Exception as e:
        logger.error(f"[账单管理] 未找到「账单管理」按钮: {e}")
        raise

    # ③ 等待新界面出现（可能新标签页）
    # 2026-08-15 提速：5s → 3s（用户要求简化导航）
    time.sleep(3)
    try:
        if len(page.context.pages) > 1:
            # 2026-08-11 修复：不盲选 pages[-1]（工作台首页可能是最后一个标签页）。
            #   账单管理新界面的 URL 含 fxg-bill，优先选它；否则选最新打开的页。
            _bill_page = None
            for _pg in page.context.pages:
                if "fxg-bill" in _pg.url:
                    _bill_page = _pg
                    break
            if _bill_page is None:
                _bill_page = page.context.pages[-1]
            page = _bill_page
            logger.info("[账单管理] 检测到新标签页，已切换")
    except Exception:
        pass
    return page


def click_bill_tab(page, tab_text):
    """
    在账单管理新界面的顶部导航栏点击功能按钮

    Args:
        page: 账单管理界面 page
        tab_text: 按钮文字（资金账单 / 涉税信息报送数据）
    """
    # 2026-08-12：新界面可能弹引导弹窗拦截顶部导航点击
    # 2026-08-13 加固：点击失败 → 清理遮罩重试 → JS 直接点击兜底
    remove_page_modal(page)
    try:
        tab = page.locator(f"text={tab_text}").first
        try:
            tab.click(timeout=10000)
        except Exception:
            logger.warning(f"[账单管理] 顶部导航「{tab_text}」首次点击被拦截，清理后重试")
            remove_page_modal(page)
            time.sleep(1)
            try:
                tab.click(timeout=10000)
            except Exception:
                logger.warning(f"[账单管理] 顶部导航「{tab_text}」常规点击失败，改用 JS 直接点击")
                page.evaluate(f"() => {{ const el = [...document.querySelectorAll('*')].find(e => e.innerText && e.innerText.trim() === '{tab_text}' && e.children.length === 0); if (el) el.click(); }}")
                time.sleep(1)
        logger.info(f"[账单管理] 已点击顶部导航「{tab_text}」")
        # 2026-08-15 提速：固定等待 4s → 2s（用户要求简化导航）
        time.sleep(2)
    except Exception as e:
        logger.error(f"[账单管理] 未找到顶部导航「{tab_text}」: {e}")
        raise


def navigate_to_bill_page(page, tab_text):
    """
    完整导航：进入账单管理界面并点击指定功能按钮

    Args:
        page: 抖店工作台 page
        tab_text: 目标按钮（资金账单 / 涉税信息报送数据）

    Returns:
        目标页面的 page 对象
    """
    bill_page = open_bill_manage(page)
    click_bill_tab(bill_page, tab_text)
    return bill_page
