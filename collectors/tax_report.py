# collectors/tax_report.py
# 任务2：抖商资金模块 - 涉税信息报送数据采集（季度制，2026-08-08 改版）
# 数据源：抖店后台 → 左侧导航「账单管理」→ 新界面顶部「涉税信息报送数据」
#
# 2026-08-08 实测（真实页面）：
#   - 涉税按【季度】报送：页面为 第一季度(1-3月)~第四季度(10-12月) 标签，
#     URL 参数 date_type=quarter&tax_time=2026Q2；每季度首月 5 号生成上季度数据
#   - 因此采集逻辑从「日期范围」改为「季度映射」：由 start_date 所在月份自动换算季度，
#     进入涉税页后点击对应季度标签，再读「数据明细」表格
#   - 表格列：真实列名以页面为准（动态表头解析，不预设列名）
#
# 返回：list[dict]，每行一个记录（含日期/月份等动态列）

import logging
import time

from .base import create_browser_context
from .bill_nav import navigate_to_bill_page, TAX_REPORT_TAB_TXT

logger = logging.getLogger(__name__)

# 季度标签文本（真实 DOM 确认 2026-08-08 22:12：全角括号「第一季度（1-3月）」）
QUARTER_LABELS = {
    1: "第一季度（1-3月）",
    2: "第二季度（4-6月）",
    3: "第三季度（7-9月）",
    4: "第四季度（10-12月）",
}
# 兼容变体（防止页面括号样式变化：全角/半角/无括号）
QUARTER_LABEL_KEYWORDS = {
    1: ["第一季度", "第1季度"],
    2: ["第二季度", "第2季度"],
    3: ["第三季度", "第3季度"],
    4: ["第四季度", "第4季度"],
}


def date_to_quarter(date_str):
    """由日期 YYYY-MM-DD 换算季度，返回 (年份, 季度号) 如 (2026, 2)"""
    try:
        year = int(date_str[:4])
        month = int(date_str[5:7])
        quarter = (month - 1) // 3 + 1
        return year, quarter
    except Exception:
        return None, None


def date_range_to_quarters(start_date, end_date):
    """
    日期范围 → 覆盖的全部季度列表（用户需求 2026-08-10：多季度分批导出）
    如 2026-01-15 ~ 2026-06-20 → ['2026Q1', '2026Q2']；同年内跨 3 季度也正确
    2026-08-10 修复：非法日期（月份 00/13、非 YYYY-MM-DD 格式）→ 返回 []，
      不再产出 2026Q0/2026Q5 等非法季度号
    Returns:
        list[str]: ['2026Q1', ...]；解析失败返回 []
    """
    import datetime
    def _q(y, m):
        return f"{y}Q{(m - 1) // 3 + 1}"
    # 严格校验日期合法性（datetime 解析失败 → 非法输入）
    try:
        ds = datetime.date.fromisoformat(start_date)
        de = datetime.date.fromisoformat(end_date)
    except Exception:
        return []
    if ds > de:
        return []
    out = []
    y, m = ds.year, ds.month
    ye, me = de.year, de.month
    while (y, m) <= (ye, me):
        q = _q(y, m)
        if not out or out[-1] != q:
            out.append(q)
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


