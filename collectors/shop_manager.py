# collectors/shop_manager.py
# 下载导出账单软件 - 店铺管理模块（单账号 → 全部店铺）
#
# 需求背景（用户确认）：
#   1. 抖商账号绑定手机/邮箱，多店铺在同一手机/邮箱下；
#      千川同理，但千川中并非所有账号都有绑定店铺（同邮箱可见≠有店）
#   2. 抖店与千川账号互通：点抖店顶部导航「巨量千川」→ SSO 自动登录（无需再扫码）
#   3. 店铺ID获取：
#      - 抖店：hover 右上角头像 → 弹出弹窗（含店铺名 + 店铺ID）
#      - 千川：点击右上角头像 → 账户信息页 → 绑定店铺行（店铺名+店铺ID）；
#              千川账号ID 在头像下方
#   4. 千川账号分类：
#      - 有绑定店铺 → 提取店铺名+店铺ID（参与流水导出）
#      - 无绑定店铺 → 只提取千川账号ID（记录存在，不导出）
#   5. ID 显示规范（仅表格内容）：有店铺「店铺：xxx 千川：xxx」；
#      无店铺「千川：xxx」；文件名保持原规则不变

import logging
import time

from .base import create_browser_context, human_pause, check_kicked, safe_text

logger = logging.getLogger(__name__)

# ==================== 选择器配置（多轮真实探测校准 2026-08-07） ====================
# 抖店：店铺选择页（登录后弹出，最可靠的店铺发现来源）
DD_SHOP_SELECT_PAGE = "text=请选择店铺"
DD_ROLE_ITEM_SEL = '[class*="roleItem"]'          # 店铺项（小雨实测: index_roleItem__vKGup）
DD_ROLE_NAME_SEL = '[class*="introName"]'          # 店铺名（实测: index_introName__3LLip）
DD_ROLE_DESC_SEL = '[class*="introDescItem"]'      # 角色/类型/状态（实测）

# 抖店：右上角店铺名/头像（进入工作台后）
DD_SHOP_NAME_SEL = '.headerShopName'                    # 实测: <div class='headerShopName index_headerShopName__2wP1V'>
DD_AVATAR_SEL = '.userIconContainer'                    # 实测: <span class='userIconContainer'>

# 抖店顶部导航：巨量千川（文本定位优先，哈希class不可靠）
DD_QIANCHUAN_NAV_TXT = "巨量千川"

# 千川：真实域名 qianchuan.jinritemai.com（实测确认，非 ad.oceanengine.com）
QC_DOMAIN_MARK = "qianchuan.jinritemai.com"
# 千川导航「财务」（实测: id=firstTitle_finance，稳定ID）
QC_FINANCE_NAV_SEL = "#firstTitle_finance"
# 千川头像（实测 [class*="avatar"] 命中）
QC_AVATAR_SEL = '[class*="avatar"]'
# 千川账户信息页字段（实测文本）
QC_ACCOUNT_NAME_TXT = "账户名称"
QC_SUBJECT_NAME_TXT = "主体名称"
QC_BOUND_SHOP_TXT = "绑定店铺"
QC_ROLE_TXT = "我的角色"
QC_SHOP_ID_PATTERN = r"ID[:：]\s*(\d+)"          # 绑定店铺行 ID：288855444
QC_ACCOUNT_ID_PATTERN = r"账户ID[:：]\s*(\d+)"    # 当前可投...账户ID：1868071507938458

# 页面关键元素（数据就绪判定）
DD_READY_MARKER = "text=账号中心"   # 抖店任意业务页数据就绪标记
QC_READY_MARKER = "text=流水对账"   # 千川财务页数据就绪标记

# 店铺ID读取（用户确认方案 2026-08-07：切换店铺后立即读取本店ID）
# 背景：单店铺只能看到自己的ID（弹窗只显示当前已选店铺），无一次性看全入口
DD_SHOP_ID_LABEL = r"店铺\s*ID\s*[:：]?\s*(\d{5,20})"   # 「店铺ID：290166323」
SHOP_ID_IN_WIN = r"ID\s*[:：]\s*(\d{5,20})"             # 「店铺」锚点窗口内的「ID：xxx」
POPUP_DESC_SEL = '[class*="descContent"]'              # 实测弹窗店铺信息浮层 index_descContent__3KWDy


# ==================== 抖店侧 ====================

