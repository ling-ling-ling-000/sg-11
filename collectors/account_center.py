# collectors/account_center.py
# 任务3：抖商账号中心页面截图数据采集
# 数据源：抖店后台 → 抖商账号中心
# 产出：
#   - shop_name  店铺名
#   - shop_id    店铺ID
#   - screenshot_path  账号中心页面完整截图
#   - image_description  图片信息列述（截图内全部核心信息的文字描述，
#     供导出表格第四列使用；该列字体将放大2倍突出显示）

import os
import time
import logging
from datetime import datetime
from .base import create_browser_context

logger = logging.getLogger(__name__)

# 抖商账号中心页面
# 2026-08-11 修复：正确的账号中心页面（货款账户/保证金/钱包等完整财务信息）
#   旧值 shop/account/center 是工作台导航页（无账号中心内容）——用户反馈截图错误
ACCOUNT_CENTER_URL = "https://fxg.jinritemai.com/ffa/fund-control/account-center"
# 账号中心内容区就绪标记（出现即说明内容加载完成，非导航页）
ACCOUNT_CENTER_READY_MARKS = ["货款账户", "账户余额", "可提现金额"]


def _extract_account_fields(page):
    """从账号中心页提取结构化金额字段（2026-08-13 盘点汇总表数据源）。
    返回 dict：{"账户余额": "13900.09", "待结算金额": "96766", "基础保证金": "5000", ...}
    纯数字（去 ¥/千分位），供盘点 26 列直接填充。"""
    import re
    key_items = [
        ("账户余额", ["账户余额"]),
        ("待结算金额", ["待结算金额"]),
        ("可提现金额", ["可提现金额"]),
        ("售后预留金额", ["售后预留金额"]),
        ("已冻结金额", ["已冻结金额"]),
        ("基础保证金", ["基础保证金"]),
        ("体验保证金", ["体验保证金"]),
        ("已结算金额", ["聚合账户已结算", "已结算"]),
        ("抖店钱包", ["抖店钱包", "可投金额"]),
    ]
    fields = {}
    try:
        page_text = page.inner_text("body") if page.query_selector("body") else ""
    except Exception:
        page_text = ""
    _money_re = r"(?:[¥￥]\s*\d[\d,，]*(?:\.\d{1,2})?|\d[\d,，]*\.\d{2}|\d[\d,，]*)"
    for label, kws in key_items:
        for kw in kws:
            for m in re.finditer(re.escape(kw), page_text):
                after = page_text[m.end():m.end() + 25]
                m2 = re.match(r"[^\d¥￥]{0,8}" + _money_re, after)
                if m2:
                    raw = (m2.group(1) if m2.groups() else m2.group(0)).strip()
                    if re.match(r"^[¥￥\d]", raw):
                        # 去 ¥、千分位、逗号，保留纯数字
                        clean = re.sub(r"[¥￥,，\s]", "", raw)
                        fields[label] = clean
                        break
            if label in fields:
                break
    return fields


def _describe_screenshot(page):
    """
    从账号中心页面提取核心信息，生成「图片信息列述」文字描述（2026-08-11 重构：
    Python 侧正则提取，绕开 JS DOM 提取的稳定性问题）。
    覆盖：账户余额、待结算金额、可提现金额、售后预留金额、已冻结金额、
         保证金账户、抖店钱包等
    """
    fields = _extract_account_fields(page)
    desc_parts = []
    for label in ["账户余额", "待结算金额", "可提现金额", "售后预留金额", "已冻结金额",
                  "基础保证金", "体验保证金", "抖店钱包"]:
        v = fields.get(label, "")
        desc_parts.append(f"{label}：{v}" if v else label)
    if not desc_parts:
        desc_parts.append("账号中心页面（货款账户）核心信息")
    return "；".join(desc_parts)


def _wait_account_center_ready(page, timeout=20):
    """等待账号中心内容区就绪（轮询「货款账户/账户余额」等标记，最多 timeout 秒）。
    2026-08-11 修复：fund-control/account-center 页面左侧有导航文本，
    URL 就绪 ≠ 内容就绪（SPA 渲染 8s+），必须等核心标记出现才能截图。"""
    import time as _t
    deadline = _t.time() + timeout
    while _t.time() < deadline:
        try:
            body_txt = page.inner_text("body")
            for mark in ACCOUNT_CENTER_READY_MARKS:
                if mark in body_txt:
                    return True
        except Exception:
            pass
        _t.sleep(2)
    logger.warning("[账号中心] 等待内容区就绪超时（可能页面未加载或结构变化）")
    return False