def date_range_to_months(start_date, end_date):
    """
    日期范围 → 覆盖的全部月份列表（2026-08-10 新增：月度视图采集）
    如 2026-04-01 ~ 2026-06-30 → ['202604','202605','202606']；跨年正确
    Returns:
        list[str]: ['202604', ...]；解析失败返回 []
    """
    import datetime
    try:
        ds = datetime.date.fromisoformat(start_date)
        de = datetime.date.fromisoformat(end_date)
    except Exception:
        return []
    if ds > de:
        return []
    out = []
    y, m = ds.year, ds.month
    while (y, m) <= (de.year, de.month):
        out.append(f"{y}{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out



def _fetch_tax_subjects(page):
    """
    主体校验（2026-08-12 用户需求）：查询该店铺的涉税报送主体列表。

    接口：POST /bill_center/domestic/shop/query_item（与资金账单同源，同接口）
      body: {"query_type": "TAX_SUBJECT", "size": 100}
    必须在抖店(fxg.jinritemai.com)页面上下文执行（自动携带登录态）。
    用途：涉税空数据时区分「该店无涉税主体（无需报送）」与「有主体但季度无数据」，
          避免用户自行开网页核对。

    Returns:
        list[str]: 主体名称列表（如 ["泉州探彩贸易有限公司", ...]）；
                   接口失败/异常返回 []（调用方不因校验失败而改变主流程）
    """
    try:
        res = page.evaluate("""() => fetch('/bill_center/domestic/shop/query_item', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({query_type: 'TAX_SUBJECT', size: 100})
        }).then(r => r.json()).then(d => (d.data || []).map(s => {
            try { return JSON.parse(s); } catch(e) { return s; }
        }))""")
        subjects = []
        for s in (res or []):
            if isinstance(s, dict) and s.get("subject_name"):
                subjects.append(s["subject_name"])
        logger.info(f"[涉税] 主体校验：该店铺涉税报送主体 {len(subjects)} 个 {subjects[:3]}")
        return subjects
    except Exception as e:
        logger.warning(f"[涉税] 主体校验接口失败（不影响主流程）: {type(e).__name__}: {e}")
        return []


def _click_quarter_cascader(page, year, quarter):
    """
    兜底：通过 auxo-cascader 级联下拉选择季度（真机实测 2026-08-08）
    结构：点击 .auxo-cascader-selection__choice__content 打开面板 →
          面板两级菜单（.auxo-cascader-menu）：年份列「2025年/2026年」→ 季度列「第N季度(月-月)」
    """
    import time as _t
    page.evaluate("""() => {
        const c = document.querySelector('.auxo-cascader-selection__choice__content');
        if (c) c.click();
    }""")
    _t.sleep(1.5)
    ok = page.evaluate("""([year, quarter]) => {
        const menus = [...document.querySelectorAll('.auxo-cascader-menu')];
        if (!menus.length) return false;
        // 年份列：点「YYYY年」
        const yOpt = [...menus[0].querySelectorAll('*')].find(e =>
            e.childElementCount === 0 && (e.innerText||'').trim() === `${year}年`);
        if (yOpt) yOpt.click();
        _t_sleep = null;  // noop
        // 季度列：点「第N季度」开头
        const qMenu = menus.length > 1 ? menus[menus.length - 1] : menus[0];
        const qOpt = [...qMenu.querySelectorAll('*')].find(e =>
            e.childElementCount === 0 && /第\\d+季度/.test((e.innerText||'').trim())
            && (e.innerText||'').trim().startsWith(`第${quarter}季度`));
        if (qOpt) qOpt.click();
        return !!(yOpt && qOpt);
    }""", [year, quarter])
    _t.sleep(1)
    try:
        page.evaluate("() => { document.body.click(); }")  # 关闭面板触发查询
    except Exception:
        pass
    return bool(ok)


def _wait_table_ready(page, timeout=20):
    """
    等待涉税数据表格就绪（2026-08-10 新增，真机 DOM 诊断后）
    背景：SPA 中 URL 就绪 ≠ 数据就绪；固定 sleep 可能解析到测量行/空表。
    策略：轮询 tbody 出现 level-0 数据行（auxo-table-row-level-0），
          排除测量行（auxo-table-measure-row）；检测到空数据占位行
          （auxo-table-placeholder，真机实测：无数据季度显示占位行）→ 立即返回 False，
          避免白等超时。超时返回 False（由调用方决定是否继续）。
    """
    import time as _t
    deadline = _t.time() + timeout
    first_wait = True
    while _t.time() < deadline:
        try:
            n = page.evaluate("""() => {
                const rows = [...document.querySelectorAll('table tbody tr')];
                const dataRows = rows.filter(r =>
                    String(r.className).includes('level-0') &&
                    !String(r.className).includes('measure')).length;
                const placeholder = rows.some(r =>
                    String(r.className).includes('placeholder'));
                return {data: dataRows, placeholder: placeholder};
            }""")
            if n.get("data") and n["data"] > 0:
                return True
            if n.get("placeholder"):
                logger.info("[涉税] 表格已渲染但为空数据（占位行），无需等待")
                return False
        except Exception:
            pass
        if first_wait:
            _t.sleep(2)   # 首等 2s（页面刚 goto，给首帧渲染时间）
            first_wait = False
        else:
            _t.sleep(1)
    logger.warning("[涉税] 等待表格数据行超时（20s），可能季度无数据或页面结构变化")
    return False


def _parse_table(page):
    """
    动态解析涉税表格（auxo-table 结构，2026-08-10 真机 DOM 修复）

    真机诊断（9222 受控浏览器，Q2 季度视图）：
      - 表头：跨行二级表头，12 列 —— 展开图标列 + 报送数据时间 + 收入净额合计
        + 销售货物取得的收入(colspan=3) + 销售服务取得的收入(colspan=3)
        + 支付给平台的佣金/服务费总额 + 交易订单笔数(笔) + 操作
        第二行：销售货物/销售服务 各 收入总额/退款总额/收入净额 子列
      - tbody 行：行0=auxo-table-measure-row（测量行，无数据）；
        行1=auxo-table-row-level-0（真实数据行）；
        行2=auxo-table-row-level-1（展开明细行，内含「结算明细/去核对」嵌套卡片，
        之前被误当数据行导出 → 跨区误抓的根因）

    修复：①表头按 colspan/rowspan 展开为扁平列（主列-子列）；②数据行仅取
    level-0（跳过测量行/展开明细行）；③空表头列（展开图标列）剔除，列对齐。

    Returns:
        list[dict]: [{表头: 单元格值, ...}, ...]
    """
    try:
        data = page.evaluate("""() => {
            const t = document.querySelector('table');
            if (!t) return {error: 'no table'};
            // ===== 1) 表头：展开跨行/跨列 =====
            let headerGrid = [];
            const thead = t.querySelector('thead');
            if (thead) {
                const trs = [...thead.querySelectorAll('tr')];
                const first = trs[0] ? [...trs[0].querySelectorAll('th, td')] : [];
                const cols = first.map(c => ({
                    name: (c.innerText || '').trim(),
                    colspan: c.colSpan || 1,
                    rowspan: c.rowSpan || 1,
                }));
                const subNames = [];
                if (trs[1]) {
                    for (const c of trs[1].querySelectorAll('th, td')) {
                        subNames.push((c.innerText || '').trim());
                    }
                }
                let si = 0;
                for (const col of cols) {
                    if (col.colspan > 1 && subNames.length >= si + col.colspan) {
                        for (let k = 0; k < col.colspan; k++) {
                            headerGrid.push(col.name + '-' + subNames[si + k]);
                        }
                        si += col.colspan;
                    } else {
                        headerGrid.push(col.name);
                    }
                }
            }
            if (!headerGrid.length) {
                const r0 = t.querySelector('tr');
                headerGrid = r0 ? [...r0.querySelectorAll('th, td')].map(c => (c.innerText || '').trim()).filter(Boolean) : [];
            }
            // 剔除空表头列（展开图标列），记录其索引以便数据对齐时跳过
            const skipIdx = [];
            const headers = [];
            headerGrid.forEach((h, i) => {
                if (h) { headers.push(h); } else { skipIdx.push(i); }
            });
            // ===== 2) 数据行：仅 level-0（跳过测量行/展开明细行/占位行） =====
            // 2026-08-12 修复：平台表格库 auxo→aurora 改版后占位行仍被当数据行
            //   （真机：2026Q4 空季度导出「2026年4季度数据未到生成时间」占位行）
            //   → 增加占位行排除（class 含 placeholder / 文本含占位关键词）
            const PLACEHOLDER_TEXTS = ['未到生成时间', '暂无数据', '暂无', '无数据', '数据未到'];
            const rows = [...t.querySelectorAll('tbody tr')].filter(r =>
                !String(r.className).includes('measure') &&
                !String(r.className).includes('level-1') &&
                !String(r.className).includes('expand-row') &&
                !String(r.className).includes('placeholder'));
            const records = [];
            for (const r of rows) {
                const tds = [...r.querySelectorAll('td')];
                const texts = tds.map(td => (td.innerText || '').trim());
                // 占位文本行（如「2026年4季度数据未到生成时间」）→ 跳过
                if (texts.some(t => PLACEHOLDER_TEXTS.some(p => t.includes(p)))) continue;
                const rec = {};
                let hi = 0;
                for (let i = 0; i < texts.length && hi < headers.length; i++) {
                    if (skipIdx.includes(i)) continue;  // 跳过空表头列（展开图标）
                    rec[headers[hi]] = texts[i];
                    hi++;
                }
                if (Object.values(rec).some(v => v)) records.push(rec);
            }
            return {headers: headers, records: records};
        }""")
        if data.get("error"):
            logger.warning(f"[涉税] 表格解析失败: {data['error']}")
            return []
        headers = data.get("headers", [])
        records = data.get("records", [])
        logger.info(f"[涉税] 表格解析 {len(records)} 行，列: {headers}")
        return records
    except Exception as e:
        logger.warning(f"[涉税] 表格解析异常: {e}")
        return []


def collect_tax_report(auth_file, shop, start_date, end_date, headless=False, quarters=None, months=None, attach_port=0):
    """
    采集涉税信息报送数据（季度制；2026-08-10 支持一次会话采多季度）

    真实路径（用户确认 2026-08-07 + 实测 2026-08-08）：
      抖商 → 左侧导航「账单管理」→ 新界面顶部「涉税信息报送数据」
      → URL 参数驱动切换季度 → 读数据明细

    Args:
        auth_file: 登录态文件路径
        shop: 店铺配置 dict（含 name）
        start_date: 开始日期 YYYY-MM-DD（quarters 未传时用于换算季度，如 2026-04-01 → 2026Q2）
        end_date: 结束日期（保留兼容；quarters 未传时不直接用于涉税筛选）
        headless: 是否无头
        quarters: 可选，季度列表 ['2026Q1','2026Q2']（一次浏览器会话内逐个采集，
                  防风控：不逐季度开会话）。None = 单季度（由 start_date 换算）
        months: 可选，月份列表 ['202604','202605','202606']（月度视图，一次会话内
                  逐个 URL 驱动切换，YYYYMM 格式；与 quarters 互斥，months 优先）。
                  2026-08-10 实测：date_type=month&tax_time=202604 可直接切换月份，
                  无需操作多选级联面板（面板滚动/选择交互不可靠）

    Returns:
        dict: {
            "quarter": 单季度时 "2026Q2"（多季度时 ""）,
            "records": 单季度时该季度记录（多季度时 []）,
            "quarters": {"2026Q1": [记录...], "2026Q2": [...]},  # 全部季度结果
            "months": {"202604": [记录...], ...},  # months 参数传入时的月份结果
        }
    """
    shop_name = shop.get("name", "未知店铺")
    # 月度视图优先（2026-08-10 新增）：months 参数直接驱动 URL，跳过季度换算
    if months:
        valid_months = [m for m in months if len(m) == 6 and m.isdigit()]
        if not valid_months:
            logger.warning(f"[{shop_name}] 月份参数无效（{months}），使用默认季度")
            return {"quarter": "", "records": [], "quarters": {}, "months": {}}
        month_str = "、".join(valid_months)
        logger.info(f"[{shop_name}] 开始采集涉税信息报送数据（月度 {month_str}）")
        p, browser, context, page = create_browser_context(auth_file, headless=headless, attach_port=attach_port)
        result = {"quarter": "", "records": [], "quarters": {}, "months": {}}
        try:
            # ① 进入抖店后台（2026-08-18 修复：attach 模式复用已有页面不 goto——
            #    原月度分支无条件 goto 会撞 ERR_ABORTED（SPA 拦截整页导航），
            #    与季度分支（442行）的 attach 处理保持一致）
            if attach_port > 0:
                logger.info(f"[{shop_name}] attach 模式：复用当前页面（跳过 goto）")
            else:
                page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                          wait_until="domcontentloaded", timeout=45000)
                time.sleep(3)
            from .shop_manager import wait_doudian_ready
            try:
                wait_doudian_ready(page)
            except Exception:
                pass
            # ② 切换到目标店铺
            from .shop_manager import switch_shop
            try:
                switch_shop(page, shop)
            except Exception as e:
                logger.warning(f"[{shop_name}] 切换目标店铺失败: {e}")
            # ③ 导航到涉税页
            bill_page = navigate_to_bill_page(page, TAX_REPORT_TAB_TXT)
            # ④ 逐个月份：URL 参数驱动（date_type=month&tax_time=YYYYMM，实测最可靠）
            for m in valid_months:
                try:
                    tax_url = (f"https://fxg.jinritemai.com/ffa/fxg-bill/tax-bill"
                               f"?date_type=month&tax_time={m}")
                    bill_page.goto(tax_url, wait_until="domcontentloaded", timeout=30000)
                    _wait_table_ready(bill_page)
                    logger.info(f"[{shop_name}] 已切换到月份 {m}（URL 参数驱动）")
                except Exception as e:
                    logger.warning(f"[{shop_name}] URL 切换月份 {m} 失败: {e}")
                recs = _parse_table(bill_page)
                result["months"][m] = recs
                logger.info(f"[{shop_name}] 涉税 {m} 数据 {len(recs)} 条")
                try:
                    bill_page.screenshot(path=f"output/screenshots/{shop_name}_tax_{m}.png")
                except Exception:
                    pass
                time.sleep(2)  # 月份间小间隔
            # 主体校验（2026-08-13 调整：始终查询主体名，供税务登记表「主体信息」列填充）
            empty_ms = [m for m, recs in result["months"].items() if not recs]
            result["subjects"] = _fetch_tax_subjects(bill_page)
        except Exception as e:
            logger.error(f"[{shop_name}] 涉税信息（月度）采集失败: {e}")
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
        logger.info(f"[{shop_name}] 涉税信息（月度）采集完成（{len(valid_months)} 个月）")
        return result

    # ===== 季度视图（原逻辑） =====
    # 确定��度列表
    if quarters is None:
        year, quarter = date_to_quarter(start_date)
        quarters = [f"{year}Q{quarter}"] if year else []
    # 严格校验季度格式：YYYYQN（N=1-4）。2026-08-10 修复：
    # 之前只校验长度/数字，2026Q5/Q0/X1 均误放行 → 可能开浏览器采不存在的季度
    def _valid_quarter(q):
        return (len(q) == 6 and q[:4].isdigit() and q[4] == "Q"
                and q[5] in "1234")
    valid = [q for q in quarters if _valid_quarter(q)]
    if not valid:
        logger.warning(f"[{shop_name}] 季度参数无效（{start_date}~{end_date}，quarters={quarters}），使用默认季度")
        return {"quarter": "", "records": [], "quarters": {}}
    quarter_str = "、".join(valid)
    logger.info(f"[{shop_name}] 开始采集涉税信息报送数据（季度 {quarter_str}）")

    p, browser, context, page = create_browser_context(auth_file, headless=headless, attach_port=attach_port)

    result = {"quarter": valid[0] if len(valid) == 1 else "",
              "records": [], "quarters": {}}
    try:
        # ① 进入抖店后台（必须带后台路径）
        if attach_port > 0:
            # 2026-08-11 修复：attach 模式复用已有页面——不 goto（避免 ERR_ABORTED）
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

        # ③ 导航到账单管理 → 涉税信息报送数据（一次会话，多季度复用同一页面）
        bill_page = navigate_to_bill_page(page, TAX_REPORT_TAB_TXT)

        # ④ 逐个季度：URL 参数驱动切换 + 解析（真机验证 2026-08-08 22:14：
        #    goto ?date_type=quarter&tax_time=2026Q3 → 选择器与表格均切换，最可靠）
        for q in valid:
            y_num = int(q[:4])
            q_num = int(q[-1])
            switched = False
            try:
                tax_url = (f"https://fxg.jinritemai.com/ffa/fxg-bill/tax-bill"
                           f"?date_type=quarter&tax_time={q}")
                bill_page.goto(tax_url, wait_until="domcontentloaded", timeout=30000)
                # 2026-08-10 修复：SPA 渲染与导航不同步，固定 sleep(4) 可能在表格
                #   未就绪时解析（真机导出抓到测量行/空行）。改为等待数据行出现：
                #   轮询 tbody 出现 level-0 数据行，最长 20s（含 2s 首等）
                _wait_table_ready(bill_page)
                switched = True
                logger.info(f"[{shop_name}] 已切换到季度 {q}（URL 参数驱动）")
            except Exception as e:
                logger.warning(f"[{shop_name}] URL 切换季度 {q} 失败: {e}")
            if not switched:
                # 兜底：点击级联下拉选季度（年份列+季度列）
                try:
                    _click_quarter_cascader(bill_page, y_num, q_num)
                    _wait_table_ready(bill_page)
                except Exception as e:
                    logger.warning(f"[{shop_name}] 级联下拉选季度 {q} 失败（保持默认）: {e}")

            # ⑤ 动态解析数据明细表格（真实列名动态获取）
            recs = _parse_table(bill_page)
            result["quarters"][q] = recs
            logger.info(f"[{shop_name}] 涉税 {q} 数据 {len(recs)} 条")
            try:
                bill_page.screenshot(path=f"output/screenshots/{shop_name}_tax_{q}.png")
            except Exception:
                pass
            time.sleep(2)  # 季度间小间隔（同会话内保持节奏）

        # 主体校验（2026-08-13 调整：始终查询主体名，供税务登记表「主体信息」列填充）
        empty_qs = [q for q, recs in result["quarters"].items() if not recs]
        result["subjects"] = _fetch_tax_subjects(bill_page)

        # 单季度兼容字段（service 旧调用不变）
        if len(valid) == 1:
            result["quarter"] = valid[0]
            result["records"] = result["quarters"].get(valid[0], [])

    except Exception as e:
        logger.error(f"[{shop_name}] 涉税信息采集失败: {e}")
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

    logger.info(f"[{shop_name}] 涉税信息采集完成（{len(valid)} 个季度）")
    return result