def wait_doudian_ready(page, timeout=20000):
    """
    等待抖店页面数据就绪（进入后台后、切店前调用）
    2026-08-09 headless e2e 教训：固定 sleep 不可靠（SPA 加载有随机性），
    页面未就绪就切店会导致「无法唤起选择页」连锁失败。
    注：text= 与 css 选择器不能逗号混用（Playwright 解析失败），分步等待。
    Returns:
        "select_page" / "workbench" / "unknown"
    """
    try:
        page.wait_for_selector("text=请选择店铺", timeout=min(timeout, 8000))
        return "select_page"
    except Exception:
        try:
            page.wait_for_selector(DD_SHOP_NAME_SEL, timeout=timeout)
            return "workbench"
        except Exception:
            logger.warning("[抖店] 页面就绪等待超时（未出现请选择店铺/工作台店铺名），继续尝试")
            return "unknown"


def discover_doudian_shops(page):
    """
    从抖店发现该账号下全部店铺（含店铺信息）

    实测流程（2026-08-07 确认，上官账号18家）：
      路径A（登录后弹「请选择店铺」页）：直接提取
      路径B（已进入工作台）：点击右上角店铺名(.headerShopName)
           → 点「切换组织」 → 出现店铺列表（roleItem 结构相同）
    每个店铺项：index_roleItem__vKGup（稳定非哈希class）
      - 店铺名:   index_introName__3LLip
      - 角色/类型/状态: index_introDescItem

    Returns:
        list[dict]: [{"name": "...", "shop_id": "", "role": "...", "status": "..."}, ...]
    """
    shops = []
    try:
        # 等待页面就绪：出现「请选择店铺」或工作台店铺名任一项
        # （2026-08-08 实测教训：URL 就绪 ≠ 数据就绪，登录后 SPA 加载慢时
        #   直接读 body/点击会误判或超时——如 8/8 14:41 的 8s 超时）
        # 注：text= 与 css 选择器不能直接逗号混用（Playwright 会解析失败），分步等待
        try:
            page.wait_for_selector("text=请选择店铺", timeout=8000)
        except Exception:
            try:
                page.wait_for_selector(DD_SHOP_NAME_SEL, timeout=15000)
            except Exception:
                logger.warning("[抖店] 页面就绪等待超时（未出现请选择店铺/工作台店铺名），继续尝试")

        # 路径A：登录页直接有「请选择店铺」
        body = page.inner_text("body")
        if "请选择店铺" not in body:
            # 路径B：工作台内点店铺名 → 切换组织
            logger.info("[抖店] 工作台内，尝试通过「切换组织」打开店铺列表...")
            try:
                page.click(DD_SHOP_NAME_SEL, timeout=10000)
                time.sleep(2)
                page.locator("text=切换组织").first.click(timeout=8000)
                time.sleep(4)
            except Exception as e:
                logger.warning(f"[抖店] 无法打开切换组织: {e}")
                return shops
            # 确认店铺列表出现：等 roleItem 店铺项（2026-08-08 实测发现：
            # 真实切换组织弹窗的标题文本不一定是「请选择店铺」，不能依赖文本判定）
            try:
                page.wait_for_selector(DD_ROLE_ITEM_SEL, timeout=8000)
            except Exception:
                logger.warning("[抖店] 切换组织后未出现店铺项(roleItem)")
                return shops

        # 滚动加载（保险起见，懒加载场景）
        last_count = -1
        for _ in range(6):
            try:
                page.evaluate("""() => {
                    [...document.querySelectorAll('[class*="modal-body"], [class*="list"],
                      [class*="scroll"], [class*="roleList"]')]
                      .forEach(e => { if (e.scrollHeight > e.clientHeight) e.scrollTop = e.scrollHeight; });
                    window.scrollTo(0, document.body.scrollHeight);
                }""")
            except Exception:
                pass
            time.sleep(0.8)
            try:
                cur = page.evaluate(
                    "document.querySelectorAll('[class*=\"roleItem\"]').length")
            except Exception:
                cur = last_count
            if cur == last_count:
                break
            last_count = cur

        # 提取全部店铺
        # 注意（实测2026-08-07）：hover 店铺项弹出的浮层显示的是【当前已选店铺】的ID，
        # 不随 hover 目标变化 → 无法通过 hover 获取各家ID！
        # 店铺ID来源：千川绑定店铺（discover_qianchuan_shops）或切换到该店后读浮层（待办）
        item_els = page.query_selector_all('[class*="roleItem"]')
        for el in item_els:
            try:
                name_el = el.query_selector('[class*="introName"]')
                if not name_el:
                    continue
                name = name_el.inner_text().strip()
                descs = [d.inner_text().strip() for d in el.query_selector_all('[class*="introDescItem"]')]
                shops.append({
                    "name": name,
                    "shop_id": "",   # hover浮层不可靠；由千川绑定补充（见 discover_account_shops）
                    "role": descs[0] if len(descs) > 0 else "",
                    "type": descs[1] if len(descs) > 1 else "",
                    "status": descs[2] if len(descs) > 2 else "",
                })
            except Exception:
                continue
        logger.info(f"[抖店] 发现店铺 {len(shops)} 家: {[s['name'] for s in shops]}")
    except Exception as e:
        logger.warning(f"[抖店] 店铺发现失败（选择器可能需微调）: {e}")
    return shops


