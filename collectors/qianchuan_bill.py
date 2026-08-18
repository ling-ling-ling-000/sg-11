# collectors/qianchuan_bill.py
# 任务4：巨量千川 - 财务模块 - 流水对账采集
# 数据源：抖店顶部「巨量千川」→ 千川顶部「财务」→ 左侧「流水对账」（iframe 内）
#
# 2026-08-08 真机实测路径（受控浏览器验证）：
#   ① 抖店 → switch_shop(目标店铺) → goto_qianchuan（点顶部巨量千川→浮层→新标签页，URL 带 aavid）
#   ② 千川顶部「财务」(data-e2e=oc_emptyKey_home_navigatormenu_finance)
#   ③ 左侧「流水对账」——页面主体在 iframe（qianchuan.jinritemai.com/cg_trade/finance?aadvid=xxx）
#   ④ 在「查询时间」处选好时间（用户确认 2026-08-08）→ 点「立刻开始该时间段对账」→ 读表格
#   表格列（14）：日期/余额总消耗/非赠款消耗/赠款消耗/消返红包消耗/立减红包消耗/
#                共享钱包消耗/共享赠款消耗/总存入/总转入/总转出/总余额/赠款余额/非赠款余额
# 账号显示（用户确认 2026-08-08）：千川功能 → 账号/ID 用千川账户名+千川账户ID(aavid)

import logging
import re
import time

from .base import create_browser_context

logger = logging.getLogger(__name__)

QIANCHUAN_FINANCE_NAV = '[data-e2e="oc_emptyKey_home_navigatormenu_finance"]'


def _extract_aavid(url):
    """从千川 URL 提取千川账户ID（aavid / aadvid 参数）"""
    m = re.search(r"aavid=(\d+)", url)
    if not m:
        m = re.search(r"aadvid=(\d+)", url)
    return m.group(1) if m else ""


def _download_by_official_api(page, aadvid, start_date, end_date):
    """
    方案2（2026-08-12 用户决策）：千川官方下载 API 直调，获取全量流水。

    背景：页面表格解析只能拿到页面渲染的行（约 10 天/有限行数）→ 内容不全；
          官方 API `transaction/download` 返回完整官方文件（8/9 发现、8/12 attach 验证成功）。
    实现：在千川页面上下文内 fetch（浏览器原生请求，自动携带全部 cookie/头/指纹），
          零新会话（attach 复用），风控最优。auth 文件 cookie 已失效（8/12 实测
          独立请求返回"登录鉴权失败"），必须页面内发起。

    Args:
        page: 千川页面（qianchuan.jinritemai.com，同源）
        aadvid: 千川账户 ID
        start_date / end_date: YYYY-MM-DD

    Returns:
        list[dict]: 官方文件解析出的记录（列名=官方表头，含总计行）
                    失败抛异常（由调用方回退页面解析）
    """
    import base64
    import io
    from openpyxl import load_workbook

    api = ("https://qianchuan.jinritemai.com/cg_trade/finance/backend/finance/transaction/download"
           f"?start_day={start_date}&end_day={end_date}&aadvid={aadvid}")
    js = """async (api) => {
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
        return {ok: true, status: resp.status, len: bytes.length, b64: btoa(bin)};
    }"""
    res = page.evaluate(js, api)
    if not res.get("ok"):
        raise RuntimeError(f"官方下载 API HTTP {res.get('status')}: {res.get('body', '')[:100]}")
    if res["len"] < 500:
        raise RuntimeError("官方下载 API 返回内容过小（可能登录态异常）")
    raw = base64.b64decode(res["b64"])
    wb = load_workbook(io.BytesIO(raw), data_only=True)
    ws = wb.active
    headers, records = [], []
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        vals = [str(v) if v is not None else "" for v in row]
        if not any(vals):
            continue
        if not headers:
            headers = [v.strip() for v in vals]
            continue
        rec = {}
        for idx, h in enumerate(headers):
            if idx < len(vals):
                rec[h] = vals[idx]
        if any(v for v in rec.values() if v):
            records.append(rec)
    logger.info(f"[千川] 官方 API 下载成功：{len(records)} 行（{len(headers)} 列），"
                f"范围 {start_date} ~ {end_date}")
    return records