def _close_modals(page):
    """截图���关闭页面弹窗（2026-08-11 用户反馈：截图带弹窗 → 图片非所需样式）。
    依次尝试：①ESC 键 ②常见关闭按钮（.close/.ant-modal-close/.el-dialog__close 等）
    ③点击遮罩层空白处。返回是否清理过。"""
    cleared = False
    try:
        # ① 按 ESC 关闭弹窗
        page.keyboard.press("Escape")
        time.sleep(0.4)
        # ② 查找并点击常见关闭按钮
        close_selectors = [
            '[class*="modal-close"]', '[class*="dialog-close"]',
            '[class*="popup-close"]', '[class*="close-icon"]',
            '[class*="CloseButton"]', '.ant-modal-close', '.el-dialog__close',
            'button[class*="close"]',
        ]
        for sel in close_selectors:
            try:
                cnt = page.locator(sel).count()
                if cnt > 0:
                    page.locator(sel).first.click(timeout=2000)
                    cleared = True
                    logger.info(f"[账号中心] 已关闭弹窗（{sel}）")
                    time.sleep(0.4)
            except Exception:
                continue
        # ③ 点击遮罩层空白处（二次清理）
        try:
            page.mouse.click(10, 10)  # 页面左上角空白
            time.sleep(0.3)
        except Exception:
            pass
    except Exception:
        pass
    return cleared