def _extract_shop_id_from_text(text, expect_shop_name=""):
    """
    从弹窗/页面文本中提取店铺ID（纯解析，供单测）
    解析必须限定范围（防跨区误抓，见《开发过程问题总结.md》足力健案例）：
      ① 优先精确标签「店铺ID：数字」
      ② 兜底：以「店铺」为锚点取窗口，窗口内找「ID：数字」
         （不锚定的裸 ID 会误抓「账户ID：xxx」千川账户ID，故禁止）
    """
    import re
    if not text:
        return ""
    # ① 精确标签
    m = re.search(DD_SHOP_ID_LABEL, text)
    if m:
        return m.group(1)
    # ② 「店铺」锚点窗口
    for m in re.finditer(r"店铺", text):
        win = text[max(0, m.start() - 20):m.start() + 80]
        mm = re.search(SHOP_ID_IN_WIN, win)
        if mm:
            return mm.group(1)
    return ""


def _get_popup_text(page):
    """
    提取 hover 头像弹窗的完整文本（2026-08-08 修复）
    真实环境 OCR 确认：弹窗含「店铺信息/店铺ID xxx/管理人/开店时间/登录账号/手机号/邮箱/
    切换组织/店铺/退出」，其中「店铺ID」是独立标签行，且【不在】descContent 类元素里
    （descContent 只命中开店时间/手机号/邮箱的值）→ 旧逻辑只读 descContent 会漏掉店铺ID。
    新逻辑：
      方式1：定位「店铺ID」文本标签 → 向上找含「店铺信息」的弹窗容器 → 取容器全文
      方式2（兜底）：body 全文（守卫 + 精确标签「店铺ID 数字」双保险）
    任何失败返回 ""（调用方保持原值）
    """
    # 方式1：定位「店铺ID」标签 → 取弹窗容器全文
    try:
        loc = page.locator("text=店铺ID").first
        loc.wait_for(state="visible", timeout=3000)
        container = loc.evaluate("""el => {
            // 从「店铺ID」标签向上，只要父级仍包含「店铺ID」文本且【不是 body/html】就继续
            // → 停在【最外层弹窗容器】（排除 body/html，避免取到全页文本——解析须限定范围）
            // 该容器同时含店铺名，供守卫校验
            let n = el;
            while (n && n.parentElement
                   && n.parentElement !== document.body
                   && n.parentElement !== document.documentElement
                   && n.parentElement.innerText
                   && n.parentElement.innerText.includes('店铺ID')) {
                n = n.parentElement;
            }
            return n;
        }""")
        t = container.inner_text().strip()
        if t:
            return t
    except Exception:
        pass
    # 方式2：body 全文兜底
    try:
        return page.inner_text("body")
    except Exception:
        return ""


