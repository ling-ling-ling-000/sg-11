# collectors/fund_bill.py
# 任务1：抖商资金模块 - 资金账单采集
# 数据源：抖店后台 → 左侧导航「账单管理」→ 新界面顶部「资金账单」
#
# 2026-08-09 方案B（接口直调）实现（用户确认）：
#   - 背景：页面 auxo-picker 日期组件为 readonly range 状态机，程序化选日期不可靠；
#           且页面表格只显示最近 10 天（无翻页/滚动），页面解析拿不全数据
#   - 方案B：直接调用页面查询接口 POST /bill_center/domestic/shop/query_item
#     （16:37-16:50 真机验证：7月 633 条完整拿到，页面仅 10 天）
#   - 接口特性：
#       body: {"time_type":"BILL_TIME","start_time":"yyyy-MM-dd 00:00:00",
#              "end_time":"yyyy-MM-dd 23:59:59","page":0,"size":100,
#              "query_type":"CHARGE_BILL_ITEM"}
#       data: 数组，每项是 JSON 字符串（需二次 parse）
#       total: 总条数；分页 page/size（size=100）
#       金额字段为分单位（÷100 转元）
#   - 页面解析保留为兜底（_parse_fund_table，页面改版/接口失效时启用）

import logging
import time

from .base import create_browser_context
from .bill_nav import navigate_to_bill_page, FUND_BILL_TAB_TXT

logger = logging.getLogger(__name__)

# 分页大小（接口实测有效）
_PAGE_SIZE = 100


def _fen2yuan(v):
    """分 → 元（保留 2 位小数）；非数字原样返回"""
    try:
        f = float(v)
        return round(f / 100, 2)
    except (TypeError, ValueError):
        return v if v else 0


# 接口字段 → 导出中文列名映射（2026-08-09 真机字段确认）
# (中文列名, 接口字段名, 转换函数 or None)
FUND_FIELD_MAP = [
    ("动账时间",      "bill_time",                 None),
    ("动账流水号",    "account_trade_no",          None),
    ("动账方向",      "fund_flow",                 None),  # fund_flow=中文(入账/出账)，fund_flow_name=代码(IN/OUT)
    ("动账账户",      "account_type_name",         None),
    ("动账金额(元)",  "account_amount",            _fen2yuan),
    ("动账场景",      "trans_scene",               None),
    ("业务类型",      "biz_type_desc",             None),
    ("业务描述",      "account_bill_desc",         None),
    ("订单号",        "order_id",                  None),
    ("售后编号",      "after_sale_service_no",     None),
    ("下单时间",      "business_order_create_time", None),
    ("商品ID",        "product_id",                None),
    ("商品名称",      "product_name",              None),
    ("达人ID",        "author_id",                 None),
    ("达人名称",      "author_name",               None),
    ("订单实付应结(元)", "pay_amount",             _fen2yuan),
    ("退款金额(元)",  "refund_amount",             _fen2yuan),
    ("佣金(元)",      "commission",                _fen2yuan),
    ("平台服务费(元)", "platform_service_fee",     _fen2yuan),
    ("收款主体",      "collection_subject_name",   None),
    ("备注",          "remark",                    None),
]


def _map_fund_item(it):
    """接口记录 dict → 导出记录 dict（中文列名 + 单位转换）"""
    rec = {}
    for zh, key, conv in FUND_FIELD_MAP:
        v = it.get(key, "")
        if conv is not None:
            v = conv(v)
        rec[zh] = v if v is not None else ""
    return rec


# ============ 页面解析兜底（保留，接口失效时启用） ============

def _parse_fund_table(page):
    """
    动态解析资金账单表格（auxo-table，标准 table）
    - 表头取 thead 最后一行 th（第一行是分组标题，跳过）
    - 数据行跳过测距行（auxo-table-measure-row）与全空行
    """
    records = []
    try:
        headers = []
        try:
            thead_rows = page.query_selector_all("table thead tr")
            if thead_rows:
                last = thead_rows[-1]
                headers = [c.inner_text().strip() for c in last.query_selector_all("th")]
        except Exception:
            pass
        if not headers:
            logger.warning("[资金账单] 未取到表头（thead 结构异常）")
            return []
        logger.info(f"[资金账单] 表头 {len(headers)} 列: {headers}")

        rows = page.query_selector_all("table tbody tr")
        for r in rows:
            try:
                cls = r.get_attribute("class") or ""
                if "measure" in cls:
                    continue  # 测距行
                cells = r.query_selector_all("td")
                texts = [c.inner_text().strip() for c in cells]
                if not any(texts):
                    continue
                rec = {}
                for i, h in enumerate(headers):
                    rec[h] = texts[i] if i < len(texts) else ""
                if any(v for v in rec.values()):
                    records.append(rec)
            except Exception:
                continue
        logger.info(f"[资金账单] 页面解析 {len(records)} 行")
    except Exception as e:
        logger.warning(f"[资金账单] 表格解析失败: {e}")
    return records


# ============ 方案B：接口直调（主路径） ============