def _get_qc_account_name(page):
    """从千川页面右上角提取千川账户名（账户ID 附近的账户名）"""
    try:
        r = page.evaluate("""() => {
            const idText = document.body.innerText || '';
            // 千川账户ID显示形如「ID:1868579788563459」或「ID：1868579788563459」
            const m = idText.match(/ID[:：]\\s*(\\d{10,})/);
            if (!m) return '';
            const idx = idText.indexOf(m[0]);
            // 账户名通常在 ID 文本之前的一行
            const before = idText.slice(Math.max(0, idx - 80), idx);
            const lines = before.split('\\n').filter(l => l.trim());
            return lines.length ? lines[lines.length - 1].trim().slice(0, 40) : '';
        }""")
        return str(r or "").strip()
    except Exception:
        return ""


def _get_finance_frame(page):
    """定位千川财务页主体 iframe（src 含 cg_trade/finance）"""
    for f in page.frames:
        try:
            if "cg_trade/finance" in (f.url or ""):
                return f
        except Exception:
            continue
    return None


# 弹窗选择器（2026-08-09 审查补丁二；逻辑源自 verify_plan_a.py 真机验证：
#   8/9 14:16 实测移除 DOM 后点「财务」成功；.close-button JS 点击无效）
QC_MODAL_SELS = [
    ".overall-release-modal-v2-wrap",
    "[class*=modal]",
    "[class*=popup]",
    # 2026-08-11 新增：coobee 组件弹窗（hover 左侧菜单触发，拦截点击）
    "[class*=coobee-modal]",
]


def _remove_qc_modal(page):
    """
    移除千川页面的弹窗（发布引导弹窗/营销弹窗），防止遮挡顶部「财务」点击。
    直接 remove DOM（真机验证有效，2026-08-09）；无弹窗时静默跳过。
    Returns:
        bool: 是否移除过弹窗
    """
    try:
        sels = "', '".join(QC_MODAL_SELS)
        removed = page.evaluate(f"""() => {{
            let n = 0;
            for (const sel of ['{sels}']) {{
                for (const el of document.querySelectorAll(sel)) {{
                    const r = el.getBoundingClientRect();
                    if (r.width > 100 && r.height > 80) {{ el.remove(); n++; }}
                }}
            }}
            // 2026-08-11 修复：清理 tippy tooltip（悬浮在左侧菜单上拦截点击，
            //   导致「流水对账」点击失败 → 卡在财务默认页）
            for (const el of document.querySelectorAll('[data-tippy-root], [id^="tippy-"]')) {{
                const r = el.getBoundingClientRect();
                if (r.width > 0 && r.height > 0) {{ el.remove(); n++; }}
            }}
            return n;
        }}""")
        if removed:
            logger.info(f"[千川] 已移除 {removed} 个弹窗/tooltip")
            time.sleep(0.5)
            return True
        return False
    except Exception:
        return False


def _parse_table(frame):
    """在 iframe 内动态解析流水对账表格（标准 table，动态表头）"""
    records = []
    try:
        rows = frame.query_selector_all("table tbody tr")
        if not rows:
            rows = frame.query_selector_all("table tr")
        if not rows:
            logger.warning("[千川] 流水对账表格无数据行")
            return []
        headers = []
        try:
            ths = frame.query_selector_all("table thead th")
            if ths:
                headers = [t.inner_text().strip() for t in ths]
        except Exception:
            pass
        if not headers:
            cells = rows[0].query_selector_all("th, td")
            headers = [c.inner_text().strip() for c in cells]
            rows = rows[1:]
        headers = [h for h in headers if h]
        for r in rows:
            cells = r.query_selector_all("td")
            if not cells:
                continue
            texts = [c.inner_text().strip() for c in cells]
            rec = {}
            for i, h in enumerate(headers):
                rec[h] = texts[i] if i < len(texts) else ""
            if any(v for v in rec.values()):
                records.append(rec)
        logger.info(f"[千川] 流水对账解析 {len(records)} 行，列: {headers}")
    except Exception as e:
        logger.warning(f"[千川] 表格解析失败: {e}")
    return records