def read_current_shop_id(page, expect_shop_name=""):
    """
    读取【当前店铺】的店铺ID（切店后立即调用）
    实测依据：
      - 2026-08-07 两次确认：hover 右上角头像(.userIconContainer) → 弹出「店铺信息」浮层，
        浮层只显示【当前已选店铺】的ID，不随 hover 目标变化
        → 必须在切换到目标店铺后立刻读取，且校验弹窗店铺名与目标一致
      - 2026-08-08 真实 OCR 确认：弹窗内「店铺信息」区块含「店铺ID 数字」行
    防御性：任何失败返回 ""（调用方保持原值，不影响主流程）
    """
    try:
        # ① hover 头像唤起弹窗（失败则 hover 店铺名）
        target_sel = None
        for sel in (DD_AVATAR_SEL, DD_SHOP_NAME_SEL):
            try:
                loc = page.locator(sel).first
                loc.wait_for(state="visible", timeout=4000)
                loc.hover(timeout=4000)
                target_sel = sel
                break
            except Exception:
                continue
        if not target_sel:
            logger.info("[读ID] 头像/店铺名元素不可用，跳过")
            return ""
        time.sleep(1.8)  # 等弹窗渲染

        # ② 提取弹窗全文（优先「店铺ID」标签所在弹窗容器，兜底 body）
        text = _get_popup_text(page)
        if not text:
            logger.info("[读ID] 弹窗文本提取失败，跳过")
            return ""

        # ③ 校验弹窗属于目标店铺（防读到旧店/错店ID）+ 限定范围解析
        if expect_shop_name and expect_shop_name not in text:
            logger.warning(f"[读ID] 弹窗店铺名与目标不符（期望 {expect_shop_name}），放弃读取")
            return ""
        sid = _extract_shop_id_from_text(text, expect_shop_name)
        if sid:
            logger.info(f"[读ID] 当前店铺ID: {sid}（来源: {target_sel}）")
        return sid
    except Exception as e:
        logger.warning(f"[读ID] 读取失败（忽略）: {e}")
        return ""


def _fill_shop_id_after_switch(page, shop):
    """切店后立即读取本店ID并填入 shop dict（仅在原ID为空时填充）"""
    try:
        sid = read_current_shop_id(page, shop.get("name", ""))
        if not sid:
            logger.info(f"[切换] 店铺 {shop.get('name')} 本店ID读取未果（保持原值 {shop.get('shop_id', '')}）")
            return
        old = str(shop.get("shop_id", ""))
        if not old:
            shop["shop_id"] = sid
            logger.info(f"[切换] 店铺 {shop.get('name')} 已读取本店ID: {sid}")
        elif old != sid:
            logger.info(f"[切换] 店铺 {shop.get('name')} 本店ID {sid} 与已有 {old} 不同，保留已有（千川源更完整）")
    except Exception as e:
        logger.warning(f"[切换] 读取本店ID异常（忽略）: {e}")


def _scroll_to_shop(page, shop_name, max_scrolls=8):
    """滚动店铺列表直到目标店铺可见可点击（2026-08-11 用户反馈：
    切换店铺卡住 → 目标店铺在列表下方不可见 → locator 找到但点击失败）。
    依次尝试：①元素已可见直接点 ②滚动列表容器 ③滚动页面。
    Returns:
        locator 或 None（找不到）
    """
    try:
        target = page.locator(DD_ROLE_ITEM_SEL, has_text=shop_name).first
        for _ in range(max_scrolls):
            try:
                target.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass
            try:
                # 可见性检查：bounding_box 非空即视为可点击
                bb = target.bounding_box(timeout=2000)
                if bb and bb["width"] > 0 and bb["height"] > 0:
                    return target
            except Exception:
                pass
            # 滚动可滚动容器（切换组织列表）或页面
            scrolled = page.evaluate("""() => {
                let done = false;
                document.querySelectorAll('[class*="scroll"], [class*="roleList"], [class*="list"]').forEach(e => {
                    if (e.scrollHeight > e.clientHeight && !done) {
                        e.scrollTop += e.clientHeight * 0.8;
                        done = true;
                    }
                });
                if (!done) window.scrollBy(0, window.innerHeight * 0.8);
                return done;
            }""")
            time.sleep(0.8)
        return target  # 尽力返回（调用方点击时若仍不可见会抛异常）
    except Exception:
        return None