def collect_account_center(auth_file, shop, screenshot_dir="output/screenshots", headless=False, attach_port=0):
    """
    采集账号中心页面数据（含截图）

    Args:
        auth_file: 登录态文件路径
        shop: 店铺配置 dict
        screenshot_dir: 截图保存目录
        headless: 是否无头

    Returns:
        dict: {"shop_name":..., "shop_id":..., "screenshot_path":..., "image_description":...}
    """
    shop_name = shop.get("name", "未知店铺")
    shop_id = str(shop.get("shop_id", ""))
    logger.info(f"[{shop_name}] 开始采集账号中心页面数据")

    os.makedirs(screenshot_dir, exist_ok=True)

    p, browser, context, page = create_browser_context(auth_file, headless=headless, attach_port=attach_port)

    result = {
        "shop_name": shop_name,
        "shop_id": shop_id,
        "qc_account_id": str(shop.get("qc_account_id", "")),
        "screenshot_path": "",
        "image_description": "",
    }
    try:
        target_url = shop.get("account_center_url") or ACCOUNT_CENTER_URL
        # 2026-08-16 提速优化（保守方案A）：首次导航改为【条件执行】——
        #   仅当页面不在抖店域时才导航（headless 新页 / attach 复用非抖店页）。
        #   attach 复用抖店页面时直接进入切店环节，省一次完整导航+等待（每店 5-8s）；
        #   截图前仍会再导航一次账号中心（切店后回工作台，必须），保证截图正确性不变。
        cur = (page.url or "").split("?")[0]
        if "jinritemai" not in cur:
            try:
                page.goto(target_url, wait_until="domcontentloaded",
                          timeout=45000 if attach_port <= 0 else 20000)
            except Exception as e:
                logger.warning(f"[{shop_name}] 首次导航失败（{type(e).__name__}），重试")
                try:
                    page.goto(target_url, wait_until="domcontentloaded",
                              timeout=45000 if attach_port <= 0 else 20000)
                except Exception as e2:
                    logger.warning(f"[{shop_name}] 二次导航失败（继续尝试，当前页 {page.url[:50]}）")
            # 2026-08-16 压缩：原固定 3s → 1.5s（内容就绪靠轮询保证）
            page.wait_for_timeout(1500)
            _wait_account_center_ready(page, timeout=20)
        else:
            # 已在抖店域（attach 复用/上一店遗留）：轻等页面稳定即可
            page.wait_for_timeout(1000)

        # 切换到【目标】店铺（多店铺账号），切店后自动读取本店ID
        # 截图前必须确认在正确店铺，否则截到的/读取的ID可能是别的店
        # （2026-08-16 优化B：switch_shop 内部已支持「当前已是目标店则跳过」，首店零切换）
        from .shop_manager import switch_shop
        try:
            switch_shop(page, shop)
        except Exception as e:
            logger.warning(f"[{shop_name}] 切换目标店铺失败: {e}")
        # 切店后 shop["shop_id"] 可能已被填充，重新读取
        shop_id = str(shop.get("shop_id", ""))
        # 2026-08-11 修复：切店后 ID 仍空时，从页面 hover 头像弹窗直接读取本店ID
        #  （attach 模式店铺 dict 的 shop_id 常为空 → 此前 ID 列空白）
        if not shop_id:
            try:
                from .shop_manager import read_current_shop_id
                sid = read_current_shop_id(page, shop_name)
                if sid:
                    shop_id = sid
                    shop["shop_id"] = sid
                    logger.info(f"[{shop_name}] 账号中心补读本店ID: {sid}")
            except Exception as e:
                logger.warning(f"[{shop_name}] 补读本店ID失败: {e}")
        result["shop_id"] = shop_id

        # 显式等待关键元素（账户余额区域）出现，避免白屏截图
        try:
            page.wait_for_selector("text=账户余额", timeout=15000)
        except Exception:
            logger.warning(f"[{shop_name}] 未检测到「账户余额」元素，可能页面结构变化")

        # 2026-08-11 修复（严重问题）：switch_shop 切店后页面会回到工作台(homepage)，
        #   截图前必须【再次导航】到账号中心页，否则截图是工作台而非账号中心。
        #   强制导航 + 等账号中心内容区出现（货款账户/账户余额标记）再截图。
        try:
            logger.info(f"[{shop_name}] 截图前导航至账号中心（当前 {page.url[:50]}）")
            page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
            _wait_account_center_ready(page, timeout=18)
        except Exception as e:
            logger.warning(f"[{shop_name}] 截图前导航失败（{type(e).__name__}），使用当前页")
        # 2026-08-11 修复：截图前清理弹窗（用户反馈：弹窗未清除导致截图非所需样式）
        _close_modals(page)
        time.sleep(0.5)  # 2026-08-16 压缩：原 1s

        # 生成截图
        today = datetime.now().strftime("%Y%m%d")
        screenshot_path = os.path.abspath(os.path.join(screenshot_dir, f"{shop_name}_{today}.png"))
        page.screenshot(path=screenshot_path, full_page=False)
        logger.info(f"[{shop_name}] 截图已保存: {screenshot_path}")

        # 生成图片���息列述（第四列内容）
        image_description = _describe_screenshot(page)
        logger.info(f"[{shop_name}] 图片信息列述: {image_description}")
        # 2026-08-13 盘点汇总表字段：结构化金额（去¥/千分位）
        fields = _extract_account_fields(page)
        result["保证金"] = fields.get("基础保证金", "")
        result["账户余额"] = fields.get("账户余额", "")
        result["待结算金额"] = fields.get("待结算金额", "")
        result["已结算金额"] = fields.get("已结算金额", "")
        result["可提现金额"] = fields.get("可提现金额", "")
        result["店铺状态"] = "启用"  # 账号中心页为可用店铺；状态细分需店铺设置页（暂默认）
        logger.info(f"[{shop_name}] 盘点字段: 保证金={result['保证金']} 账户余额={result['账户余额']} 待结算={result['待结算金额']}")

        # 尝试提取店铺ID（页面结构确认后启用精确选择器）
        # if not shop_id:
        #     shop_id = safe_text(page, "selector_for_shop_id", "")
        result["screenshot_path"] = screenshot_path
        result["image_description"] = image_description

    except Exception as e:
        logger.error(f"[{shop_name}] 账号中心采集失败: {e}")
        raise
    finally:
        # 2026-08-11 修复：close/stop 分开保护 + attach 模式不关窗口
        if getattr(browser, "_attach_mode", False):
            try:
                p.stop()
            except Exception:
                pass
        else:
            try:
                browser.close()
            except Exception:
                pass
            try:
                p.stop()
            except Exception:
                pass

    logger.info(f"[{shop_name}] 账号中心采集完成")
    return result