def _month_key(date_str):
    """'2026-06-01' → '2026年6月'"""
    import datetime
    dt = datetime.date(int(date_str[:4]), int(date_str[5:7]), int(date_str[8:10]))
    return f"{dt.year}年{dt.month}月"


def _month_cmp(a, b):
    """比较两个月份标签 '2026年5月'：a>b 返回1, a<b 返回-1, 相等0；解析失败返回0"""
    def _v(s):
        import re
        m = re.match(r"(\d{4})年(\d{1,2})月", s or "")
        return (int(m.group(1)), int(m.group(2))) if m else None
    va, vb = _v(a), _v(b)
    if not va or not vb:
        return 0
    return (va > vb) - (va < vb)


def _panel_month_titles(frame):
    """读取日期面板当前显示的两个月份标题（如 ['2026年5月','2026年6月']）"""
    try:
        return frame.evaluate("""() => {
            const t = [];
            for (const v of document.querySelectorAll('.byted-finance-date-title')) t.push((v.innerText||'').trim());
            return t;
        }""") or []
    except Exception:
        return []


def _click_nav(frame, direction):
    """
    点击面板翻月按钮（Playwright 真实点击；真机实测 2026-08-08：
      JS click / MouseEvent 均无效——React 合成事件需真实鼠标操作）
    direction: 1=向后翻(更晚月份，点右月 next 单箭头)；-1=向前翻(更早月份，点左月 prev 单箭头)
    结构：.byted-finance-date-view 左月(索引0)/右月(索引1)；
          nav 按钮 .byted-finance-date-nav-next/.byted-finance-date-nav-prev
          单箭头图标 .byted-finance-icon-right / .byted-finance-icon-left（double 为跳年，不用）
    """
    try:
        views = frame.locator(".byted-finance-date-view")
        if direction > 0:
            btn = views.nth(1).locator(".byted-finance-date-nav-next .byted-finance-icon-right").first
        else:
            btn = views.nth(0).locator(".byted-finance-date-nav-prev .byted-finance-icon-left").first
        btn.click(timeout=5000)
        time.sleep(0.8)
        return True
    except Exception as e:
        logger.warning(f"[千川] 翻月点击失败(dir={direction}): {e}")
        return False


def _ensure_month_visible(frame, target_key, max_flips=12):
    """
    翻月直到目标月份出现在面板（每次翻2个月，最多 max_flips 次防死循环）
    target_key: 月份标签如 '2026年1月'
    """
    for _ in range(max_flips):
        titles = _panel_month_titles(frame)
        if target_key in titles:
            return True
        if len(titles) < 2:
            return False
        # 目标月比右月更晚 → 向后翻；比左月更早 → 向前翻
        if _month_cmp(target_key, titles[1]) > 0:
            if not _click_nav(frame, 1):
                return False
        elif _month_cmp(target_key, titles[0]) < 0:
            if not _click_nav(frame, -1):
                return False
        else:
            return False
    logger.warning(f"[千川] 翻月超限仍未出现 {target_key}（当前 {titles}）")
    return False