def switch_shop(page, shop):
    """
    切换到目标店铺（基于「请选择店铺」页，实测2026-08-07）

    实测：多店铺账号登录后弹「请选择店铺」页，点击店铺项即切换。
    若当前不在选择页（已进工作台），尝试通过右上角店铺名重新唤起选择页。

    Args:
        shop: {"name": ..., "shop_id": ...}
    """
    try:
        body = page.inner_text("body")
        if "请选择店铺" in body:
            # 在选择页：滚动到目标店铺并点击（2026-08-11 修复：列表下方店铺不可见卡住）
            target = _scroll_to_shop(page, shop["name"])
            if target is not None:
                target.click(timeout=8000)
            else:
                page.locator(DD_ROLE_ITEM_SEL, has_text=shop["name"]).first.click(timeout=8000)
            logger.info(f"[切换] 选择页切换到店铺: {shop['name']}")
        else:
            # ★ 2026-08-16 提速优化（保守方案B）：当前已在目标店铺 → 跳过完整切店流程。
            #   账号中心等多店采集时第一家店本就处于当前店铺，白切一次浪费 20s+；
            #   读顶部店铺名与目标一致即直接返回（仍补读ID+拟人化间隔，风控节奏不变）。
            try:
                cur_name = page.locator(DD_SHOP_NAME_SEL).first.inner_text(timeout=2000).strip()
                if cur_name and cur_name == shop["name"]:
                    logger.info(f"[切换] 当前已在店铺「{cur_name}」，跳过切换（提速）")
                    _fill_shop_id_after_switch(page, shop)
                    human_pause()
                    return
            except Exception:
                pass
            # 已进工作台：点击右上角店铺名 → 弹出菜单 → 点「切换组织」→ 店铺列表
            # 实测（2026-08-08 真实浏览器模拟验证）：点头像店铺名只出【菜单】，
            # 必须再点「切换组织」才出现店铺列表；直接点店铺项会超时失败
            try:
                page.click(DD_SHOP_NAME_SEL, timeout=5000)
                time.sleep(2)
                try:
                    page.locator("text=切换组织").first.click(timeout=4000)
                    time.sleep(2)
                except Exception:
                    # 单店铺账号可能无「切换组织」入口；也可能菜单直接列出店铺
                    logger.info(f"[切换] 无「切换组织」入口或已直接列出，继续")
                # 2026-08-11 修复：先滚动到目标店铺再点击（列表下方店铺不可见会卡住）
                target = _scroll_to_shop(page, shop["name"])
                if target is not None:
                    target.click(timeout=8000)
                    logger.info(f"[切换] 工作台切换到店铺: {shop['name']}")
                else:
                    page.locator(DD_ROLE_ITEM_SEL, has_text=shop["name"]).first.click(timeout=8000)
                    logger.info(f"[切换] 工作台切换到店铺: {shop['name']}")
            except Exception:
                # 兜底：无法切换则直接访问店铺中心页（单店铺账号通常无需切换）
                logger.info(f"[切换] 无法唤起选择页，尝试直接进入（单店铺场景）")
        # 等待数据就绪（URL 就绪 ≠ 数据就绪）
        # 2026-08-15 用户要求：等待 15s → 7s（提速）
        try:
            page.wait_for_selector(DD_READY_MARKER, timeout=7000)
        except Exception:
            logger.warning(f"[切换] 店铺 {shop['name']} 数据就绪标记未出现，继续")
        # ★ 切店后立即读取本店ID（用户确认方案 2026-08-07）：
        #   单店铺只能看到自己的ID → 切换完成后马上读，填入 shop dict
        _fill_shop_id_after_switch(page, shop)
        human_pause()
    except Exception as e:
        logger.error(f"[切换] 切换店铺失败 {shop['name']}: {e}")
        raise