def _collect_by_api(bill_page, start_date, end_date):
    """
    通过页面上下文 fetch 调用查询接口，循环分页拉全（2026-08-09 真机验证）
    必须在该域名页面上下文执行（自动携带登录 cookies）
    """
    js = f"""
    (async () => {{
      const all = [];
      let page = 0;
      while (true) {{
        const resp = await fetch('/bill_center/domestic/shop/query_item', {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{
            time_type: 'BILL_TIME',
            start_time: '{start_date} 00:00:00',
            end_time: '{end_date} 23:59:59',
            page: page,
            size: {_PAGE_SIZE},
            query_type: 'CHARGE_BILL_ITEM'
          }})
        }});
        const d = await resp.json();
        if (!d || d.code !== '100000') {{
          return {{__error__: (d && d.msg) || '接口异常'}};
        }}
        const arr = Array.isArray(d.data) ? d.data : [];
        for (const s of arr) {{
          try {{
            // data 元素实测为 JSON 字符串；兼容已是对象的情况
            const obj = (typeof s === 'string') ? JSON.parse(s) : s;
            if (obj && typeof obj === 'object') all.push(obj);
          }} catch(e) {{}}
        }}
        // 防死循环（复检 2026-08-09）：用 total 计算页数上限 + 绝对上限 100 页
        const total = Number(d.total) || 0;
        const maxPages = Math.ceil(total / {_PAGE_SIZE}) + 1;
        if (arr.length < {_PAGE_SIZE} || page + 1 >= maxPages || page >= 100) break;
        page++;
        await new Promise(r => setTimeout(r, 300));
      }}
      return all;
    }})()
    """
    try:
        result = bill_page.evaluate(js)
        if isinstance(result, dict) and result.get("__error__"):
            # 接口业务错误（登录失效/无权限等）：返回 None 走页面兜底，不产出假空数据
            logger.error(f"[资金账单] 接口返回异常: {result.get('__error__')}")
            return None
        items = result if isinstance(result, list) else []
        logger.info(f"[资金账单] 接口返回 {len(items)} 条原始记录")
        return [_map_fund_item(it) for it in items]
    except Exception as e:
        logger.warning(f"[资金账单] 接口调用失败（走页面解析兜底）: {e}")
        return None  # None 表示接口路径失败，调用方走兜底


def collect_fund_bill(auth_file, shop, start_date, end_date, headless=False, attach_port=0):
    """
    采集资金账单数据（方案B 接口直调，2026-08-09）

    流程：
      抖商 → 切目标店铺 → 账单管理 → 资金账单页
      → 页面上下文 fetch 查询接口 → 循环分页拉全 → 字段映射导出
      接口失败时回退页面解析兜底

    Args:
        auth_file: 登录态文件路径
        shop: 店铺配置 dict（含 name）
        start_date: 开始日期 YYYY-MM-DD
        end_date: 结束日期 YYYY-MM-DD
        headless: 是否无头

    Returns:
        list[dict]: [{"动账时间":..., "动账流水号":..., "动账金额(元)":..., ...}, ...]
    """
    shop_name = shop.get("name", "未知店铺")
    logger.info(f"[{shop_name}] 开始采集资金账单（方案B接口直调）{start_date} ~ {end_date}")

    p, browser, context, page = create_browser_context(auth_file, headless=headless, attach_port=attach_port)

    records = []
    try:
        # ① 进入抖店后台（必须带后台路径，根路径是营销页）
        if attach_port > 0:
            # 2026-08-11 修复：attach 模式复用已有页面——不 goto（页面已在后台，
            #   goto 会撞上导航中的页面报 ERR_ABORTED），直接等待就绪
            logger.info(f"[{shop_name}] attach 模式：复用当前页面（跳过 goto）")
        else:
            page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                      wait_until="domcontentloaded", timeout=45000)
        time.sleep(3)
        # 等待页面数据就绪再切店（固定 sleep 不可靠，2026-08-09 headless e2e 教训）
        from .shop_manager import wait_doudian_ready
        try:
            wait_doudian_ready(page)
        except Exception:
            pass

        # ② 切换到【目标】店铺（多店铺账号），切店后自动读取本店ID
        from .shop_manager import switch_shop
        try:
            switch_shop(page, shop)
        except Exception as e:
            logger.warning(f"[{shop_name}] 切换目标店铺失败: {e}")

        # ③ 导航到账单管理 → 资金账单（提供同域页面上下文，fetch 自动带登录态）
        bill_page = navigate_to_bill_page(page, FUND_BILL_TAB_TXT)

        # ④ 方案B：接口直调（主路径）
        api_records = _collect_by_api(bill_page, start_date, end_date)
        if api_records is not None:
            records = api_records
        else:
            # ⑤ 兜底：页面解析（需先设置日期+查询；页面组件 readonly 时可能失败）
            try:
                bill_page.locator('input[placeholder="开始日期"]').fill(start_date)
                bill_page.locator('input[placeholder="结束日期"]').fill(end_date)
                time.sleep(1)
                bill_page.locator("text=查询").first.click(timeout=8000)
                time.sleep(4)
                records = _parse_fund_table(bill_page)
            except Exception as e:
                logger.warning(f"[{shop_name}] 页面兜底采集失败: {e}")
                records = []

        logger.info(f"[{shop_name}] 资金账单 {len(records)} 条")
        try:
            bill_page.screenshot(path=f"output/screenshots/{shop_name}_fund_bill.png")
        except Exception:
            pass

    except Exception as e:
        logger.error(f"[{shop_name}] 资金账单采集失败: {e}")
        raise
    finally:
        # 2026-08-11 修复：close/stop 分开保护（close 异常不再跳过 stop）
        if getattr(browser, "_attach_mode", False):
            # 复用模式：不关闭浏览器窗口，只断开连接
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

    logger.info(f"[{shop_name}] 资金账单采集完成，共 {len(records)} 条")
    return records