def _pick_date_in_panel(frame, month_label, day):
    """
    确保目标月份可见后，在面板内点击指定日期（JS 点击）
    2026-08-09 实测：Playwright 组合选择器
      .byted-finance-date-view:has(.byted-finance-date-title:text-is(...)) span:text-is(day)
      匹配不到日期格子（:has 内嵌 text-is 解析问题）；JS 点击日期格子已验证有效
    month_label: 月份标签如 '2026年6月'；day: 日号字符串如 '1'
    """
    try:
        if not _ensure_month_visible(frame, month_label):
            return False
        ok = frame.evaluate("""([month, day]) => {
            for (const v of document.querySelectorAll('.byted-finance-date-view')) {
                const title = ((v.querySelector('.byted-finance-date-title')||{}).innerText||'').trim();
                if (title.includes(month)) {
                    const cells = [...v.querySelectorAll('span, div')].filter(e =>
                        e.childElementCount === 0 && (e.innerText||'').trim() === String(day));
                    if (cells.length) { cells[0].click(); return true; }
                }
            }
            return false;
        }""", [month_label, day])
        time.sleep(0.5)
        return bool(ok)
    except Exception as e:
        logger.warning(f"[千川] 面板选日期失败({month_label} {day}): {e}")
        return False


def _open_time_panel(frame):
    """
    点击「查询时间」输入框打开日期面板
    2026-08-09 实测：input 是 readonly 且被 <label class="byted-finance-input-inner__wrapper">
    覆盖拦截（Playwright 命中测试失败）→ 必须点击 label 或 JS 点击（不做命中测试）
    """
    try:
        loc = frame.locator('label:has(input[placeholder*="开始时间"])').first
        loc.click(timeout=8000)
        time.sleep(1.5)
        return True
    except Exception:
        # 兜底：JS 点击 input（绕过命中测试，已验证有效）
        try:
            frame.evaluate("""() => {
                const inp = document.querySelector('input[placeholder*="开始时间"]');
                if (inp) inp.click();
            }""")
            time.sleep(1.5)
            return True
        except Exception:
            return False


def _set_query_time_and_reconcile(frame, start_date, end_date):
    """
    在「查询时间」处选择日期并点击「立刻开始该时间段对账」
    （用户确认 2026-08-08：时间选择在查询时间处完成）
    真机验证机制：点击输入框(placeholder 含"开始时间") → 弹双月日历面板
    → 面板内点开始日期 → 点结束日期 → 面板自动关闭、输入框更新"开始 ~ 结束"
    跨月：目标月份不在面板时自动翻月（右月 next / 左月 prev，每次 ±2 月）
    """
    try:
        # ① 点击日期输入框弹出面板
        if not _open_time_panel(frame):
            logger.warning("[千川] 无法打开日期面板")
            return False

        # ② 面板内选开始/结束日期（先确保月份可见再点日）
        m1, d1 = _month_key(start_date), str(int(start_date[8:10]))
        m2, d2 = _month_key(end_date), str(int(end_date[8:10]))
        ok1 = _pick_date_in_panel(frame, m1, d1)
        time.sleep(0.6)
        ok2 = _pick_date_in_panel(frame, m2, d2)
        time.sleep(1)
        if not (ok1 and ok2):
            logger.warning(f"[千川] 面板选日期不完整 ok1={ok1} ok2={ok2}（月份/日期不可达）")
            return False
        # ③ 点「立刻开始该时间段对账」
        try:
            frame.locator("text=立刻开始该时间段对账").first.click(timeout=8000)
            logger.info("[千川] 已点击「立刻开始该时间段对账」")
        except Exception as e:
            logger.warning(f"[千川] 点击对账按钮失败: {e}")
            return False
        time.sleep(4)  # 等表格加载
        return True
    except Exception as e:
        logger.warning(f"[千川] 设置查询时间失败: {e}")
        return False