def goto_qianchuan(page):
    """
    从抖店顶部导航跳转巨量千川（SSO 自动登录）

    实测（2026-08-07 探测）：
      - 「巨量千川」是悬浮导航（index_menuItem），点击展开浮层（index_floatLayer）
      - 浮层内含「资金管理」等子项，点击后【新开标签页】跳转千川
      - 千川域名是 qianchuan.jinritemai.com（不是 ad.oceanengine.com）
      - ⚠️ 并非所有账号都有「巨量千川」导航（小雨账号5家店铺均无千川入口，
        说明该账号无千川投放权限）→ 此时应跳过千川采集而非报错

    Returns:
        千川页面的 page 对象；无千川权限时返回 None
    """
    try:
        # ① 判断是否有「巨量千川」导航（无权限账号不显示）
        qc_nav = page.locator("text=巨量千川").count()
        if qc_nav == 0:
            logger.info("[跳转] 该账号无「巨量千川」入口（无千川权限），跳过千川采集")
            return None
        # 2026-08-11 修复：优先复用已有千川标签（避免每次采集新开标签累积，
        #   且新标签未加载完就返回 → 千川页 body 未就绪 → 点「财务」失败）
        # 2026-08-12 优化：优先复用 finance 页（含财务结构，省去点「财务」步骤）
        for pg in page.context.pages:
            if "qianchuan.jinritemai.com/finance" in pg.url:
                logger.info(f"[跳转] 复用已有千川 finance 页: {pg.url[:50]}")
                return pg
        for pg in page.context.pages:
            if "qianchuan.jinritemai.com" in pg.url:
                logger.info(f"[跳转] 复用已有千川标签: {pg.url[:50]}")
                return pg
        page.locator("text=巨量千川").first.click(timeout=10000)
        time.sleep(2)
        # ② 浮层中点击「资金管理」（千川财务入口）
        try:
            page.locator(".index_floatLayer", has_text="资金管理").first.click(timeout=5000)
        except Exception:
            # 兜底：直接找「资金管理」文本
            page.locator("text=资金管理").first.click(timeout=5000)
        # ③ 等待新标签页出现并切换
        time.sleep(6)
        if len(page.context.pages) > 1:
            page = page.context.pages[-1]
        # 2026-08-11 修复：等千川页加载完成（body 就绪）再返回，
        #   否则后续点「财务」会因页面未加载失败
        try:
            page.wait_for_selector("body", timeout=15000)
            time.sleep(3)
        except Exception:
            logger.warning("[跳转] 千川页 body 未就绪（继续尝试）")
        logger.info(f"[跳转] 已跳转千川: {page.url[:60]}")
        return page
    except Exception as e:
        logger.error(f"[跳转] 跳转千川失败: {e}")
        raise


def goto_doudian(page):
    """从千川跳回抖店"""
    try:
        # 千川顶部导航通常有抖店/商家入口；兜底用 URL 直接返回
        try:
            page.locator('text=抖店').first.click(timeout=5000)
        except Exception:
            page.goto("https://fxg.jinritemai.com/", wait_until="domcontentloaded", timeout=20000)
        time.sleep(3)
        logger.info("[跳转] 已返回抖店")
    except Exception as e:
        logger.error(f"[跳转] 返回抖店失败: {e}")


# ==================== 千川侧 ====================

def discover_qianchuan_shops(page):
    """
    遍历同一手机/邮箱下的全部千川账号，提取账号信息

    实测（2026-08-07，上官账号）：访问千川财务页 finance 后，
    页面展示「选择账户」面板 = 同手机/邮箱下全部千川账号清单（68个），
    每项格式：账号名\nID: 千川账号ID
    账号名中带「ID：92009212」样式的 = 有绑定店铺（该数字即店铺ID）

    规则（用户确认）：
      - 有绑定店铺 → {"name": 店铺名, "shop_id": 店铺ID, "qc_account_id": 千川账号ID, "valid": True}
      - 无绑定店铺 → {"name": "", "shop_id": "", "qc_account_id": 千川账号ID, "valid": False}
      - 【停用】账号 → 跳过

    Returns:
        list[dict]: 全部千川账号信息（含无店铺的）
    """
    import re
    accounts = []
    try:
        # ① 访问千川财务页（触发「选择账户」面板）
        page.goto("https://qianchuan.jinritemai.com/finance",
                  wait_until="domcontentloaded", timeout=30000)
        time.sleep(5)
        body = page.inner_text("body")

        # ② 解析���号清单："名称\nID: xxx"
        pairs = re.findall(r"([^\n]{2,40})\nID[:：]\s*(\d+)", body)
        seen = set()
        for name, aid in pairs:
            name = name.strip()
            if not name or name.startswith("【停用】"):
                continue
            key = (name, aid)
            if key in seen:
                continue
            seen.add(key)
            # ③ 判断是否有绑定店铺：账号名内含「ID：数字」或「ID: 数字」
            m = re.search(r"ID[:：]\s*(\d+)", name)
            if m:
                # 有店铺：店铺名 = 去掉 ID 标记部分及残留符号
                shop_name = re.sub(r"ID[:：]\s*\d+", "", name)
                shop_name = re.sub(r"[【】\[\]]", "", shop_name).strip(" -")
                accounts.append({
                    "name": shop_name or name,
                    "shop_id": m.group(1),
                    "qc_account_id": aid,
                    "valid": True,
                })
            else:
                # 无店铺：只记录千川账号ID
                accounts.append({
                    "name": name,
                    "shop_id": "",
                    "qc_account_id": aid,
                    "valid": False,
                })
        logger.info(f"[千川] 发现账号 {len(accounts)} 个 "
                    f"（有效店铺 {sum(1 for a in accounts if a['valid'])} 个）")
    except Exception as e:
        logger.warning(f"[千川] 提取账号信息失败: {e}")
    return accounts


