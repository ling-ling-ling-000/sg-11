# collectors/base.py
# 采集器公共基类：负责浏览器上下文创建、登录态加载、页面访问
# 供 fund_bill / tax_report / account_center / qianchuan_bill 复用
#
# ⚠️ 本模块已内置抖店/千川采集的实战经验防护（来源：doudian-scraper 8/5-8/7 实战总结）：
#   1. 拟人化随机间隔（防风控：真人不会 7 秒切一次店）
#   2. 被踢即停检测（账号被风控时立即停止，绝不重试）
#   3. 防御性编程（页面操作可能撞上导航，全部 try/except）

import os
import random
import time
import logging
from playwright.sync_api import sync_playwright

logger = logging.getLogger(__name__)

# ==================== 风控防护参数（来自实战经验） ====================
# 见《经验总结_账号风控问题.md》：风控 = f(登录频率, 设备积累, 时间间隔)
HUMAN_PAUSE_MIN = 5      # 操作间隔下限（秒）
HUMAN_PAUSE_MAX = 8     # 操作间隔上限（秒）——真人浏览节奏，非固定延迟（2026-08-15 用户要求 5-8s）
KICKED_MARKERS = [       # 被踢/被风控的页面特征（URL 或文本）
    "/login",
    "passport",
    "账号存在风险",
    "请进行安全验证",
    "手机登录",
    "扫码登录",
]

# ==================== 拟人化 ====================

def human_pause(min_s=HUMAN_PAUSE_MIN, max_s=HUMAN_PAUSE_MAX):
    """拟人化随机间隔：切换页面/操作之间调用，模拟真人浏览节奏"""
    delay = random.uniform(min_s, max_s)
    logger.info(f"⏳ 拟人化间隔 {delay:.1f}s（防风控）")
    time.sleep(delay)


# ==================== 被踢检测 ====================

def check_kicked(page):
    """
    检测当前页面是否处于被踢/风控状态。
    返回 True=被踢（应立即停止，不要重试）。

    特征（来自实战）：URL 跳登录页 / 出现登录表单 / 弹"账号风险"提示
    """
    try:
        url = page.url
        if any(m in url for m in KICKED_MARKERS[:2]):
            logger.error(f"🚨 检测到被踢（URL={url}），立即停止")
            return True
        # 页面文本特征（仅检查 body 前部，避免全页匹配性能问题）
        try:
            body_text = page.inner_text("body")[:2000]
            for m in KICKED_MARKERS[2:]:
                if m in body_text:
                    logger.error(f"🚨 检测到风控提示（{m}），立即停止")
                    return True
        except Exception:
            pass
    except Exception:
        pass
    return False


# ==================== 浏览器上下文 ====================

def create_browser_context(auth_file, headless=False, slow_mo=300, launch_args=None, accept_downloads=False,
                           attach_port=0):
    """
    创建带登录态的浏览器上下文

    Args:
        auth_file: 登录态文件路径（storage/auth_*.json）
        headless: 是否无头模式
        slow_mo: 操作间隔毫秒
        launch_args: 附加 Chromium 启动参数（list），如 ["--remote-debugging-port=9222"]
        accept_downloads: 是否接收下载（True 时下载事件可捕获保存，默认 False 丢弃）
        attach_port: 2026-08-11 复用模式——>0 时连接已有受控浏览器（如 9222），
                     复用其登录会话采集（零新会话）；返回的 browser 带 _attach_mode=True，
                     调用方 finally 不应关闭浏览器窗口（只断开连接）

    Returns:
        (playwright, browser, context, page) 或抛异常
    """
    # 2026-08-11 复用模式：连接已有浏览器（零新会话，风控最优）
    if attach_port > 0:
        p = sync_playwright().start()
        try:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{attach_port}")
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            # 复用已有抖店页面（若有），否则开新页
            page = None
            for c in browser.contexts:
                for pg in c.pages:
                    if "jinritemai" in pg.url:
                        page = pg
                        break
                if page:
                    break
            if page is None:
                page = ctx.new_page()
            browser._attach_mode = True  # 标记：调用方不得关闭浏览器窗口
            return p, browser, ctx, page
        except Exception:
            try:
                p.stop()
            except Exception:
                pass
            raise

    if not auth_file or not os.path.exists(auth_file):
        raise FileNotFoundError(f"登录态文件不存在: {auth_file}")

    p = sync_playwright().start()
    browser = None
    try:
        browser = p.chromium.launch(
            headless=headless,
            slow_mo=slow_mo,
            args=list(launch_args or []),
        )
        context = browser.new_context(
            storage_state=auth_file,
            accept_downloads=accept_downloads,
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )
        page = context.new_page()
        return p, browser, context, page
    except Exception:
        # 2026-08-11 修复：new_context/new_page 失败时清理已 launch 的浏览器进程
        #   （原逻��：launch 成功后 new_context 抛异常 → 浏览器进程残留 = 孤儿会话）
        try:
            if browser:
                browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass
        raise


def wait_and_click(page, selector, timeout=15000):
    """等待元素出现并点击（防御性：捕获导航中断异常）"""
    try:
        page.wait_for_selector(selector, timeout=timeout)
        page.click(selector)
    except Exception as e:
        # 导航中断/元素消失属正常时序，不抛错由调用方决定重试
        logger.debug(f"wait_and_click 异常（{type(e).__name__}）: {selector}")


def safe_text(page, selector, default=""):
    """安全提取元素文本，失败返回默认值"""
    try:
        el = page.wait_for_selector(selector, timeout=5000)
        return el.inner_text().strip() if el else default
    except Exception:
        return default