def collect_qianchuan_bill(auth_file, shop, start_date, end_date, headless=False, attach_port=0):
    """
    采集千川流水对账数据（2026-08-08 按真实路径实现）

    Args:
        auth_file: 登录态文件路径
        shop: 店铺配置 dict（含 name）
        start_date / end_date: 查询时间 YYYY-MM-DD（在页面「查询时间」处设置）
        headless: 是否无头

    Returns:
        dict: {
            "qc_account_name": 千川账户名,
            "qc_account_id": 千川账户ID(aavid),
            "transactions": [{动态列...}, ...],
            "empty_flow": bool,
        }
    """
    shop_name = shop.get("name", "未知店铺")
    logger.info(f"[{shop_name}] 开始采集千川流水对账 {start_date} ~ {end_date}")

    p, browser, context, page = create_browser_context(auth_file, headless=headless, attach_port=attach_port)

    result = {
        "qc_account_name": "",
        "qc_account_id": "",
        "transactions": [],
        "empty_flow": False,
        "error": "",  # 流程失败标记（非空=查询未成功，不能判"无数据"）
    }
    try:
        # ① 进抖店后台 → 切到目标店铺
        if attach_port > 0:
            # 2026-08-11 修复：attach 模式若当前页非抖店(fxg)（如千川页），
            #   先导航回抖店工作台再切店（switch_shop 依赖抖店头像/切换组织，千川页无此元素）
            cur = page.url
            if "fxg.jinritemai.com" not in cur:
                logger.info(f"[{shop_name}] attach 模式：当前页非抖店（{cur[:50]}），先回抖店")
                try:
                    page.goto("https://fxg.jinritemai.com/ffa/mshop/homepage/index",
                              wait_until="domcontentloaded", timeout=20000)
                except Exception as e:
                    logger.warning(f"[{shop_name}] 回抖店失败（{type(e).__name__}），尝试继续")
            else:
                logger.info(f"[{shop_name}] attach 模式：已在抖店页（复用）")
        else:
            page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                      wait_until="domcontentloaded", timeout=45000)
        time.sleep(3)
        # 等待页面数据就绪再切店（与 fund_bill/tax_report 一致，2026-08-09 审查补丁三）
        from .shop_manager import wait_doudian_ready
        try:
            wait_doudian_ready(page)
        except Exception:
            pass
        from .shop_manager import switch_shop, goto_qianchuan
        try:
            switch_shop(page, shop)
        except Exception as e:
            logger.warning(f"[{shop_name}] 切换目标店铺失败: {e}")

        # ② 跳转千川（顶部巨量千川→新标签页，URL 带 aavid）
        qc_page = goto_qianchuan(page)
        if not qc_page:
            logger.warning(f"[{shop_name}] 无千川入口（该账号可能无千川投放权限）")
            result["empty_flow"] = True
            return result
        time.sleep(5)
        result["qc_account_id"] = _extract_aavid(qc_page.url)
        result["qc_account_name"] = _get_qc_account_name(qc_page)
        logger.info(f"[{shop_name}] 千川账户: {result['qc_account_name']} ID={result['qc_account_id']}")

        # ②.5 方案2主路径（2026-08-12 用户决策）：官方下载 API 直调（页面内 fetch）
        #   → 全量官方数据；成功则直接返回（跳过页面点击操作，省时且少风控操作）
        #   失败回退页面解析（下方 ③④⑤ 流程）
        if result["qc_account_id"]:
            try:
                api_records = _download_by_official_api(
                    qc_page, result["qc_account_id"], start_date, end_date)
                # 空数据判定：以"明细行"为准（官方文件含「总计」行，无流水时仅剩表头+总计）
                first_key = list(api_records[0].keys())[0] if api_records else ""
                detail_count = sum(
                    1 for r in api_records if str(r.get(first_key, "")).strip() != "总计")
                if detail_count > 0:
                    result["transactions"] = api_records
                    result["source"] = "official_api"
                    result["bound_shop"] = shop_name
                    result["shop_id"] = str(shop.get("shop_id", "") or "")
                    result["account_name"] = shop_name
                    result["empty_flow"] = False
                    result["error"] = ""
                    logger.info(f"[{shop_name}] 官方 API 全量数据 {detail_count} 行明细（方案2 主路径完成）")
                    try:
                        qc_page.screenshot(path=f"output/screenshots/{shop_name}_qc_bill.png")
                    except Exception:
                        pass
                    return result
                # API 返回空（仅表头/总计，无明细行）：视为真无数据，直接返回空标记
                result["empty_flow"] = True
                result["bound_shop"] = shop_name
                result["shop_id"] = str(shop.get("shop_id", "") or "")
                result["account_name"] = shop_name
                logger.warning(f"[{shop_name}] 官方 API 无明细行（{start_date}~{end_date} 无流水）")
                return result
            except Exception as e:
                logger.warning(f"[{shop_name}] 官方 API 下载失败，回退页面解析: {type(e).__name__}: {e}")

        # ③ 顶部「财务」（先清弹窗再点；失败再清一次重试）
        # 2026-08-11 修复：data-e2e 选择器已失效（千川改版），且 text=财务 可能命中隐藏元素
        #   → 优先 JS 点击【可见】的「财务」导航（不触发 hover、不被弹窗拦截）
        # 2026-08-12 修复：部分千川账号（如"联盟合作"类型）的 home 页【没有】「财务」导航
        #   → 此时直接 goto finance URL（finance 页含 iframe+流水对账，结构完整）
        _remove_qc_modal(qc_page)
        fin_clicked = False
        try:
            fin_clicked = qc_page.evaluate("""() => {
                const els = [...document.querySelectorAll('div, span, a, li, p')]
                    .filter(e => (e.innerText || '').trim() === '财务');
                for (const el of els) {
                    const r = el.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0) { el.click(); return true; }
                }
                return false;
            }""")
            if fin_clicked:
                logger.info("[千川] 已点击顶部「财务」（JS 可见元素）")
        except Exception:
            pass
        if not fin_clicked:
            # 2026-08-12 修复：home 页无「财务」导航（联盟合作等账号类型）→ 直接 goto finance
            try:
                aavid = _extract_aavid(qc_page.url)
                fin_url = "https://qianchuan.jinritemai.com/finance"
                if aavid:
                    fin_url += f"?aavid={aavid}"
                logger.info(f"[千川] home 页无「财务」导航，直接 goto finance: {fin_url[:60]}")
                qc_page.goto(fin_url, wait_until="domcontentloaded", timeout=20000)
                time.sleep(5)
                # 确认进入 finance（出现财务结构）
                has_fin = qc_page.evaluate("""() => {
                    const els = [...document.querySelectorAll('div, span, a, li, p')]
                        .filter(e => (e.innerText || '').trim() === '财务');
                    return els.some(e => e.getBoundingClientRect().width > 0);
                }""")
                if has_fin:
                    fin_clicked = True
                    logger.info("[千川] 已通过直接导航进入 finance 页")
            except Exception as e:
                logger.warning(f"[千川] 直接导航 finance 失败: {type(e).__name__}")
        if not fin_clicked:
            try:
                qc_page.locator(QIANCHUAN_FINANCE_NAV).first.click(timeout=8000)
                logger.info("[千川] 已点击顶部「财务」（data-e2e）")
            except Exception:
                # 弹窗可能此时才弹出 → 移除后重试一次
                _remove_qc_modal(qc_page)
                try:
                    qc_page.locator(QIANCHUAN_FINANCE_NAV).first.click(timeout=8000)
                    logger.info("[千川] 清理弹窗后已点击「财务」")
                except Exception:
                    try:
                        qc_page.locator("text=财务").first.click(timeout=8000)
                        logger.info("[千川] 已通过文本兜底点击「财务」")
                    except Exception as e:
                        result["error"] = f"点击顶部财务失败: {e}"
        time.sleep(5)

        # ④ 左侧「流水对账」（主体在 iframe 内）
        # 2026-08-11 修复：财务页会连续触发多个弹窗/tooltip（tippy、coobee-modal 等），
        #   拦截「流水对账」点击 → 卡在财务默认页。用「清理弹窗+点击」循环重试。
        _remove_qc_modal(qc_page)
        time.sleep(1)
        frame = _get_finance_frame(qc_page)
        if not frame:
            # 顶层兜底点击（若未用 iframe）
            try:
                qc_page.locator("text=流水对账").first.click(timeout=6000)
            except Exception:
                logger.warning("[千川] 未找到流水对账入口/iframe")
        else:
            clicked = False
            for attempt in range(4):
                try:
                    # 2026-08-11 修复：优先 JS 直接点击（Playwright 原生点击会 hover
                    #   左侧菜单 → 触发 tippy/coobee 弹窗拦截点击 → 卡在财务默认页）
                    clicked = frame.evaluate("""() => {
                        const els = [...document.querySelectorAll('span, div, a, li')]
                            .filter(e => (e.innerText || '').trim() === '流水对账');
                        if (!els.length) return false;
                        let el = els[0];
                        for (let i = 0; i < 3 && el; i++) {
                            if (el.tagName === 'A' || el.tagName === 'LI') break;
                            el = el.parentElement;
                        }
                        el.click();
                        return true;
                    }""")
                    if clicked:
                        logger.info("[千川] 已点击左侧「流水对账」（JS）")
                    else:
                        frame.locator("text=流水对账").first.click(timeout=5000)
                        clicked = True
                        logger.info("[千川] 已点击左侧「流水对账」（选择器兜底）")
                    break
                except Exception as e:
                    logger.warning(f"[千川] 第{attempt+1}次点击流水对账失败（{type(e).__name__}），清理弹窗后重试")
                    _remove_qc_modal(qc_page)  # 同时清顶层 tippy/coobee
                    try:
                        # 也清 iframe 内弹窗
                        frame.evaluate("""() => {
                            document.querySelectorAll('[class*="modal-wrap"], [class*="modal"], [data-tippy-root]').forEach(el => {
                                const r = el.getBoundingClientRect();
                                if (r.width > 0 && r.height > 0) el.remove();
                            });
                        }""")
                    except Exception:
                        pass
                    time.sleep(1.5)
            if not clicked:
                logger.warning("[千川] 多次清理后仍无法点击流水对账（页面结构可能变化）")
        time.sleep(5)

        # ⑤ 设置查询时间（页面「查询时间」处）→ 点对账 → 读表格
        frame2 = _get_finance_frame(qc_page)
        if frame2:
            qc_ok = _set_query_time_and_reconcile(frame2, start_date, end_date)
            if not qc_ok:
                result["error"] = "设置查询时间/对账失败"
            result["transactions"] = _parse_table(frame2)
            result["source"] = "page_parse"  # 兜底路径标记（官方 API 失败时）
        else:
            logger.warning("[千川] 未定位流水对账 iframe，无法读取表格")
            result["error"] = "未定位流水对账页面"

        # 2026-08-12 修复：返回绑定店铺名/店铺ID（exporter 依赖此命名，
        #   否则文件名出现「未知店铺」）
        result["bound_shop"] = shop_name
        result["shop_id"] = str(shop.get("shop_id", "") or "")
        result["account_name"] = shop_name

        # empty_flow 仅当流程成功时才成立（审查补丁一：失败不伪装成"无数据"）
        result["empty_flow"] = (not result["error"]) and len(result.get("transactions", [])) == 0
        if result["empty_flow"]:
            logger.warning(f"[{shop_name}] {start_date}~{end_date} 内无流水（empty_flow=True）")
        elif result["error"]:
            logger.warning(f"[{shop_name}] 千川采集流程失败: {result['error']}")
        try:
            qc_page.screenshot(path=f"output/screenshots/{shop_name}_qc_bill.png")
        except Exception:
            pass

    except Exception as e:
        logger.error(f"[{shop_name}] 千川流水对账采集失败: {e}")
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

    logger.info(f"[{shop_name}] 千川流水对账采集完成")
    return result