def _extract_current_qianchuan_account(page):
    """
    从当前千川账户信息页提取账号信息（实测2026-08-07，上官账号）

    实测页面文本结构：
      账户名称  SENMA森马伟苏专卖店
      主体名称  泉州伟苏贸易有限公司
      绑定店铺  SENMA森马伟苏专卖店  ID：288855444
      当前可投全店托管计划的账户ID：1868071507938458
      我的角色  管理员
    """
    import re
    info = {"name": "", "shop_id": "", "qc_account_id": "", "valid": False}
    try:
        body = page.inner_text("body")
        # 绑定店铺名：取「绑定店铺」后、ID前的文本
        if QC_BOUND_SHOP_TXT in body:
            idx = body.find(QC_BOUND_SHOP_TXT)
            seg = body[idx:idx + 120]
            m = re.search(QC_SHOP_ID_PATTERN, seg)
            if m:
                info["shop_id"] = m.group(1)
                # 店铺名 = 「绑定店铺」与 ID 之间的文本
                name_part = seg.replace(QC_BOUND_SHOP_TXT, "").split("ID")[0].strip()
                info["name"] = name_part
                info["valid"] = True
        # 千川账号ID（账户ID：xxx）
        m_id = re.search(QC_ACCOUNT_ID_PATTERN, body)
        if m_id:
            info["qc_account_id"] = m_id.group(1)
    except Exception as e:
        logger.warning(f"[千川] 解析账户信息失败: {e}")
    return info


def _parse_shop_name(row_text):
    """从绑定店铺行文本提取店铺名（如 YEAE听曼专卖店）"""
    if not row_text:
        return ""
    # 绑定店铺行一般形如：绑定店铺 YEAE听曼专卖店 ID: 290166323
    import re
    text = row_text.replace("绑定店铺", "").strip()
    # 取 ID 之前的部分作为店铺名
    m = re.split(r"ID[:：]", text)
    return m[0].strip() if m else text


def _parse_shop_id(row_text):
    """从绑定店铺行文本提取店铺ID（数字）"""
    import re
    if not row_text:
        return ""
    m = re.search(r"ID[:：]\s*(\d+)", row_text)
    return m.group(1) if m else ""


# ==================== 汇总 ====================

def build_shop_list(page, with_doudian=True, with_qianchuan=True):
    """
    构建完整店铺清单（合并抖店 + 千川有效店铺）

    Returns:
        (all_accounts, valid_shops)
        all_accounts: 全部账号信息（含无店铺千川账号，供 ID 记录）
        valid_shops:  有效店铺清单（有店铺ID的，用于逐店采集）
    """
    all_accounts = []
    valid_shops = []

    if with_doudian:
        dd = discover_doudian_shops(page)
        for s in dd:
            entry = {"name": s["name"], "shop_id": s["shop_id"],
                     "qc_account_id": "", "platform": "doudian", "valid": True}
            all_accounts.append(entry)
            if s["shop_id"]:
                valid_shops.append(entry)

    if with_qianchuan:
        # 先跳转千川（SSO 自动登录）
        goto_qianchuan(page)
        qc = discover_qianchuan_shops(page)
        for s in qc:
            entry = {"name": s["name"], "shop_id": s["shop_id"],
                     "qc_account_id": s["qc_account_id"], "platform": "qianchuan",
                     "valid": s["valid"]}
            all_accounts.append(entry)
            if s["valid"]:
                valid_shops.append(entry)
        # 跳回抖店
        goto_doudian(page)

    return all_accounts, valid_shops


if __name__ == "__main__":
    print("shop_manager 模块自检：")
    print("  - discover_doudian_shops: 从抖店头像弹窗发现店铺")
    print("  - discover_qianchuan_shops: 从千川账户信息页提取账号（过滤无店铺）")
    print("  - switch_shop / goto_qianchuan / goto_doudian: 跨平台切换")
    print("  - build_shop_list: 合并构建完整清单")
    # 选择器解析自检
    test = "绑定店铺 YEAE听曼专卖店 ID: 290166323"
    print(f"  - 店铺名解析测试: {_parse_shop_name(test)!r}")
    print(f"  - 店铺ID解析测试: {_parse_shop_id(test)!r}")
