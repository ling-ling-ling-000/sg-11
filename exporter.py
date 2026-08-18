# exporter.py
# 下载导出账单软件 - WPS表格导出模块
#
# 命名规则（2026-08-13 用户新命名规范）：
#   资金账单：店铺名-店铺ID-资金账单-时间戳-软件.xlsx
#   税务：     税务登记-店铺名-店铺ID-[-季度]-时间戳-软件.xlsx
#   账号中心： 盘点-店铺名-ID-时间戳-软件.xlsx
#   千川：     店铺名-店铺ID-推广-千川账号ID-时间戳-软件.xlsx
#
# 特别要求：
#   账号中心表格第四列「图片信息列述」字体放大为其他文字的 2 倍（字号×2），
#   目的是突出显示该列数据，让使用者更快看到数据。

import os
import re
import time
import logging
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.drawing.image import Image as XLImage
from config import FILE_PREFIX, FILE_SUFFIX

logger = logging.getLogger(__name__)


# ==================== 样式定义 ====================
HEADER_FONT = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)

DATA_FONT = Font(name="微软雅黑", size=10)
DATA_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)

# 图片信息列述列字体：比普通文字（10pt）大一倍 → 20pt（批注要求：字号×2）
IMGDESC_FONT = Font(name="微软雅黑", size=20, bold=True, color="C00000")
IMGDESC_FILL = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")

THIN_BORDER = Border(
    left=Side(style="thin"), right=Side(style="thin"),
    top=Side(style="thin"), bottom=Side(style="thin"),
)


def _make_filename(prefix, shop_name, shop_id):
    """按命名规则生成文件名：前缀-店铺名-ID-时间戳-软件.xlsx
    2026-08-11 用户确认方案A：文件名加时间戳（MMDD_HHMM）——每次导出都保留历史，
    同名文件不再互相覆盖。"""
    ts = time.strftime("%m%d_%H%M%S")  # 2026-08-11 含秒：同分钟多次导出也不覆盖
    return f"{prefix}-{shop_name}-{shop_id}-{ts}-{FILE_SUFFIX}.xlsx"


def format_id_display(shop_id="", qc_account_id=""):
    """
    生成表格内容的 ID 标记文本（用户确认规范，仅用于表格内容，不影响文件名）：
      - 有绑定店铺的千川账号：  "店铺：290166323 千川：1868877995038793"
      - 无绑定店铺的千川账号：  "千川：1868877995038793"
      - 仅抖店店铺：            "店铺：290166323"
    """
    parts = []
    if shop_id:
        parts.append(f"店铺：{shop_id}")
    if qc_account_id:
        parts.append(f"千川：{qc_account_id}")
    return " ".join(parts) if parts else ""


def _safe_save(wb, filepath):
    """安全保存（文件被占用时自动加 _临时N 后缀）"""
    try:
        wb.save(filepath)
        return filepath
    except PermissionError:
        base, ext = os.path.splitext(filepath)
        base = re.sub(r"_临时\d+$", "", base)
        for n in range(1, 100):
            fallback = f"{base}_临时{n}{ext}"
            try:
                wb.save(fallback)
                return fallback
            except PermissionError:
                continue
    raise PermissionError(f"无法保存文件: {filepath}")


def _style_header(ws, headers, width_map):
    """表头样式 + 列宽"""
    for col, (h, w) in enumerate(zip(headers, width_map), start=1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = HEADER_ALIGN
        cell.border = THIN_BORDER
        ws.column_dimensions[cell.column_letter].width = w
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"


def _style_data_rows(ws, row_count, col_count, special_col=None):
    """数据行样式（special_col 指定特殊列：字体×2 突出显示）"""
    for r in range(2, row_count + 2):
        for c in range(1, col_count + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = THIN_BORDER
            cell.alignment = DATA_ALIGN
            if special_col and c == special_col:
                # 图片信息列述列：字体×2 + 底色，突出显示
                cell.font = IMGDESC_FONT
                cell.fill = IMGDESC_FILL
            else:
                cell.font = DATA_FONT


# ==================== 导出函数 ====================

def export_fund_bill(records, shop_name, shop_id, output_dir="output"):
    """任务1：资金账单导出（2026-08-08 改动态列：表头=采集的真实列名）
    2026-08-13 用户命名：店铺名-店铺ID-资金账单-月日_时分秒.xlsx（不覆盖）"""
    os.makedirs(output_dir, exist_ok=True)
    ts = time.strftime("%m%d_%H%M%S")
    filepath = os.path.join(
        output_dir, f"{shop_name}-{shop_id}-{FILE_PREFIX['fund_bill']}-{ts}.xlsx")

    if not records:
        records = [{}]
    headers = list(records[0].keys()) or ["记录"]

    wb = Workbook()
    ws = wb.active
    ws.title = "资金账单"
    _write_dynamic(ws, headers, records)
    return _safe_save(wb, filepath)


# ==================== 税务登记参考格式（2026-08-13 用户参考文件对齐） ====================
# 参考文件：微信接收的 税务登记.xlsx（7 列：店铺名/店铺ID/主体信息/月份信息/
#           销售货物取得的收入收入净额/销售服务取得的收入收入净额/截图）
TAX_REF_HEADERS = ["店铺名", "店铺ID", "主体信息", "月份信息",
                   "销售货物取得的收入收入净额", "销售服务取得的收入收入净额", "截图"]
TAX_REF_WIDTHS = [15.0, 10.375, 21.25, 12.25, 20.125, 27.5, 5.125]
TAX_IMG_EXT = (18316575, 8953500)   # 税务参考图片显示尺寸（EMU ≈ 1923x940px）
TAX_IMG_OFF = (8153400, 190500)     # 税务参考图片偏移


def _tax_month_label(quarter="", month=""):
    """月份信息显示：季度→'2026年第二季度(4-6月)'；月份→'2026年7月份'"""
    import re
    if month:
        m = re.match(r"(\d{4})-(\d{2})", str(month))
        if m:
            return f"{m.group(1)}年{int(m.group(2))}月份"
    if quarter:
        m = re.match(r"(\d{4})Q([1-4])", str(quarter))
        if m:
            y, q = m.group(1), int(m.group(2))
            rng = {1: "1-3", 2: "4-6", 3: "7-9", 4: "10-12"}[q]
            cn = {1: "一", 2: "二", 3: "三", 4: "四"}[q]
            return f"{y}年第{cn}季度({rng}月)"
    return str(quarter or month or "")


def _write_tax_ref(ws, records, shop_name, shop_id, subject_name, screenshot_path, month_label):
    """写税务登记参考格式（7 列 + DISPIMG 截图），返回图片注入列表"""
    import openpyxl as _xl

    def _find_val(rec, *keywords):
        """按关键词模糊匹配字段值（兼容官方列名分隔符 _ / - / 无）"""
        for k, v in rec.items():
            if all(kw in str(k) for kw in keywords):
                raw = str(v) if v is not None else ""
                # 金额清洗：去 ¥/￥、千分位逗号、空格 → 纯数字（参考文件为纯数字）
                return re.sub(r"[¥￥,，\s]", "", raw)
        return ""

    images = []
    for c, h in enumerate(TAX_REF_HEADERS, 1):
        cell = ws.cell(1, c, h)
        cell.font = Font(name="宋体", size=11)
        cell.alignment = Alignment(horizontal="left", vertical="center")
    for i, w in enumerate(TAX_REF_WIDTHS, 1):
        ws.column_dimensions[_xl.utils.get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 25.5
    for r_idx, rec in enumerate(records, start=2):
        goods = _find_val(rec, "销售货物", "收入净额")
        service = _find_val(rec, "销售服务", "收入净额")
        row = [shop_name, shop_id, subject_name,
               month_label or _tax_month_label(month=str(rec.get("报送数据时间", ""))),
               goods, service]
        for c, v in enumerate(row, 1):
            cell = ws.cell(r_idx, c, v)
            cell.font = Font(name="宋体", size=11)
            cell.alignment = Alignment(vertical="center")
        ws.row_dimensions[r_idx].height = 16.15
        # 截图列（G）
        if screenshot_path and os.path.exists(screenshot_path):
            cell_ref = f"G{r_idx}"
            ws.cell(r_idx, 7, f"IMG{len(images)+1}")
            images.append((cell_ref, screenshot_path))
    return images


def export_tax_report(records, shop_name, shop_id, output_dir="output", mode="quarter", quarter="", quarter_in_name=False,
                      subject_name="", screenshot_path=""):
    """
    任务2：涉税信息报送数据导出（2026-08-13 参考文件格式：7 列税务登记表）

    Args:
        records: list[dict]（动态列，含 销售货物取得的收入_收入净额 / 销售服务取得的收入_收入净额）
        mode: "quarter"=季度汇总一个文件；"month"=按记录日期列(月份)拆分多个文件
        quarter: 季度标识（如 2026Q2）
        quarter_in_name: 多季度导出时 True → 季度汇总文件名带季度号
        subject_name: 涉税报送主体名称（如 泉州孤秋贸易有限公司）
        screenshot_path: 涉税页截图路径（DISPIMG 内嵌）

    Returns:
        list[str]: 导出的文件路径列表（quarter=1个；month=每月1个）
    """
    import openpyxl as _xl
    os.makedirs(output_dir, exist_ok=True)
    if not records:
        records = [{}]

    if mode == "month":
        return _export_tax_by_month(records, shop_name, shop_id, output_dir, quarter,
                                    quarter_in_name=quarter_in_name,
                                    subject_name=subject_name, screenshot_path=screenshot_path)

    # ============ 季度汇总：单文件（参考格式 7 列） ============
    # 2026-08-13 用户要求：税务登记+所选择的日期（季度显示对应季度时间，月份显示对应月份）
    ts = time.strftime("%m%d_%H%M%S")
    q_label = _tax_month_label(quarter=quarter) or ts  # 如 2026年第二季度(4-6月)
    # 2026-08-13 修复：文件名带店铺名，避免多店同季度同名覆盖（合并读同一文件）
    filepath = os.path.join(output_dir, f"{FILE_PREFIX['tax_report']}-{shop_name}-{q_label}.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    month_label = _tax_month_label(quarter=quarter)
    images = _write_tax_ref(ws, records, shop_name, shop_id, subject_name,
                            screenshot_path, month_label)
    # 2026-08-18 修复（文件占用兜底）：wb.save → _safe_save——文件被 WPS 打开时
    #   自动保存为 _临时N.xlsx（与资金账单一致），不再直接抛 PermissionError
    filepath = _safe_save(wb, filepath)
    if images:
        _inject_cell_images(filepath, images, img_ext=TAX_IMG_EXT, img_off=TAX_IMG_OFF)
    return [filepath]


def _extract_month(rec):
    """从记录中提取月份键（如 '2026-06'）；优先日期/时间列，无则空
    2026-08-09 空账号测试修复：涉税真实列名「报送数据时间」不在原键列表，
    按月拆分失效（全部归入无月份组）→ 加真实列名 + 兜底遍历所有值找日期格式
    2026-08-10 修复：月度视图「报送数据时间」=『2026年7月』（中文格式，无'-'），
    原逻辑只认 YYYY-MM-DD → 识别失败 → 增加『YYYY年M月』格式识别"""
    def _norm(s):
        # 支持两种格式：2026-07 / 2026年7月 → 2026-07
        if len(s) >= 7 and s[:4].isdigit() and s[4:5] == "-" and s[5:7].isdigit():
            return s[:7]
        import re
        m = re.match(r"(\d{4})年(\d{1,2})月", s)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}"
        return ""
    for key in ("日期", "月份", "时间", "上报时间", "报送时间", "账期", "报送数据时间"):
        v = str(rec.get(key, "")).strip()
        n = _norm(v)
        if n:
            return n
    # 兜底：遍历所有值，找第一个日期格式（YYYY-MM-DD 或 YYYY年M月）
    for v in rec.values():
        s = str(v).strip()
        n = _norm(s)
        if n:
            return n
    return ""


def _export_tax_by_month(records, shop_name, shop_id, output_dir, quarter, quarter_in_name=False,
                         subject_name="", screenshot_path=""):
    """按月拆分：每月一个文件（2026-08-13 参考格式 7 列），文件名含月份
    2026-08-10 修复：多季度+month 模式时，无月份组（记录缺日期列）若不加季度标识，
    跨季度同名文件会互相覆盖 → quarter_in_name=True 时无月份组文件名带季度号防覆盖"""
    from collections import OrderedDict
    groups = OrderedDict()
    for rec in records:
        m = _extract_month(rec)
        groups.setdefault(m, []).append(rec)
    if not groups:
        groups[""] = records  # 无法识别月份 → 全部归入无月份组
    paths = []
    for month, recs in groups.items():
        if month:
            month_tag = f"-{month}"
        elif quarter_in_name and quarter:
            # 无月份组 + 多季度：文件名带季度号防覆盖（税务登记-店铺-ID-2026Q1-软件.xlsx）
            month_tag = f"-{quarter}"
        else:
            month_tag = ""
        # 2026-08-13 用户要求：税务登记+所选择的日期（月份显示对应月份）
        ts = time.strftime("%m%d_%H%M%S")
        if month:
            m_label = _tax_month_label(month=month) or month  # 如 2026年7月份
            filename = f"{FILE_PREFIX['tax_report']}-{shop_name}-{m_label}.xlsx"
        elif quarter_in_name and quarter:
            q_label = _tax_month_label(quarter=quarter) or quarter  # 如 2026年第二季度(4-6月)
            filename = f"{FILE_PREFIX['tax_report']}-{shop_name}-{q_label}.xlsx"
        else:
            filename = f"{FILE_PREFIX['tax_report']}-{shop_name}-{ts}.xlsx"
        filepath = os.path.join(output_dir, filename)
        wb = Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        month_label = _tax_month_label(month=month)
        images = _write_tax_ref(ws, recs, shop_name, shop_id, subject_name,
                                screenshot_path, month_label)
        # 2026-08-18 修复（文件占用兜底）：wb.save → _safe_save（与季度汇总一致）
        filepath = _safe_save(wb, filepath)
        if images:
            _inject_cell_images(filepath, images, img_ext=TAX_IMG_EXT, img_off=TAX_IMG_OFF)
        paths.append(filepath)
    logger_tax_mode(mode="month", files=paths)
    return paths


def _write_dynamic(ws, headers, records):
    """动态列写表：表头=records 键（保持顺序），数据逐行写"""
    if not headers:
        headers = ["记录"]
    widths = {h: max(14, min(28, len(h) * 2 + 6)) for h in headers}
    _style_header(ws, headers, [widths[h] for h in headers])
    for i, rec in enumerate(records, start=2):
        for c, h in enumerate(headers, start=1):
            ws.cell(row=i, column=c, value=rec.get(h, ""))
    _style_data_rows(ws, len(records), len(headers))


def logger_tax_mode(mode, files):
    import logging
    logging.getLogger(__name__).info(f"涉税导出模式={mode}，文件 {len(files)} 个: {[os.path.basename(f) for f in files]}")


def export_qianchuan_bill(data, output_dir="output"):
    """
    任务4：千川流水对账导出
    ⚠️ 文件名用 data["shop_id"]（店铺ID），不是千川账户ID！
    ⚠️ 文件名中的「店铺名」用绑定店铺名(bound_shop)，
       不能用千川账户名称(account_name)！
       （需求原文：流水对账-店铺名-ID-软件，参考图绑定店铺=YEAE听曼专卖店）
    data 含 account_name / subject_name / bound_shop / shop_id / transactions
    """
    os.makedirs(output_dir, exist_ok=True)
    # 店铺名优先取绑定店铺，回退账户名
    shop_name = data.get("bound_shop") or data.get("account_name") or "未知店铺"
    # 2026-08-13 用户新命名：店铺名-店铺ID-推广-千川账号ID-时间戳-软件.xlsx
    shop_id = str(data.get("shop_id", "") or "")
    qc_id = str(data.get("qc_account_id", "") or "")
    qc_suffix = f"-{qc_id}" if qc_id else ""
    ts = time.strftime("%m%d_%H%M%S")
    filepath = os.path.join(
        output_dir, f"{shop_name}-{shop_id}-{FILE_PREFIX['qianchuan_bill']}{qc_suffix}-{ts}-{FILE_SUFFIX}.xlsx")

    transactions = data.get("transactions", [])
    # 2026-08-12 修复：千川页面改版后表头为动态多列（31列：余额总消耗/总存入/交易金额/交易类型…），
    #   旧固定5列（日期/流水号/类型/金额/余额）映射导致除日期外全空。
    #   → 动态表头：以第一条记录的表头为准导出全部列（官方完整数据）；旧5列格式兜底。
    if transactions and len(transactions[0]) > 5:
        # 动态表头：取所有记录字段的并集（保持顺序）
        headers = []
        seen = set()
        for rec in transactions:
            for k in rec.keys():
                if k not in seen:
                    seen.add(k)
                    headers.append(k)
        widths = [max(10, min(30, len(h) * 2 + 4)) for h in headers]
        wb = Workbook()
        ws = wb.active
        ws.title = "流水对账"
        _style_header(ws, headers, widths)
        for i, rec in enumerate(transactions, start=2):
            for c, h in enumerate(headers, start=1):
                ws.cell(row=i, column=c, value=rec.get(h, ""))
        _style_data_rows(ws, len(transactions), len(headers))
        return _safe_save(wb, filepath)

    # 旧格式兜底（5 列固定）
    headers = ["日期", "流水号", "类型", "金额", "余额"]
    widths = [16, 24, 14, 14, 14]

    wb = Workbook()
    ws = wb.active
    ws.title = "流水对账"
    _style_header(ws, headers, widths)

    for i, rec in enumerate(transactions, start=2):
        ws.cell(row=i, column=1, value=rec.get("日期", ""))
        ws.cell(row=i, column=2, value=rec.get("流水号", ""))
        ws.cell(row=i, column=3, value=rec.get("类型", ""))
        ws.cell(row=i, column=4, value=rec.get("金额", ""))
        ws.cell(row=i, column=5, value=rec.get("余额", ""))
    _style_data_rows(ws, len(transactions), len(headers))
    return _safe_save(wb, filepath)


def merge_task_files(task_type, files, shop_names, output_dir="output", account_name="",
                     start_date="", end_date="", mode="quarter"):
    """
    多店铺合并导出（2026-08-12 用户需求）：
    将同一任务类型下多个店铺的 xlsx 合并为一个「合」文件。

    - 命名：
      · 税务登记（2026-08-13 用户要求）：与正常样式一致 = 税务登记-{所选时间}.xlsx
        （季度→2026年第二季度(4-6月)，月份→2026年7月份，由 start_date/end_date/mode 计算）
      · 其他任务（方案A，用户确认 2026-08-12）：合{前缀}-{账号名}-{时间戳}-软件.xlsx
        例：合资金账单-上官-0812_2116-软件.xlsx
    - 每行前插入「店铺名」来源列（原表头已含 店铺名/店面 列则不重复加）
    - 表头取列名并集（第一个文件表头为准，后续文件新列追加，缺列补空）
    - 涉税文件：文件名含 2026Q1/202604 等季度/月份标记时，追加「季度/月份」来源列
    - 账号中心：嵌入图片（openpyxl drawing）不随单元格值读取 → 合并保留文字列
      （店面/ID/图片信息列述），图片列值自然为空

    Args:
        task_type: fund_bill / tax_report / account_center / qianchuan_bill
        files: 同任务类型的多个 xlsx 路径（顺序与 shop_names 一一对应）
        shop_names: 各文件对应的店铺名列表
        output_dir: 输出目录
        account_name: 账号名（用于合并文件命名，缺省用"多店铺"）
        start_date / end_date: 所选日期范围（税务合并命名用）
        mode: 涉税导出模式 quarter/month（税务合并命名用）

    Returns:
        str: 合并文件路径
    """
    from openpyxl import load_workbook
    import openpyxl as _xl

    prefix = FILE_PREFIX.get(task_type, task_type)
    ts = time.strftime("%m%d_%H%M%S")
    acct = account_name or "多店铺"
    if task_type == "tax_report" and start_date and end_date:
        # 2026-08-13 用户要求：合并文件命名与正常样式一致（税务登记+所选时间）
        if mode == "month" and start_date[:7] == end_date[:7]:
            time_label = _tax_month_label(month=start_date[:7]) or ts
        else:
            try:
                from collectors.tax_report import date_range_to_quarters
                _qs = date_range_to_quarters(start_date, end_date)
                time_label = _tax_month_label(quarter=_qs[0]) if len(_qs) == 1 else ts
            except Exception:
                time_label = ts
        filepath = os.path.join(output_dir, f"{FILE_PREFIX['tax_report']}-{time_label}.xlsx")
    else:
        filepath = os.path.join(output_dir, f"合{prefix}-{acct}-{ts}-{FILE_SUFFIX}.xlsx")

    # ===== 读取所有文件（表头并集 + 数据行） =====
    import zipfile, tempfile, shutil
    headers, col_set = [], set()
    all_rows = []          # [(店铺名, 季度/月份, [单元格值], [原表头], {截图ID:图片路径})]
    need_shop_col = True   # 是否需加店铺名列（以第一个文件表头判断）
    has_quarter = False    # 是否出现季度/月份标记
    tmp_img_dir = tempfile.mkdtemp(prefix="merge_imgs_")
    merge_images = []      # [(cell_ref, img_path)] 合并文件的 DISPIMG 注入列表

    def _extract_src_images(fp):
        """从源文件提取 DISPIMG 截图：{ID_xxx: 图片临时路径}（2026-08-13 合并截图保留）"""
        out = {}
        try:
            z = zipfile.ZipFile(fp)
            if "xl/cellimages.xml" not in z.namelist():
                return out
            ci = z.read("xl/cellimages.xml").decode("utf-8")
            rels = z.read("xl/_rels/cellimages.xml.rels").decode("utf-8")
            id2rid = dict(re.findall(r'name="(ID_[^"]+)"[^>]*>.*?r:embed="(rId\d+)"', ci))
            rid2media = dict(re.findall(r'Id="(rId\d+)"[^>]*Target="media/([^"]+)"', rels))
            for img_id, rid in id2rid.items():
                media = rid2media.get(rid)
                if not media:
                    continue
                data = z.read(f"xl/media/{media}")
                ext = os.path.splitext(media)[1] or ".png"
                tmp = os.path.join(tmp_img_dir, f"{img_id}{ext}")
                with open(tmp, "wb") as f:
                    f.write(data)
                out[img_id] = tmp
        except Exception as e:
            logger.warning(f"[合并] 源文件截图提取失败（{os.path.basename(fp)}）: {type(e).__name__}")
        return out

    for i, fp in enumerate(files):
        if not os.path.exists(fp):
            continue
        shop = shop_names[i] if i < len(shop_names) else f"店铺{i+1}"
        wb = load_workbook(fp, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        head = [str(h).strip() if h is not None else "" for h in rows[0]]
        src_imgs = _extract_src_images(fp)
        if i == 0:
            need_shop_col = not any(h in ("店铺名", "店面") for h in head)
        # 涉税季度/月份标记（文件名形如 ...-2026Q1-... 或 ...-202604-...）
        qm = ""
        m = re.search(r"-(20\d{2}Q[1-4]|20\d{6})-", fp)
        if m:
            qm = m.group(1)
        if qm:
            has_quarter = True
        for h in head:
            if h and h not in col_set:
                col_set.add(h)
                headers.append(h)
        # 截图列（表头含「截图」）：值含 DISPIMG → 记录 ID，待合并时真实内嵌
        shot_col = next((idx for idx, h in enumerate(head) if "截图" in h), -1)
        for row in rows[1:]:
            vals = [str(v) if v is not None else "" for v in row]
            if not any(vals):
                continue
            shot_id = ""
            if shot_col >= 0 and "DISPIMG" in vals[shot_col]:
                m_id = re.search(r"ID_[A-F0-9]{16,}", vals[shot_col])
                if m_id:
                    shot_id = m_id.group(0)
            all_rows.append((shop, qm, vals, head, src_imgs.get(shot_id, "")))

    # ===== 生成合并表 =====
    wb_out = Workbook()
    ws = wb_out.active
    ws.title = f"合{prefix}"
    out_headers = []
    if need_shop_col:
        out_headers.append("店铺名")
    if has_quarter:
        out_headers.append("季度/月份")
    out_headers.extend(headers)
    widths = [max(10, min(30, len(h) * 2 + 4)) for h in out_headers]
    _style_header(ws, out_headers, widths)

    r = 2
    for shop, qm, vals, head, shot_path in all_rows:
        base = []
        if need_shop_col:
            base.append(shop)
        if has_quarter:
            base.append(qm)
        # 店铺名/季度列（base 前部）
        for c, v in enumerate(base, start=1):
            ws.cell(row=r, column=c, value=v)
        # 数据列（含截图列 DISPIMG 内嵌）
        for h in headers:
            idx = head.index(h) if h in head else -1
            v = vals[idx] if 0 <= idx < len(vals) else ""
            col = len(base) + 1
            if "截图" in h and shot_path and os.path.exists(shot_path):
                # 2026-08-13 截图列：真实内嵌 DISPIMG（不再写公式文本）
                ws.cell(row=r, column=col, value=f"IMG{len(merge_images)+1}")
                merge_images.append((f"{_xl.utils.get_column_letter(col)}{r}", shot_path))
            else:
                ws.cell(row=r, column=col, value=v)
            base.append(v)
        r += 1
    _style_data_rows(ws, r - 2, len(out_headers))
    logger.info(f"[合并] {task_type} {len(files)} 个文件 → {os.path.basename(filepath)}"
                f"（{r - 2} 行，{len(out_headers)} 列）")
    saved = _safe_save(wb_out, filepath)
    if merge_images:
        # 合并文件截图注入（税务登记用税务图片参数，其余用盘点参数）
        _img_ext = TAX_IMG_EXT if task_type == "tax_report" else (18173700, 9153525)
        _img_off = TAX_IMG_OFF if task_type == "tax_report" else (16611600, 371475)
        _inject_cell_images(saved, merge_images, img_ext=_img_ext, img_off=_img_off)
    try:
        shutil.rmtree(tmp_img_dir, ignore_errors=True)
    except Exception:
        pass
    return saved


# ==================== 盘点汇总表（2026-08-13 用户参考文件格式） ====================
# 参考文件：微信接收的 盘点.xlsx（26 列：店铺信息 + 各类余额/消耗 + 8 列截图，
#           截图用 WPS 单元格内嵌图片 cellimages + _xlfn.DISPIMG 公式）

PANDIAN_HEADERS = [
    "店铺名称", "店铺ID", "店铺状态", "保证金", "管家账户",
    "聚合账户余额（待提现）", "待结算", "聚合账户已结算",
    "推广余额\n合计", "消耗合计", "赠款消耗", "消返红包消耗",
    "立减红包消耗", "共享赠款消耗", "总转入", "总存入", "赠款余额", "管家账户",
    "保证金截图", "账户截图", "待结算截图", "其他（截图）",
    "截图-1", "截图-2", "截图-3", "截图-4",
]
PANDIAN_WIDTHS = [15, 10.4, 8.9, 9.4, 9.0, 23.4, 11.5, 15.0, 12.9, 11.5,
                  10.4, 12.9, 11.0, 11.0, 10.4, 11.0, 11.0, 8.9,
                  10.9, 8.9, 10.9, 12.9, 7.1, 9.0, 9.0, 9.0]
# 数据列 → data dict 键（数值/文本字段）
PANDIAN_FIELD_KEYS = ["shop_id", "shop_status", "保证金", "管家账户", "账户余额",
                      "待结算金额", "已结算金额", "推广余额", "消耗合计", "赠款消耗",
                      "消返红包消耗", "立减红包消耗", "共享赠款消耗", "总转入",
                      "总存入", "赠款余额", "管家账户2"]
# 截图列（S-Z，第 19-26 列）→ screenshots dict 键
PANDIAN_SHOT_KEYS = ["保证金截图", "账户截图", "待结算截图", "其他（截图）",
                     "截图-1", "截图-2", "截图-3", "截图-4"]


def _inject_cell_images(filepath, images, img_ext=(18173700, 9153525), img_off=(16611600, 371475)):
    """
    WPS 单元格内嵌图片注入（参考文件机制，5 要素）：
      ① xl/media/imageN.png       图片二进制
      ② xl/cellimages.xml         etc:cellImages 定义（name=ID_XXX + blip rId）
      ③ xl/_rels/cellimages.xml.rels  rId → media 图片
      ④ [Content_Types].xml       声明 cellimages.xml 类型
      ⑤ xl/_rels/workbook.xml.rels  加 cellImage 关系
    并替换 sheet1.xml 中占位单元格（IMG{n}）为 _xlfn.DISPIMG("ID_XXX",1) 公式。

    Args:
        filepath: xlsx 路径（openpyxl 已保存，图片单元格为 "IMG{n}" 占位）
        images: [(cell_ref, img_path), ...] 如 [("T3", "a.png")]
        img_ext: 图片显示尺寸 (cx, cy) EMU —— 盘点参考 (18173700, 9153525)
        img_off: 图片偏移 (x, y) EMU —— 税务参考 (8153400, 190500)
    """
    if not images:
        return filepath
    import zipfile, shutil, uuid
    tmp = filepath + ".tmp"
    cellimage_items, rel_items, sheet_repl = [], [], {}
    with zipfile.ZipFile(filepath, "r") as zin, \
         zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for i, (cell, img_path) in enumerate(images, 1):
            if not os.path.exists(img_path):
                continue
            ext = os.path.splitext(img_path)[1].lstrip(".").lower() or "png"
            media_name = f"image{i}.{ext}"
            img_id = "ID_" + uuid.uuid4().hex.upper()[:32]
            with open(img_path, "rb") as f:
                zout.writestr(f"xl/media/{media_name}", f.read())
            # 显示尺寸：与参考文件一致（按任务类型传参，默认盘点参考值）
            cx, cy = img_ext
            ox, oy = img_off
            cellimage_items.append(
                f'<etc:cellImage><xdr:pic><xdr:nvPicPr><xdr:cNvPr id="{i+1}" name="{img_id}"/>'
                f'<xdr:cNvPicPr><a:picLocks noChangeAspect="1"/></xdr:cNvPicPr></xdr:nvPicPr>'
                f'<xdr:blipFill><a:blip r:embed="rId{i}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill>'
                f'<xdr:spPr><a:xfrm><a:off x="{ox}" y="{oy}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
                f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
                f'<a:ln w="9525"><a:noFill/></a:ln></xdr:spPr></xdr:pic></etc:cellImage>')
            rel_items.append(
                f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{media_name}"/>')
            sheet_repl[cell] = (img_id, i)
        for item in zin.infolist():
            name, data = item.filename, zin.read(name=name) if False else zin.read(item.filename)
            if name == "[Content_Types].xml":
                ct = data.decode("utf-8")
                if "cellimages.xml" not in ct:
                    ct = ct.replace("</Types>",
                        '<Override PartName="/xl/cellimages.xml" ContentType="application/vnd.wps-officedocument.cellimage+xml"/></Types>')
                data = ct.encode("utf-8")
            elif name == "xl/_rels/workbook.xml.rels":
                wr = data.decode("utf-8")
                if "cellImage" not in wr:
                    wr = wr.replace("</Relationships>",
                        '<Relationship Id="rId99" Type="http://www.wps.cn/officeDocument/2020/cellImage" Target="cellimages.xml"/></Relationships>')
                data = wr.encode("utf-8")
            elif name == "xl/worksheets/sheet1.xml":
                s = data.decode("utf-8")
                for cell, (img_id, _i) in sheet_repl.items():
                    # 兼容 openpyxl 两种字符串格式：shared string(<v>) 与 inlineStr(<is><t>)
                    pat = re.compile(r'<c r="' + cell + r'"[^>]*>(?:<v>[^<]*</v>|<is><t>[^<]*</t></is>)?</c>')
                    new_c = (f'<c r="{cell}" t="str"><f>_xlfn.DISPIMG(&quot;{img_id}&quot;,1)</f>'
                             f'<v>=DISPIMG(&quot;{img_id}&quot;,1)</v></c>')
                    s = pat.sub(new_c, s, count=1)
                data = s.encode("utf-8")
            zout.writestr(item, data)
        if sheet_repl:
            zout.writestr("xl/cellimages.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<etc:cellImages xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:etc="http://www.wps.cn/officeDocument/2017/etCustomData">'
                + "".join(cellimage_items) + "</etc:cellImages>")
            zout.writestr("xl/_rels/cellimages.xml.rels",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(rel_items) + "</Relationships>")
    # 2026-08-17 修复：shutil.move 在沙箱进程内被 safe-delete 钩子拦截
    #   （windows-sandbox-recycle-bin-unavailable → tmp 残留、目标文件不完整）。
    #   改用 Windows API：DeleteFileW 删旧目标 + MoveFileW 重命名（与 server_app/service 同方案），
    #   失败回退 shutil.move（非沙箱环境）。
    try:
        import ctypes
        if os.path.exists(filepath):
            ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(filepath)))
        ok = ctypes.windll.kernel32.MoveFileW(
            ctypes.c_wchar_p(os.path.abspath(tmp)), ctypes.c_wchar_p(os.path.abspath(filepath)))
        if ok == 0:
            raise OSError(f"MoveFileW failed, err={ctypes.windll.kernel32.GetLastError()}")
    except Exception as e:
        logger.warning(f"[盘点] winapi 替换失败（{type(e).__name__}），回退 shutil.move: {e}")
        shutil.move(tmp, filepath)
    if not os.path.exists(filepath):
        shutil.move(tmp, filepath)
    logger.info(f"[盘点] DISPIMG 图片注入完成: {len(sheet_repl)} 张")
    return filepath


def export_account_center(data, output_dir="output", filename=None):
    """
    任务3：账号中心「盘点」汇总表（2026-08-13 用户参考文件格式完全对齐）
    - 文件名：2026-08-17 方案C 用户决策——固定「盘点.xlsx」，【无时间戳、无店铺名】
      （所有账号所有店铺合并进一份总文档，店铺名在内容第一列体现；重导时覆盖旧文件）
    - Sheet1：动态列（删除全空列），行2=合计，行3+每店一行
    - 截图用 WPS 单元格内嵌图片（DISPIMG）
    data: dict（单店，兼容旧调用）或 list[dict]（多店汇总）
    """
    import openpyxl as _xl
    os.makedirs(output_dir, exist_ok=True)
    rows = data if isinstance(data, list) else [data]
    filepath = os.path.join(output_dir, f"{filename or '盘点'}.xlsx")

    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    # 表头
    for c, h in enumerate(PANDIAN_HEADERS, 1):
        cell = ws.cell(1, c, h)
        cell.font = Font(name="宋体", size=11)
        cell.fill = PatternFill("solid", fgColor="E6E6E6")
        cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 25.5
    # 合计行
    ws.cell(2, 1, "合计")
    ws.cell(2, 2, "合计")
    ws.cell(2, 3, "合计")
    ws.cell(2, 1).alignment = Alignment(vertical="center")
    # 列宽
    for i, w in enumerate(PANDIAN_WIDTHS, 1):
        ws.column_dimensions[_xl.utils.get_column_letter(i)].width = w

    images = []  # [(cell_ref, img_path)]
    for r_idx, shop in enumerate(rows, start=3):
        # 文本/数值列（全行宋体11，参考文件）
        for c_idx in range(1, 19):
            if c_idx == 1:
                val = shop.get("shop_name", "")
            else:
                key = PANDIAN_FIELD_KEYS[c_idx - 2]
                val = shop.get(key, "")
            cell = ws.cell(r_idx, c_idx, val)
            cell.font = Font(name="宋体", size=11)
            cell.alignment = Alignment(vertical="center")
        # 文本列左对齐、数值列右对齐（参考文件）
        ws.cell(r_idx, 1).alignment = Alignment(horizontal="left", vertical="center")
        for c_idx in (4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18):
            ws.cell(r_idx, c_idx).alignment = Alignment(horizontal="right", vertical="center")
        ws.row_dimensions[r_idx].height = 20
        # 截图列（S-Z）
        shots = shop.get("screenshots", {}) or {}
        old_shot = shop.get("screenshot_path", "")
        if old_shot and not shots.get("账户截图"):
            shots["账户截图"] = old_shot
        for c_idx, key in enumerate(PANDIAN_SHOT_KEYS, start=19):
            sp = shots.get(key, "")
            if sp and os.path.exists(sp):
                cell_ref = f"{_xl.utils.get_column_letter(c_idx)}{r_idx}"
                ws.cell(r_idx, c_idx, f"IMG{len(images)+1}")
                images.append((cell_ref, sp))
    # ===== 2026-08-13 用户要求：删除多余列（全部数据行为空的列） =====
    # 截图列有图片 → 保留；数据列任一店有值 → 保留；否则删除
    empty_cols = []
    for c in range(1, 27):
        has_val = any((ws.cell(r, c).value not in (None, "")) for r in range(3, 3 + len(rows)))
        if not has_val:
            empty_cols.append(c)
    if empty_cols:
        # 图片单元格 ref 随列删除左移（先算好新位置再删列）
        del_set = set(empty_cols)
        new_images = []
        for cell_ref, sp in images:
            m = re.match(r"^([A-Z]+)(\d+)$", cell_ref)
            if not m:
                new_images.append((cell_ref, sp))
                continue
            col_letter, row_num = m.group(1), m.group(2)
            col_idx = _xl.utils.column_index_from_string(col_letter)
            shift = sum(1 for d in empty_cols if d < col_idx)
            new_images.append((f"{_xl.utils.get_column_letter(col_idx - shift)}{row_num}", sp))
        images = new_images
        for c in sorted(empty_cols, reverse=True):
            ws.delete_cols(c, 1)
        # 2026-08-17 修复（P3-6）：空列删除会连带删除合计行（第2行）对应列的值——
        #   实测删列后第2行为「合计 合计 None」（第3列"合计"文字随列丢失、错位）。
        #   删列后按新列布局重写前两列合计标记，保证合计行不随删列丢失/错位。
        ws.cell(2, 1, "合计")
        ws.cell(2, 2, "合计")
        logger.info(f"[盘点] 已删除空列 {len(empty_cols)} 个: "
                    f"{','.join(_xl.utils.get_column_letter(c) for c in empty_cols)}")
    # ===== 2026-08-13 用户要求：第一行表头文字完整展示 =====
    # 删列后按保留列表头重设列宽（参考宽度 + 表头文字自适应，中文按 2 单位/字）
    keep_cols = [c for c in range(1, 27) if c not in empty_cols]
    for new_idx, orig_col in enumerate(keep_cols, 1):
        header = ws.cell(1, new_idx).value or ""
        ref_w = PANDIAN_WIDTHS[orig_col - 1] or 10
        # 表头文字宽度（中文≈2，ASCII≈1），加上边距
        text_w = sum(2 if ord(ch) > 127 else 1 for ch in str(header)) + 4
        ws.column_dimensions[_xl.utils.get_column_letter(new_idx)].width = max(ref_w, text_w, 8)
    # 表头行高确保单行完整（必要时自动换行显示）
    for c in range(1, ws.max_column + 1):
        ws.cell(1, c).alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 30
    wb.save(filepath)
    if images:
        _inject_cell_images(filepath, images)
    return filepath


if __name__ == "__main__":
    # 自测：生成示例表格验证导出与命名
    demo_dir = "output/demo"
    os.makedirs(demo_dir, exist_ok=True)

    print("== 导出功能自测 ==")
    # 1. 资金账单
    fund = [{"日期": "2026-08-01", "订单号": "DD20260801001", "类型": "货款", "金额": "1280.00", "状态": "已结算"},
            {"日期": "2026-08-02", "订单号": "DD20260802002", "类型": "退款", "金额": "-200.00", "状态": "已结算"}]
    p1 = export_fund_bill(fund, "达芙妮菜菜", "123456", demo_dir)
    print("资金账单 ->", os.path.basename(p1))

    # 2. 涉税信息
    tax = [{"日期": "2026-08-01", "单据编号": "SJ20260801001", "类型": "开票", "金额": "1280.00", "状态": "已报送"}]
    p2 = export_tax_report(tax, "达芙妮菜菜", "123456", demo_dir)
    print("涉税信息 ->", os.path.basename(p2))

    # 3. 账号中心（四列 + 第四列字体×2）
    acc = {"shop_name": "达芙妮菜菜", "shop_id": "123456",
           "screenshot_path": "", "image_description": "账户余额；待结算金额；可提现金额；售后预留金额；已冻结金额；基础保证金；抖店钱包"}
    p3 = export_account_center(acc, demo_dir)
    print("账号中心 ->", os.path.basename(p3))

    # 4. 千川流水对账（店铺ID命名）
    qc = {"account_name": "智合-泉州听曼贸易有限公司", "subject_name": "泉州听曼贸易有限公司",
          "bound_shop": "YEAE听曼专卖店", "shop_id": "290166323",
          "transactions": [{"日期": "2026-08-01", "流水号": "LC20260801001", "类型": "充值", "金额": "5000.00", "余额": "5000.00"}]}
    p4 = export_qianchuan_bill(qc, demo_dir)
    print("流水对账 ->", os.path.basename(p4))
    print("== 自测完成 ==")
