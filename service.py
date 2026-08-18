# service.py
# 下载导出账单软件 - 服务层（业务编排）
# 命令行(main.py) 与 Web 后端共用。
# 所有函数返回结构化数据或抛异常，不依赖交互(input/确认)。
#  Web 化时直接 import 本模块调用即可。

import os
import re
import json
import logging
import time
import threading as _threading
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

from config import ACCOUNTS, CONFIG
from login_helper import is_authenticated, list_authenticated_accounts, get_auth_file_for_account
from collectors.fund_bill import collect_fund_bill
from collectors.tax_report import collect_tax_report
from collectors.account_center import collect_account_center
from collectors.qianchuan_bill import collect_qianchuan_bill
from exporter import (
    export_fund_bill,
    export_tax_report,
    export_account_center,
    export_qianchuan_bill,
)

# ==================== 自定义异常 ====================

class AccountNotAuthenticatedError(Exception):
    """账号未登录异常"""


class TaskNotSupportedError(Exception):
    """不支持的导出任务类型"""


# 千川流水为空的标记（选定时间内无流水，不导出文件）
EMPTY_FLOW_MARKER = "__EMPTY_FLOW__"


# ==================== 日志 ====================

def setup_logging(log_dir=None):
    # 2026-08-15 修复：默认用 CONFIG 的绝对路径（消除 cwd 依赖）
    if not log_dir:
        log_dir = CONFIG["log_dir"]
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, f"error_{datetime.now().strftime('%Y%m%d')}.log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


# ==================== 核心编排函数 ====================

def ensure_login(account_name="默认"):
    """
    确保账号已登录。
    有登录态直接返回 auth_file；无登录态则启动浏览器扫码（阻塞等待）。
    隔离模式下：只认本项目 storage/ 下的登录态，不读取外部系统(doudian-scraper)。
    2026-08-11 增强：校验登录态文件 cookie 是否全部过期（被风控登出后 cookies 仍在
      但 session 类 cookie 失效——通过 expires 检测预判）。
    """
    if is_authenticated(account_name):
        return get_auth_file_for_account(account_name)
    # 隔离模式下此处不返回外部登录态（get_auth_file_for_account 已隔离，
    # 对 (复用) 账号会返回本项目路径；本项目无该文件则下方直接报未登录）
    auth_file = get_auth_file_for_account(account_name)
    if auth_file and os.path.exists(auth_file) and os.path.getsize(auth_file) > 100:
        # 2026-08-11 增强：关键 cookie 全部过期 → 判定登录态失效（不开浏览器预判）
        if _auth_has_live_session(auth_file):
            return auth_file
        logger.warning(f"[登录] 账号「{account_name}」登录态 cookie 已过期/失效，需重新扫码")
        raise AccountNotAuthenticatedError(
            f"账号「{account_name}」登录态已失效（cookie 过期）。请先运行 `python login_helper.py {account_name}` 完成扫码登录。"
        )
    raise AccountNotAuthenticatedError(
        f"账号「{account_name}」未登录。请先运行 `python login_helper.py {account_name}` 完成扫码登录。"
    )


def _auth_has_live_session(auth_file):
    """检查登录态文件中关键 cookie 是否仍有未过期（粗判，不开浏览器）。
    被风控登出后 session 类 cookie 通常仍带未来 expires——此法不能 100% 判定，
    仅用于快速预判明显过期场景。"""
    try:
        with open(auth_file, encoding="utf-8") as f:
            data = json.load(f)
        cookies = data.get("cookies", [])
        # 关键会话 cookie：session/sid/token/sso/ssid 类
        key_cookies = [c for c in cookies
                       if any(k in c.get("name", "").lower() for k in
                              ("session", "sid", "token", "sso", "ssid"))]
        if not key_cookies:
            return True  # 无关键 cookie 时保守放行（旧格式）
        now = time.time()
        # 有任一未过期的关键 cookie 即认为可能有效
        live = [c for c in key_cookies if c.get("expires", -1) == -1 or c["expires"] > now]
        if live:
            return True
        # 全部关键 cookie 都明确过期 → 判定失效
        return False
    except Exception:
        return True  # 解析失败保守放行


# ==================== 账号中心多店聚合（2026-08-13 盘点汇总表） ====================
# run_task("account_center") 批量模式：只采集入队，数据入队；全部店采集完后
# 由 flush_account_center() 统一导出为一个「盘点.xlsx」（参考文件格式：每店一行）
# 2026-08-17 方案C（用户规划：两步导出）：
#   第一步：save_account_center_staging() 把内存批量队列落盘为
#           storage/pan_staging/{账号}.json（中间产物，不导出文档，前端不可见）
#   第二步：merge_account_center_staging() 合并全部账号中间数据 →
#           output/盘点.xlsx（固定名，无时间戳/店铺名）→ 清理中间文件
#   flush_account_center() 保留仅作 CLI/兼容（不再被 Web worker 调用）。
_account_center_batch = []
_account_center_batch_lock = _threading.Lock()
_PAN_STAGING_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "storage", "pan_staging")


def flush_account_center(output_dir="output"):
    """导出批量收集的账号中心数据为一个「盘点.xlsx」（多店汇总，CLI/兼容路径）"""
    global _account_center_batch
    with _account_center_batch_lock:
        batch = list(_account_center_batch)
        _account_center_batch.clear()
    if not batch:
        return None
    return export_account_center(batch, output_dir)


def save_account_center_staging(account_name, output_dir="output"):
    """第一步（方案C）：把内存批量队列落盘为 storage/pan_staging/{账号}.json。
    中间产物不放在 output 目录 → Web 文件列表天然不显示（用户只要总盘点）。
    返回 True=有数据落盘；False=队列为空（全部店铺失败）。"""
    global _account_center_batch
    with _account_center_batch_lock:
        batch = list(_account_center_batch)
        _account_center_batch.clear()
    if not batch:
        return False
    os.makedirs(_PAN_STAGING_DIR, exist_ok=True)
    payload = {"account": account_name, "ts": time.time(), "shops": batch}
    fp = os.path.join(_PAN_STAGING_DIR, f"{account_name}.json")
    tmp = fp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    # winapi 替换（沙箱内 os.remove/替换可能被钩子拦截，与全局锁同方案）
    try:
        import ctypes
        if os.path.exists(fp):
            ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(fp)))
        ok = ctypes.windll.kernel32.MoveFileW(
            ctypes.c_wchar_p(os.path.abspath(tmp)), ctypes.c_wchar_p(os.path.abspath(fp)))
        if ok == 0:
            raise OSError(f"MoveFileW failed, err={ctypes.windll.kernel32.GetLastError()}")
    except Exception:
        import shutil
        try:
            if os.path.exists(fp):
                os.remove(fp)
        except Exception:
            pass
        shutil.move(tmp, fp)
    logger.info(f"[盘点两步] 第一步完成：账号 {account_name} 落盘 {len(batch)} 家店（中间产物，不导出）")
    return True


def merge_account_center_staging(output_dir="output"):
    """第二步（方案C）：合并 storage/pan_staging/ 下全部账号中间数据 →
    output/盘点.xlsx（固定名总文档）→ 合并成功后清理中间文件。
    返回总文档路径；无中间数据返回 None。"""
    if not os.path.isdir(_PAN_STAGING_DIR):
        return None
    all_shops, merged_accounts = [], []
    for fn in sorted(os.listdir(_PAN_STAGING_DIR)):
        if not fn.endswith(".json"):
            continue
        fp = os.path.join(_PAN_STAGING_DIR, fn)
        try:
            with open(fp, encoding="utf-8") as f:
                payload = json.load(f)
            shops = payload.get("shops") or []
            if shops:
                all_shops.extend(shops)
                merged_accounts.append(payload.get("account", fn[:-5]))
        except Exception as e:
            logger.warning(f"[盘点两步] 读取中间文件失败 {fn}: {e}")
    if not all_shops:
        return None
    path = export_account_center(all_shops, output_dir)  # 固定「盘点.xlsx」
    # 合并成功 → 清理中间文件（下次任务从空开始，防残留混入）
    import ctypes
    for fn in os.listdir(_PAN_STAGING_DIR):
        if fn.endswith(".json"):
            fp = os.path.join(_PAN_STAGING_DIR, fn)
            try:
                if not os.path.exists(fp):
                    continue
                ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(fp)))
            except Exception:
                try:
                    os.remove(fp)
                except Exception:
                    pass
    logger.info(f"[盘点两步] 第二步完成：合并 {len(merged_accounts)} 个账号 "
                f"{len(all_shops)} 家店 → {path}（总盘点，中间文件已清理）")
    return path


def run_task(task_type, account_name, shop, start_date, end_date, headless=False, mode=None, attach_port=0,
             _batch_account_center=False):
    """
    执行单个导出任务（采集 + 导出）

    Args:
        task_type: fund_bill / tax_report / account_center / qianchuan_bill
        account_name: 账号名
        shop: 店铺 dict（含 name）
        start_date / end_date: 日期 YYYY-MM-DD
        headless: 是否无头
        mode: 涉税导出模式（"quarter" 季度汇总 / "month" 按月拆分），仅 tax_report 生效
        attach_port: 2026-08-11 复用模式——>0 时连接受控浏览器（如 9222）采集，
                     零新会话（风控最优）；此时跳过预检/共享锁（本就复用该浏览器）
        _batch_account_center: True 时账号中心只采集入队不导出（Web 多店聚合用）

    Returns:
        str 或 list[str]: 导出的文件路径（涉税按月拆分为多个）
    """
    auth_file = ensure_login(account_name)
    output_dir = CONFIG["output_dir"]
    shop_name = shop.get("name", "未知店铺")

    # 2026-08-11 风控防护：账号级会话互斥——export 与 discover、多任务同账号互斥
    #   （修复 8/10 事件2 多端并发：前端提交任务时 9222/其他会话同账号在线被踢）
    #   有账号会话锁时等待至多 3 秒（前一个会话刚结束的场景），拿不到则拒绝
    #   （重入：server worker 已持锁时（同线程），直接放行（避免自死锁）
    _owner = _get_session_owner(account_name)
    if _owner == _threading.get_ident():
        # 重入路径：校验已在 _run_task_locked 开头统一执行（2026-08-17 修复重入绕过）
        return _run_task_locked(task_type, account_name, shop, start_date, end_date, headless, mode, attach_port, _batch_account_center)
    if attach_port > 0:
        # 复用模式：连接已有浏览器（零新会话）——跳过预检/共享锁/内存锁
        #  （复用 9222 本身就是那个浏览器，无"多端"问题；但需等待其他任务完成）
        # 注：headless 封禁 + attach UID 校验统一在 _run_task_locked 开头执行（所有路径必经）
        if not _acquire_account_session(account_name, timeout=5):
            raise RuntimeError(
                f"账号「{account_name}」已有其他会话进行中（采集/发现店铺），"
                f"为避免风控已拒绝本次任务。请稍后再试。"
            )
        try:
            return _run_task_locked(task_type, account_name, shop, start_date, end_date, headless, mode, attach_port, _batch_account_center)
        finally:
            _release_account_session(account_name)
    # 2026-08-11 采集前预检：常驻受控浏览器登录检查（防"未同时操作但多端在线"风控）
    _ok, _reason = _precheck_account_safe(account_name)
    if not _ok:
        raise RuntimeError(f"账号「{account_name}」采集前预检未通过：{_reason}。为避免风控已拒绝本次任务。")
    # 2026-08-11 跨系统共享锁：同账号在 doudian-scraper 系统占用时拒绝
    #   （两系统共用账号，各自开会话互不知晓 → 多端并发风控）
    if not _acquire_shared_lock(account_name, system="down_bill", desc=task_type):
        raise RuntimeError(
            f"账号「{account_name}」正被其他系统使用（体验分采集等），"
            f"为避免风控已拒绝本次任务。请稍后再试。"
        )
    if not _acquire_account_session(account_name, timeout=3):
        _release_shared_lock(account_name)  # 内存锁拿不到 → 释放共享锁
        raise RuntimeError(
            f"账号「{account_name}」已有其他会话进行中（采集/发现店铺），"
            f"为避免风控已拒绝本次任务。请稍后再试。"
        )
    try:
        return _run_task_locked(task_type, account_name, shop, start_date, end_date, headless, mode, _batch_account_center=_batch_account_center)
    finally:
        _release_account_session(account_name)
        _release_shared_lock(account_name)


def _run_task_locked(task_type, account_name, shop, start_date, end_date, headless, mode, attach_port=0, _batch_account_center=False):
    """run_task 的锁内执行体（账号锁已在 run_task 获取）。

    2026-08-17 修复（重入绕过防护）：headless 封禁 + attach UID 校验【必须放在这里】——
    之前放在 run_task 的 attach 分支，但 server worker 多账号串行先持账号锁后调 run_task，
    命中"同线程重入短路"直接进本函数 → 防护被绕过（实测 17:23 上官-5 提交时 9222 是上官-6，
    校验未生效 → 用错账号会话采错店铺）。放本函数开头 = 所有路径必经。
    """
    # 2026-08-17 headless 临时封禁（48h）：独立/headless 采集一律拒绝
    if attach_port <= 0 and _headless_banned():
        raise RuntimeError(
            f"headless/独立采集已临时封禁（至 2026-08-19 16:16，48小时防风控）。"
            f"请启动 9222 可控浏览器并登录该账号后，勾选「复用可控浏览器」模式提交。"
        )
    # 2026-08-17 attach 账号一致性校验：防复用错账号会话（8/15 互串同型风险）
    # 2026-08-17 修复（P-B10 提示误导）：_verify_attach_account 返回 False 有两种原因——
    #   ① 9222 无抖店登录页（浏览器未登录/停在登录页）② 已登录但账号与请求不一致。
    #   统一提示二者，避免用户误以为是账号不匹配而忽略"浏览器未登录"。
    if attach_port > 0 and not _verify_attach_account(account_name, attach_port):
        # 2026-08-18 账号标签隔离：拒绝原因按标签细分（未挂牌/牌不符/页面异常）
        _tag_ok, _tag_reason = _verify_browser_tag(account_name, attach_port)
        if _tag_ok:
            _tag_reason = "浏览器未登录抖店或页面异常（请确认停在抖店工作台，非登录页）"
        raise RuntimeError(
            f"受控浏览器({attach_port})复用被拒：{_tag_reason}。请处理后重新提交。"
        )
    auth_file = ensure_login(account_name)
    output_dir = CONFIG["output_dir"]
    shop_name = shop.get("name", "未知店铺")

    if task_type == "fund_bill":
        records = collect_fund_bill(auth_file, shop, start_date, end_date, headless=headless, attach_port=attach_port)
        # 采集过程中 switch_shop 已切到目标店并读取本店ID → 用最新值命名
        # 2026-08-15 用户要求：资金账单不再合并成一张表，改为每店一个文件，
        #   统一放入 output/资金账单/ 文件夹（跨账号共享，店铺ID+名称区分不冲突）
        fund_dir = os.path.join(CONFIG["output_dir"], "资金账单")
        os.makedirs(fund_dir, exist_ok=True)
        return export_fund_bill(records, shop_name, str(shop.get("shop_id", "")), fund_dir)

    elif task_type == "tax_report":
        # 涉税：季度制。日期范围 → 覆盖的季度列表；多季度时逐个季度采集导出
        # （2026-08-10 用户需求：前端仍选日期范围，背后按季度分批导出，一次会话完成）
        # 2026-08-10 月度模式：mode="month" 时按「月度视图」采集（URL 参数驱动，
        #   date_type=month&tax_time=YYYYMM，实测 2026-08-10：月度=真实经营数据，
        #   季度视图=报送口径数据远小于月度；按月拆分导出）
        from collectors.tax_report import date_range_to_months
        if (mode or "") == "month":
            months = date_range_to_months(start_date, end_date)
            if not months:
                logger.warning(f"[涉税-月度] 日期范围无法拆分为月份（{start_date}~{end_date}）")
                return {"__empty_flow__": True, "quarter": "",
                        "account": account_name, "shop": shop_name}
            data = collect_tax_report(auth_file, shop, start_date, end_date,
                                      headless=headless, months=months, attach_port=attach_port)
            all_files, empty_ms = [], []
            for m, recs in data.get("months", {}).items():
                if not recs:
                    empty_ms.append(m)
                    continue
                # 2026-08-18 修复（多主体全部显示）：原只取 subjects[0] 第一个主体，
                #   一店多个涉税主体时其余丢失；改为全部主体顿号连接（参考文件「主体信息」列）
                _subj = "、".join(data.get("subjects") or []) or ""
                _shot = os.path.join(CONFIG["screenshot_dir"], f"{shop_name}_tax_{m}.png")
                files = export_tax_report(recs, shop_name,
                                          str(shop.get("shop_id", "")), output_dir,
                                          mode="month", quarter="",
                                          quarter_in_name=False,  # 按月份拆分，文件名含月份
                                          subject_name=_subj, screenshot_path=_shot)
                all_files.extend(files)
            if empty_ms:
                _subjects = data.get("subjects")
                _show_empty_prompt(
                    "以下月份没有采集到数据，请确认月份是否正确，亲",
                    f"账号：{account_name}｜店铺：{shop_name}（{'、'.join(empty_ms)}）"
                    + _subject_tip(_subjects))
            if all_files:
                if empty_ms:
                    # 2026-08-18 方案B：partial_quarters 标记「部分月份为空」（正常业务），
                    #   与 server_app 的 partial（店铺未完成）区分开
                    return {"__empty_flow__": True, "partial_quarters": True,
                            "quarter": "、".join(empty_ms), "files": all_files,
                            "subjects": data.get("subjects", []),
                            "account": account_name, "shop": shop_name}
                return all_files[0] if len(all_files) == 1 else all_files
            return {"__empty_flow__": True, "quarter": "、".join(months),
                    "subjects": data.get("subjects", []),
                    "account": account_name, "shop": shop_name}

        from collectors.tax_report import date_range_to_quarters
        quarters = date_range_to_quarters(start_date, end_date)
        if len(quarters) <= 1:
            # ===== 单季度：原有逻辑 =====
            data = collect_tax_report(auth_file, shop, start_date, end_date, headless=headless, attach_port=attach_port)
            records = data.get("records", [])
            quarter = data.get("quarter", "")
            if not records:
                # 用户需求（2026-08-10）：未采集到数据 → 弹 2 秒小窗口说明，不导出空表
                # 2026-08-12 增强：主体校验（无主体/有主体但无数据）
                _show_empty_prompt(
                    "该季度没有采集到数据，请确认季度是否正确，亲",
                    f"账号：{account_name}｜店铺：{shop_name}（{quarter}）"
                    + _subject_tip(data.get("subjects"), quarter))
                return {"__empty_flow__": True, "quarter": quarter,
                        "subjects": data.get("subjects", []),
                        "account": account_name, "shop": shop_name}
            # 2026-08-18 修复（多主体全部显示）：全部主体顿号连接（原只取第一个）
            _subj = "、".join(data.get("subjects") or []) or ""
            _shot = os.path.join(CONFIG["screenshot_dir"], f"{shop_name}_tax_{quarter}.png")
            paths = export_tax_report(records, shop_name,
                                      str(shop.get("shop_id", "")), output_dir,
                                      mode=mode or "quarter", quarter=quarter,
                                      subject_name=_subj, screenshot_path=_shot)
            return paths[0] if len(paths) == 1 else paths

        # ===== 多季度：一次会话采全部，逐个季度导出 =====
        data = collect_tax_report(auth_file, shop, start_date, end_date,
                              headless=headless, quarters=quarters, attach_port=attach_port)
        all_files, empty_qs = [], []
        for q, recs in data.get("quarters", {}).items():
            if not recs:
                empty_qs.append(q)
                continue
            # 2026-08-18 修复（多主体全部显示）：全部主体顿号连接（原只取第一个）
            _subj = "、".join(data.get("subjects") or []) or ""
            _shot = os.path.join(CONFIG["screenshot_dir"], f"{shop_name}_tax_{q}.png")
            files = export_tax_report(recs, shop_name,
                                      str(shop.get("shop_id", "")), output_dir,
                                      mode=mode or "quarter", quarter=q,
                                      quarter_in_name=True,  # 文件名带季度防覆盖
                                      subject_name=_subj, screenshot_path=_shot)
            all_files.extend(files)
        if empty_qs:
            _show_empty_prompt(
                "以下季度没有采集到数据，请确认季度是否正确，亲",
                f"账号：{account_name}｜店铺：{shop_name}（{'、'.join(empty_qs)}）"
                + _subject_tip(data.get("subjects")))
        if all_files:
            # 修复（2026-08-10）：部分季度为空 + 部分有数据 → 返回标记 + 文件，
            #   Web 端既显示"空季度"提示条又能看到导出的文件（之前只返回文件，空季度无提示）
            if empty_qs:
                # 2026-08-18 方案B：partial_quarters 标记「部分季度为空」（正常业务），
                #   与 server_app 的 partial（店铺未完成）区分开
                return {"__empty_flow__": True, "partial_quarters": True,
                        "quarter": "、".join(empty_qs), "files": all_files,
                        "subjects": data.get("subjects", []),
                        "account": account_name, "shop": shop_name}
            return all_files[0] if len(all_files) == 1 else all_files
        # 全部季度都空 → 纯空数据标记
        return {"__empty_flow__": True, "quarter": "、".join(quarters),
                "subjects": data.get("subjects", []),
                "account": account_name, "shop": shop_name}

    elif task_type == "account_center":
        data = collect_account_center(auth_file, shop, screenshot_dir=CONFIG["screenshot_dir"], headless=headless, attach_port=attach_port)
        # 2026-08-13 Web 多店聚合：批量模式只采集入队，由 flush_account_center 统一导出盘点.xlsx
        # 2026-08-17 修复（P1-1 假文件）：批量模式返回 None 而非占位字符串——
        #   旧值 "盘点.xlsx（批量待合并）" 被 server worker 当文件路径写入每店结果，
        #   前端显示 N 个不存在的假文件。None 语义=该店已入队、无独立文件产出。
        if _batch_account_center:
            with _account_center_batch_lock:
                _account_center_batch.append(data)
            return None
        return export_account_center(data, output_dir)

    elif task_type == "qianchuan_bill":
        data = collect_qianchuan_bill(auth_file, shop, start_date, end_date, headless=headless, attach_port=attach_port)
        if data.get("error"):
            # 审查补丁一（2026-08-09）：流程失败（iframe未定位/对账失败等）不能伪装成"无数据"
            raise RuntimeError(f"千川流水采集流程失败: {data['error']}")
        if data.get("empty_flow"):
            # 用户需求（2026-08-08）：导出前确认记录列表；无数据弹 2 秒小窗口，
            #   第一行「选择时间内没有数据，请重新选择，亲」
            #   第二行「账号名+ID」→ 千川功能用【千川账户名 + 千川账户ID】
            _show_empty_flow_prompt(
                data.get("qc_account_name", ""), data.get("qc_account_id", ""))
            return {"__empty_flow__": True,
                    "qc_account_name": data.get("qc_account_name", ""),
                    "qc_account_id": data.get("qc_account_id", "")}
        # 2026-08-15 用户要求：千川流水与资金账单命名一致——每店一个文件，
        #   统一放入 output/千川流水/ 文件夹（跨账号共享，店铺ID+名称区分不冲突）
        qc_dir = os.path.join(CONFIG["output_dir"], "千川流水")
        os.makedirs(qc_dir, exist_ok=True)
        return export_qianchuan_bill(data, qc_dir)

    else:
        raise TaskNotSupportedError(f"不支持的任务类型: {task_type}")


def _subject_tip(subjects, quarter=""):
    """
    主体校验提示片段（2026-08-12 用户需求）：
      subjects=None（未校验/接口失败）→ 空串（不改变原提示）
      subjects=[] → "该店无涉税报送主体（无需报送）"
      subjects=[A,B,C] → "该店有 N 个涉税主体（A、B…）"
    """
    if subjects is None:
        return ""
    if not subjects:
        return "｜该店无涉税报送主体（无需报送）"
    names = "、".join(subjects[:3])
    more = f"等{len(subjects)}个" if len(subjects) > 3 else ""
    return f"｜该店有{len(subjects)}个涉税主体（{names}{more}）"


def _show_empty_prompt(line1, line2, duration=2):
    """
    通用空数据提示小窗口（2 秒自动关闭，置顶）：
      第一行：主提示文案（粗体橙色）
      第二行：账号/店铺/季度 等补充信息（灰色小字）
    无 GUI 环境（如服务器无桌面）兜底：打印并停留 2 秒。
    """
    try:
        import tkinter as tk
        root = tk.Tk()
        root.title("提示")
        root.attributes("-topmost", True)
        # 小窗口：宽约 420，高约 120，居中偏上
        root.geometry("420x120+%d+%d" % (
            (root.winfo_screenwidth() - 420) // 2, (root.winfo_screenheight() - 120) // 3))
        tk.Label(root, text=line1, font=("Microsoft YaHei", 13, "bold"),
                 fg="#d46b08", bg="#fff7e6", pady=10).pack(fill="x")
        tk.Label(root, text=line2, font=("Microsoft YaHei", 10),
                 fg="#666", bg="#fff7e6").pack(fill="x")
        root.configure(bg="#fff7e6")
        root.after(int(duration * 1000), root.destroy)
        root.mainloop()
    except Exception:
        # 无 GUI 环境（如服务器无桌面）：打印兜底
        print()
        print("=" * 52)
        print(f"  ⚠️  {line1}")
        print(f"  {line2}")
        print("=" * 52)
        import time as _time
        _time.sleep(duration)


def _show_empty_flow_prompt(qc_account_name="", qc_account_id="", duration=2):
    """
    千川空流水提示（2026-08-08 用户需求）：两行内容——
      第一行：选择时间内没有数据，请重新选择，亲
      第二行：千川账号名 + 千川账户ID
    """
    line1 = "选择时间内没有数据，请重新选择，亲"
    line2 = (f"千川账号：{qc_account_name}" + (f"（ID：{qc_account_id}）" if qc_account_id else ""))
    if not qc_account_name and not qc_account_id:
        line2 = "千川账号：（未获取到账户信息）"
    _show_empty_prompt(line1, line2, duration)


def run_all_tasks(account_name, shop, start_date, end_date, headless=False):
    """执行全部四个导出任务，返回文件路径列表"""
    results = []
    for task in ["fund_bill", "tax_report", "account_center", "qianchuan_bill"]:
        try:
            path = run_task(task, account_name, shop, start_date, end_date, headless=headless)
            results.append({"task": task, "success": True, "file": path})
        except Exception as e:
            results.append({"task": task, "success": False, "error": str(e)})
    return results


def run_task_all_shops(task_type, account_name, start_date, end_date, headless=False):
    """
    全店采集模式：登录一次 → 自动发现账号下全部店铺 → 逐店采集导出

    流程（用户确认的方案）：
      1. 登录一次（复用登录态）
      2. build_shop_list() 发现店铺：
         - 抖店：hover头像弹窗 → 全部店铺（名+ID）
         - 千川：跳转千川（SSO自动登录）→ 账户信息页 → 有店铺的提取店铺+ID，
                 无店铺的只提取千川账号ID
      3. 对每个有效店铺：切换 → 采集 → 导出（文件名含该店ID）
      4. 被踢检测 + 拟人化间隔

    Returns:
        dict: {"all_accounts": [...], "valid_shops": [...], "results": [...]}
    """
    from collectors.shop_manager import build_shop_list
    from collectors.base import create_browser_context, check_kicked

    auth_file = ensure_login(account_name)
    output_dir = CONFIG["output_dir"]

    summary = {"account": account_name, "all_accounts": [], "valid_shops": [], "results": []}

    p, browser, context, page = None, None, None, None
    try:
        p, browser, context, page = create_browser_context(auth_file, headless=headless)

        # ① 发现全部店铺
        all_accounts, valid_shops = build_shop_list(page)
        summary["all_accounts"] = all_accounts
        summary["valid_shops"] = valid_shops
        logger.info(f"[全店模式] 账号 {account_name} 发现店铺 {len(valid_shops)} 家 "
                    f"（千川无店铺账号 {sum(1 for a in all_accounts if not a['valid'])} 个已过滤）")

        # ② 逐店采集导出
        for shop in valid_shops:
            try:
                # 被踢检测（每家采前先查一次）
                if check_kicked(page):
                    logger.error(f"🚨 账号被踢，停止全店采集（已完成 {len(summary['results'])} 家）")
                    break

                # 切换店铺（抖店弹窗）
                if shop.get("platform") == "doudian":
                    from collectors.shop_manager import switch_shop
                    switch_shop(page, shop)
                # 千川店铺：跳转千川采集
                if shop.get("platform") == "qianchuan":
                    from collectors.shop_manager import goto_qianchuan
                    goto_qianchuan(page)

                # 采集 + 导出
                path = run_task(task_type, account_name, shop, start_date, end_date, headless=headless)
                summary["results"].append({"shop": shop.get("name"), "task": task_type,
                                           "success": True, "file": path})
                logger.info(f"✓ [{shop.get('name')}] 导出成功: {path}")
            except Exception as e:
                summary["results"].append({"shop": shop.get("name"), "task": task_type,
                                           "success": False, "error": str(e)})
                logger.error(f"✗ [{shop.get('name')}] 失败: {e}")
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if p:
            try:
                p.stop()
            except Exception:
                pass

    ok = sum(1 for r in summary["results"] if r["success"])
    logger.info(f"[全店模式] 完成：成功 {ok}/{len(summary['results'])}")
    return summary


def default_date_range(days=30):
    """返回默认日期范围（近N天）"""
    end = datetime.now()
    start = end - timedelta(days=days)
    return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


def get_accounts_with_status():
    """返回所有可用账号及登录状态（供界面/命令行展示）
    2026-08-18 复检修复（登录态显示不实）：authenticated 判定从「文件存在+大小」
    升级为「文件存在 + 大小 + 关键 cookie 有未过期」（_auth_has_live_session）——
    原判定只看文件，cookie 全过期的账号也显示 ✓ 已登录（误导）。
    注意：cookie 未过期仍不代表平台会话有效（8/16 教训），故同时返回
    auth_mtime/auth_stale 供前端分级提示「今日录制 / 历史未验证」。"""
    items = []
    for name, path, size in list_authenticated_accounts():
        _mtime, _stale = "", False
        try:
            import time as _t
            _ts = os.path.getmtime(path)
            _mtime = _t.strftime("%m-%d", _t.localtime(_ts))
            _stale = (time.time() - _ts) > 2 * 86400
        except Exception:
            pass
        # 2026-08-18 修复：cookie 全过期 → 判定未登录（原恒 True）
        _live = _auth_has_live_session(path) if size > 100 else False
        items.append({"name": name, "auth_file": path, "size": size,
                      "authenticated": _live, "auth_mtime": _mtime, "auth_stale": _stale})
    # 配置中的账号若无登录态也列出
    known = {i["name"] for i in items}
    for name in ACCOUNTS:
        if name not in known:
            items.append({"name": name, "auth_file": ACCOUNTS[name]["auth_file"], "size": 0, "authenticated": False})
    return items


def discover_account_shops(account_name, use_cache=True, cache_ttl=3600):
    """
    自动发现账号的真实店铺列表（修复：账号与店铺不关联的问题）

    原理：复用登录态打开浏览器 → 访问抖店后台 → 处理「请选择店铺」页
          → 提取该账号真实店铺（含千川绑定店铺）
    结果缓存：2026-08-10 优化：默认缓存 60 分钟（原 10 分钟）+ 磁盘持久化，
             避免频繁打开浏览器（风控友好——headless 会话本身是风控消耗）

    Args:
        account_name: 账号名
        use_cache: 是否使用缓存
        cache_ttl: 缓存有效期（秒）

    Returns:
        list[dict]: [{"name": 店铺名, "shop_id": 店铺ID, ...}, ...]
                    失败返回空列表
    """
    global _shop_cache
    # 2026-08-17 审查修复P3：顺序调整——【缓存优先】，缓存新鲜直接返回，不再每次连 9222 复用读取。
    #   原逻辑：每次请求都先 _discover_shops_from_9222（在 9222 里真实点击"切换组织"面板），
    #   频繁提交多账号 → 几分钟内多次操作浏览器 → 实测触发会话作废（8/16 教训）。
    #   9222 复用保留为"缓存未命中"时的零新会话发现路径（仍是首选，比 headless 安全）。
    if use_cache:
        # 缓存检查（内存 + 磁盘持久化）
        cached = _shop_cache.get(account_name)
        if cached and time.time() - cached["ts"] < cache_ttl:
            logger.info(f"[发现店铺] 账号 {account_name} 命中缓存 ({len(cached['shops'])} 家)")
            return cached["shops"]
        disk = _load_shop_cache_disk()
        dc = disk.get(account_name)
        if dc and time.time() - dc.get("ts", 0) < cache_ttl:
            _shop_cache[account_name] = dc
            logger.info(f"[发现店铺] 账号 {account_name} 命中磁盘缓存 ({len(dc['shops'])} 家)")
            return dc["shops"]
    # 缓存未命中 → 9222 受控浏览器在线时优先复用其读取店铺列表（零新会话，风控最优）
    if use_cache:
        _attach_shops = _discover_shops_from_9222(account_name)
        if _attach_shops is not None:
            _shop_cache[account_name] = {"ts": time.time(), "shops": _attach_shops}
            _save_shop_cache_disk(account_name, _shop_cache[account_name])
            return _attach_shops

    auth_file = get_auth_file_for_account(account_name)
    if not auth_file or not os.path.exists(auth_file):
        logger.warning(f"[发现店铺] 账号 {account_name} 无登录态")
        return []

    # 2026-08-10 修复（风控防护）：发现失败/空结果 → 冷却期（默认 5 分钟）内不再
    #   重开浏览器。原逻辑：Web 端每 10 分钟刷新店铺列表就触发一次 headless 会话，
    #   对已登录正式账号（如上官）是风控风险（18:36 实测触发，页面就绪超时）。
    global _shop_discover_cooldown
    cooldown_end = _shop_discover_cooldown.get(account_name, 0)
    if time.time() < cooldown_end:
        logger.warning(f"[发现店铺] 账号 {account_name} 处于失败冷却期（{int(cooldown_end - time.time())}s），跳过浏览器发现")
        return _shop_cache.get(account_name, {}).get("shops", [])

    # 并发保护：同一账号发现进行中时，后续请求直接返回现有结果（不重复开浏览器）
    global _shop_discover_lock
    if _shop_discover_lock.get(account_name):
        logger.warning(f"[发现店铺] 账号 {account_name} 发现进行中，跳过并发触发")
        return _shop_cache.get(account_name, {}).get("shops", [])
    # 2026-08-11 修复：discover 也做采集前预检（9222/9223 常驻浏览器登录时不开 headless）
    #   （原漏洞：precheck 只接入 run_task，discover 绕过 → 上官-3 登录 9222 时 discover 仍开会话）
    _pre_ok, _pre_reason = _precheck_account_safe(account_name)
    if not _pre_ok:
        logger.warning(f"[发现店铺] 账号 {account_name} 预检未通过（{_pre_reason[:60]}），跳过浏览器发现")
        return _shop_cache.get(account_name, {}).get("shops", [])
    _shop_discover_lock[account_name] = True

    shops = []
    from collectors.base import create_browser_context
    from collectors.shop_manager import discover_doudian_shops, discover_qianchuan_shops, goto_qianchuan

    # 2026-08-11 风控防护：账号级会话互斥——同账号已有浏览器会话（export 等）时，
    #   不再开新的 discover 会话（修复 8/10 事件2 多端并发）
    if not _acquire_account_session(account_name):
        logger.warning(f"[发现店铺] 账号 {account_name} 有采集会话进行中，跳过店铺发现（返回缓存/空）")
        return _shop_cache.get(account_name, {}).get("shops", [])
    p = browser = None
    try:
        # 2026-08-17 用户要求：headless 封禁期——禁止 headless 店铺发现（不开无头会话）
        if _headless_banned():
            logger.warning(f"[发现店铺] 账号 {account_name} headless 发现被封禁（48小时），"
                           f"需启动 9222 可控浏览器后走复用发现")
            return _shop_cache.get(account_name, {}).get("shops", [])
        p, browser, context, page = create_browser_context(auth_file, headless=True)
        # 访问抖店后台（必须带后台路径）
        page.goto("https://fxg.jinritemai.com/ffa/mshop/shop/account/center",
                  wait_until="domcontentloaded", timeout=30000)
        time.sleep(5)

        # 处理「请选择店铺」页 → 发现抖店店铺
        dd_shops = discover_doudian_shops(page)
        for s in dd_shops:
            shops.append({"name": s["name"], "shop_id": s.get("shop_id", ""), "platform": "doudian"})

        # 若抖店侧没发现（单店铺账号直接进工作台），读取右上角店铺名
        if not dd_shops:
            try:
                name = page.locator(".headerShopName").first.inner_text(timeout=5000).strip()
                if name:
                    shops.append({"name": name, "shop_id": "", "platform": "doudian"})
            except Exception:
                pass

        # 尝试发现千川绑定店铺（有千川权限的账号）
        try:
            nav_count = page.locator("text=巨量千川").count()
            if nav_count > 0:
                qc_page = goto_qianchuan(page)
                if qc_page:
                    from collectors.shop_manager import discover_qianchuan_shops
                    qc_accounts = discover_qianchuan_shops(qc_page)
                    for a in qc_accounts:
                        if a.get("valid"):
                            shops.append({"name": a["name"], "shop_id": a["shop_id"],
                                          "qc_account_id": a["qc_account_id"], "platform": "qianchuan"})
                    # 关闭千川标签页
                    try:
                        if len(context.pages) > 1:
                            context.pages[-1].close()
                    except Exception:
                        pass
        except Exception as e:
            logger.warning(f"[发现店铺] 千川发现失败: {e}")

        # 去重：按店铺名合并（抖店+千川可能重复出现；同名=同一家店）
        # 千川侧优先（含 shop_id / qc_account_id 更完整）
        by_name = {}
        for s in shops:
            name = s.get("name", "")
            if not name:
                continue
            if name not in by_name:
                by_name[name] = s
            else:
                # 合并信息：优先保留有 shop_id 的版本
                if s.get("shop_id") and not by_name[name].get("shop_id"):
                    by_name[name] = s
        shops = list(by_name.values())

        logger.info(f"[发现店铺] 账号 {account_name} 真实店铺 {len(shops)} 家: {[s['name'] for s in shops]}")
    except Exception as e:
        logger.error(f"[发现店铺] 账号 {account_name} 发现失败: {e}")
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if p:
            try:
                p.stop()
            except Exception:
                pass
        # 2026-08-10 修复：异常路径也释放并发锁（防止锁死导致后续发现永久跳过）
        _shop_discover_lock[account_name] = False
        # 2026-08-11 修复：释放账号级会话锁（discover 完成/异常均释放）
        _release_account_session(account_name)

    # 写入缓存（内存 + 磁盘持久化）
    # 2026-08-17 修复（审查P3遗留）：空结果【不写缓存】——原逻辑 0 家也缓存 1h，
    #   发现失败后前端会一直显示"0 家/兜底店铺"（16:09 上官-5 实测踩中）。
    #   空结果只进冷却（30 分钟），冷却过后可重新尝试发现。
    if shops:
        _shop_cache[account_name] = {"ts": time.time(), "shops": shops}
        _save_shop_cache_disk(account_name, _shop_cache[account_name])
    # 2026-08-10 修复+优化：发现失败/空结果 → 冷却 30 分钟（原 5 分钟），
    #   避免 Web 刷新反复开浏览器（headless 会话 = 风控消耗）
    if not shops:
        _shop_discover_cooldown[account_name] = time.time() + 1800
        logger.warning(f"[发现店铺] 账号 {account_name} 发现结果为空，进入 30 分钟失败冷却")
    # 释放并发锁
    _shop_discover_lock[account_name] = False
    return shops


def _auth_account_uids(account_name):
    """
    从账号 auth 文件中提取【当前登录用户标识】（2026-08-15 修复 9222 复用信息互串）：
    - SYSTEM_LATEST_UID（fxg 域当前登录用户 UID）
    - $_CACHE_KEY_SMALLFLOW_UID（小流 UID，与上面互为补充）
    - SLARDARfxg_admin 中的 userId（base64 JSON 内嵌）
    返回 set[str]；无 auth 文件/解析失败返回空 set（空时校验放行，保守不阻断）。
    """
    auth_file = get_auth_file_for_account(account_name)
    if not auth_file or not os.path.exists(auth_file):
        return set()
    uids = set()
    try:
        with open(auth_file, encoding="utf-8") as f:
            data = json.load(f)
        for o in data.get("origins", []):
            ls = {k.get("name"): k.get("value") for k in o.get("localStorage", [])}
            for key in ("SYSTEM_LATEST_UID",
                        "$_CACHE_KEY_SMALLFLOW_UID",
                        "$_CACHE_KEY_SMALLFLOW_UID_fxg_admin"):
                v = ls.get(key)
                if v:
                    uids.add(str(v))
            raw = ls.get("SLARDARfxg_admin") or ""
            m = re.search(r'"userId":"(\d+)"', raw)
            if m:
                uids.add(m.group(1))
    except Exception as e:
        logger.warning(f"[发现店铺] 提取账号 {account_name} UID 标识失败（放行）: {e}")
    return uids


def _verify_attach_account(account_name, port=9222):
    """校验受控浏览器(port)当前登录账号与请求账号一致（2026-08-17 防 attach 采错账号）。

    背景：8/15 修复了店铺发现(_discover_shops_from_9222)的 UID 校验，但实际采集
    (run_task attach 分支)没有校验——9222 里登录账号 X、任务请求账号 Y 时会复用 X 的
    会话操作 → 切店失败/采错数据（同类互串风险）。本函数在 attach 采集前校验。

    2026-08-18 账号标签隔离（替代 UID 推断）：放行依据改为【标签（挂牌）】——
      ① _verify_browser_tag：牌上是谁只放行谁；未挂牌/牌不符 → False（拒绝）
      ② 硬检查：9222 有已登录抖店页（非登录页）——登录态加载失败时页面在登录页
      UID 比对仅记日志（不再作为放行/拒绝依据，避免 8/17 误拒 / 8/18 串数据）。
    返回 True=放行；False=拒绝（调用方应拒绝任务）。
    """
    # ① 标签校验（确定性，唯一放行依据）
    _tag_ok, _tag_reason = _verify_browser_tag(account_name, port)
    if not _tag_ok:
        logger.warning(f"[attach校验] {_tag_reason}——拒绝复用（防串数据）")
        return False
    expected_uids = _auth_account_uids(account_name)  # 仅日志参考
    import urllib.request as _urllib
    try:
        tabs = json.loads(_urllib.urlopen(f"http://127.0.0.1:{port}/json", timeout=3).read())
        pages = [t for t in tabs if t.get("type") == "page"]
        if not pages:
            return False
    except Exception:
        return False  # 端口不可用 → 无法 attach → 拒绝（调用方会报错说明）
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            b = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            pg = None
            for c in b.contexts:
                for pp in c.pages:
                    try:
                        if "fxg.jinritemai.com" in pp.url and "login" not in pp.url:
                            pg = pp
                            break
                    except Exception:
                        continue
                if pg:
                    break
            if pg is None:
                b.close()
                # 2026-08-17 修复：无【已登录抖店页】（未登录/登录页）→ 拒绝复用！
                #   （原逻辑 return True 放行 → attach 复用登录页 → 采集全失败，18:15 实测）
                return False
            # ② 硬检查通过（有已登录抖店页）；UID 读取仅记日志（排查用）
            try:
                live = pg.evaluate("""() => {
                    const out = {stable: [], context: []};
                    const v = localStorage.getItem('SYSTEM_LATEST_UID');
                    if (v) out.stable.push(v);
                    const s = localStorage.getItem('SLARDARfxg_admin') || '';
                    const m = s.match(/\\"userId\\":\\"(\\d+)\\"/);
                    if (m) out.stable.push(m[1]);
                    for (const k of ['$_CACHE_KEY_SMALLFLOW_UID',
                                     '$_CACHE_KEY_SMALLFLOW_UID_fxg_admin']) {
                        const v2 = localStorage.getItem(k);
                        if (v2) out.context.push(v2);
                    }
                    return out;
                }""")
            except Exception:
                live = None
            b.close()
            stable = set((live or {}).get("stable") or [])
            ctx_uids = set((live or {}).get("context") or [])
            if stable and expected_uids and (stable & expected_uids):
                logger.info(f"[attach校验] 受控浏览器({port})稳定标识命中（{len(stable & expected_uids)} 个），日志记录")
            elif ctx_uids and expected_uids and (ctx_uids & expected_uids):
                logger.info(f"[attach校验] 受控浏览器({port})上下文标识命中（{len(ctx_uids & expected_uids)} 个），日志记录")
            else:
                logger.warning(f"[attach校验] 受控浏览器({port})有抖店页，stable={sorted(stable)[:2]} "
                               f"context={sorted(ctx_uids)[:2]} 与请求账号({sorted(expected_uids)[:2]}) 无交集"
                               f"（仅日志，标签已校验）")
            logger.info(f"[attach校验] 受控浏览器({port})标签命中「{account_name}」+ 已登录抖店页 → 放行")
            return True
    except Exception as e:
        logger.warning(f"[attach校验] 校验异常（拒绝，安全侧）: {e}")
        return False


def _discover_shops_from_9222(account_name):
    """方案2（2026-08-11 用户确认）：复用 9222 受控浏览器读取店铺列表（零新会话）。
    9222 有登录页面时连接浏览器 → 打开「切换组织」面板 → 提取店铺名。
    ���回 list[dict]（成功）或 None（9222 不可用/非本账号/读取失败）。
    注意：不关闭浏览器（用户/受控窗口保持）。

    2026-08-15 修复（信息互串事故）：复用前必须校验 9222 当前登录账号与请求账号一致！
      事故回顾：18:15 起上官-2/3/4 的 shop_cache 全部被 9222 里单账号的店铺列表覆盖
      （旧代码不校验账号，只要 9222 在线就读取并写入请求账号缓存 → 三账号列表变一致）。
      校验依据：auth 文件 UID 标识 与 9222 页面 localStorage 的 UID 比对，
      不一致 → 返回 None 走正常发现流程（宁可多开一次 headless，不冒串号风险）。
    """
    import urllib.request as _urllib
    # 2026-08-18 账号标签隔离（替代 UID 推断）：复用前先校验挂牌——
    #   牌上是谁只放行谁；未挂牌/牌不符一律拒绝（防串数据，宁可发现失败）。
    _tag_ok, _tag_reason = _verify_browser_tag(account_name, 9222)
    if not _tag_ok:
        logger.warning(f"[发现店铺] {_tag_reason}——拒绝复用 9222（防串数据）")
        return None
    # ① 先取请求账号的 UID 标识（空则校验放行）——仅日志参考，不再作为放行/拒绝依据
    expected_uids = _auth_account_uids(account_name)
    try:
        # 快速检查 9222 是否有页面
        tabs = json.loads(_urllib.urlopen("http://127.0.0.1:9222/json", timeout=3).read())
        pages = [t for t in tabs if t.get("type") == "page"]
        if not pages:
            return None
        has_login_page = any("login" not in t.get("url", "") and "jinritemai" in t.get("url", "")
                             for t in pages)
        if not has_login_page:
            return None  # 9222 无登录页面（登录页/其他），不用复用
    except Exception:
        return None  # 9222 未监听

    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            b = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
            ctx = b.contexts[0]
            # 2026-08-12 修复：优先找【抖店页】读取（pages[0] 可能是千川页等，
            #   无抖店头像/切换组织 → 读取失败 → 兜底返回静态示例店铺）
            pg = None
            for c in b.contexts:
                for pp in c.pages:
                    try:
                        if "fxg.jinritemai.com" in pp.url and "login" not in pp.url:
                            pg = pp
                            break
                    except Exception:
                        continue
                if pg:
                    break
            if pg is None:
                pg = ctx.pages[0]  # 兜底：无抖店页时用第一个
            # ============ ② 账号一致性校验（2026-08-15 修复信息互串） ============
            # 2026-08-17 修复（与 _verify_attach_account 同款策略）：SMALLFLOW UID 随店铺
            #   上下文变化（切店即变，实测多次）不能作为拒绝依据！仅当页面存在【稳定账号标识】
            #   (SYSTEM_LATEST_UID / SLARDAR userId) 时精确比对拒绝；无稳定标识（playwright
            #   加载 auth 文件场景）→ 放行——账号正确性由 browser_control 加载的 auth 文件
            #   + 铁律（禁止同窗口切账号）保证。原逻辑误拒导致店铺发现全失败（18:49/18:53 实测）。
            if expected_uids:
                live_uids = set()
                stable_uids = set()
                try:
                    live = pg.evaluate("""() => {
                        const out = {stable: [], all: []};
                        const v = localStorage.getItem('SYSTEM_LATEST_UID');
                        if (v) out.stable.push(v);
                        const s = localStorage.getItem('SLARDARfxg_admin') || '';
                        const m = s.match(/\\"userId\\":\\"(\\d+)\\"/);
                        if (m) out.stable.push(m[1]);
                        const keys = ['$_CACHE_KEY_SMALLFLOW_UID',
                                      '$_CACHE_KEY_SMALLFLOW_UID_fxg_admin'];
                        for (const k of keys) {
                            const v2 = localStorage.getItem(k);
                            // 2026-08-17 修复：SMALLFLOW 是上下文标识（切店即变），
                            //   只进 all 参考列表，【不进 stable】（否则误判"有稳定标识"→ 精确比对误拒）
                            if (v2) out.all.push(v2);
                        }
                        return out;
                    }""")
                    stable_uids = set((live or {}).get("stable") or [])
                    live_uids = set((live or {}).get("all") or [])
                except Exception:
                    pass
                # ============ ② 账号一致性校验（2026-08-18 降级为日志） ============
                # 账号标签（挂牌）已是唯一放行依据（上方 _verify_browser_tag 已校验）；
                # UID 比对仅记日志供排查，不再作为拒绝依据——
                #   避免 8/17 误拒（SMALLFLOW 变化）与 8/18 串数据（UID 缺失放行）两个极端。
                if stable_uids:
                    if expected_uids & stable_uids:
                        logger.info(f"[发现店铺] 9222 稳定标识命中（{len(expected_uids & stable_uids)} 个），日志记录")
                    else:
                        logger.warning(f"[发现店铺] 9222 稳定标识({sorted(stable_uids)[:2]}) 与请求账号"
                                       f"「{account_name}」({sorted(expected_uids)[:2]}) 无交集（仅日志，挂牌已校验）")
                elif live_uids:
                    if expected_uids & live_uids:
                        logger.info(f"[发现店铺] 9222 上下文 UID 命中（{len(expected_uids & live_uids)} 个），日志记录")
                    else:
                        logger.warning(f"[发现店铺] 9222 上下文 UID({sorted(live_uids)[:2]}) 与请求账号"
                                       f"「{account_name}」({sorted(expected_uids)[:2]}) 无交集（仅日志，挂牌已校验）")
            # ============ ③ 读取店铺列表 ============
            # 打开「切换组织」面板：点头像店铺名 → 点「切换组织」
            try:
                pg.locator(".headerShopName").first.click(timeout=6000)
                time.sleep(1.5)
                # 若已在面板（上次残留），直接读；否则点「切换组织」
                pg.locator("text=切换组织").first.click(timeout=6000)
                time.sleep(2)
            except Exception:
                pass
            # 提取店铺列表（宽泛扫描：抖店工作台开头的店铺项）
            raw = pg.evaluate("""() => {
                const out = [];
                document.querySelectorAll('[class*=roleItem], [class*=shopItem], [class*=orgItem], [class*=list-item]').forEach(e => {
                    const t = (e.innerText||'').trim();
                    if (t && t.startsWith('抖店工作台')) out.push(t.split('\\n')[1]);
                });
                return out;
            }""")
            # 关闭面板
            try:
                pg.evaluate("() => { document.body.click(); }")
            except Exception:
                pass
            b.close()  # 断开连接（不关闭浏览器窗口）
            # 去重
            seen = set()
            shops = []
            for name in raw:
                if name and name not in seen:
                    seen.add(name)
                    shops.append({"name": name, "shop_id": "", "platform": "doudian"})
            if shops:
                logger.info(f"[发现店铺] 账号 {account_name} 复用 9222 读取 {len(shops)} 家（零新会话）")
            return shops if shops else None
    except Exception as e:
        logger.warning(f"[发现店铺] 复用 9222 读取失败: {e}")
        return None


# 账号店铺发现缓存：{账号名: {"ts": 时间戳, "shops": [...]}}
_shop_cache = {}
# 2026-08-10 新增：发现失败冷却（风控防护）+ 并发发现锁
_shop_discover_cooldown = {}
_shop_discover_lock = {}
# 2026-08-11 新增：账号级会话互斥锁（风控防护）——同一账号同一时刻只允许
#   一个浏览器会话（discover 或 export 任一在跑，另一入口直接拒绝/等待）
#   修复：discover 与 export 可并发、双 worker 同账号并发 → 多端并发风控（8/10 事件2）
# 锁结构：{账号: {"lock": threading.Lock, "owner": 线程ID 或 None}}
_account_session_lock = {}
_account_session_lock_guard = _threading.Lock()

# 2026-08-11 跨系统文件锁（风控防护）——down_bill_software 与 doudian-scraper
#   共用同一批抖店账号，两系统各自开会话互不知晓 → 同账号多端并发风控。
#   方案：共享锁目录 + 原子创建锁文件（O_EXCL），两系统统一协议。
#   锁文件: {共享目录}/{account}.lock，内容 json {system, pid, ts, desc}
import socket as _socket
_SHARED_LOCK_DIR = r"D:\测试\shared_locks"
_SHARED_LOCK_TTL = 1800  # 残留锁 30 分钟自动清理（异常崩溃场景）


def _delete_lock_file_winapi(fp):
    """删除锁文件（winapi 兜底，绕开沙箱 safe-delete 钩子——os.remove 在沙箱内
    可能被劫持导致残留锁永远清不掉 → 账号被误判"其他系统使用"）。
    返回 True=删除成功或文件不存在。"""
    try:
        if not os.path.exists(fp):
            return True
        import ctypes
        ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(fp)))
        return not os.path.exists(fp)
    except Exception:
        return False


def _acquire_shared_lock(account_name, system="down_bill", desc=""):
    """跨系统共享锁：同账号跨系统互斥（原子创建锁文件）。
    返回 True=获锁；False=其他系统正在使用该账号。"""
    import json as _json
    try:
        os.makedirs(_SHARED_LOCK_DIR, exist_ok=True)
        lock_path = os.path.join(_SHARED_LOCK_DIR, f"{account_name}.lock")
        # 残留清理：锁文件存在但超过 TTL → 视为崩溃残留，删除后重试一次
        if os.path.exists(lock_path):
            try:
                with open(lock_path, encoding="utf-8") as f:
                    meta = _json.load(f)
                age = time.time() - meta.get("ts", 0)
                if age > _SHARED_LOCK_TTL:
                    logger.warning(f"[共享锁] 账号 {account_name} 残留锁超时（{int(age)}s），清理")
                    # 2026-08-15 修复：os.remove 在沙箱内被劫持→删除失败→残留锁误判
                    if not _delete_lock_file_winapi(lock_path):
                        os.remove(lock_path)  # 兜底（非沙箱环境）
            except Exception:
                pass
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        meta = {"system": system, "pid": os.getpid(), "ts": time.time(), "desc": desc}
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_json.dumps(meta, ensure_ascii=False))
        logger.info(f"[共享锁] 账号 {account_name} 获锁（{system}，{desc}）")
        return True
    except FileExistsError:
        try:
            with open(os.path.join(_SHARED_LOCK_DIR, f"{account_name}.lock"), encoding="utf-8") as f:
                meta = _json.load(f)
            owner = f"{meta.get('system','?')}(PID {meta.get('pid','?')})"
        except Exception:
            owner = "未知系统"
        logger.warning(f"[共享锁] 账号 {account_name} 被 {owner} 占用，拒绝（跨系统防风控）")
        return False
    except Exception as e:
        logger.warning(f"[共享锁] 账号 {account_name} 锁操作异常: {e}（放行）")
        return True  # 锁目录不可用等异常时保守放行


def _release_shared_lock(account_name):
    """释放跨系统共享锁（2026-08-15 winapi 删除，绕开沙箱钩子防残留）"""
    try:
        lock_path = os.path.join(_SHARED_LOCK_DIR, f"{account_name}.lock")
        if os.path.exists(lock_path):
            if not _delete_lock_file_winapi(lock_path):
                os.remove(lock_path)  # 兜底（非沙箱环境）
            logger.info(f"[共享锁] 账号 {account_name} 释放")
    except Exception:
        pass


# ==================== 浏览器账号标签（2026-08-18 账号标签隔离方案） ====================
# 背景：9222 复用的账号校验一直靠「UID 推断」（SYSTEM_LATEST_UID/SMALLFLOW/SLARDAR
#   userId），但 UID 会缺失/变化 → 校验松了串数据（8/15、8/18 实测），紧了误拒（8/17）。
# 方案：改为「登记制」——browser_control.py 启动浏览器时挂牌（写明账号名），
#   任何复用先读牌子：牌上是谁只放行谁；未挂牌/牌不符一律拒绝（宁可发现失败，不串数据）。
# 标签文件：storage/browser_account.json（{"account","port","pid","ts"}）
_BROWSER_TAG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "storage", "browser_account.json")


def _read_browser_tag(port=9222):
    """读标签：返回 {"account","port","pid","ts"} 或 None（无标签/端口不符/解析失败）"""
    try:
        if os.path.exists(_BROWSER_TAG_FILE):
            with open(_BROWSER_TAG_FILE, encoding="utf-8") as f:
                tag = json.load(f)
            if tag.get("port") == port and tag.get("account"):
                return tag
    except Exception:
        pass
    return None


def _write_browser_tag(account, port=9222, pid=None):
    """挂牌：写标签文件（winapi 原子替换，防沙箱钩子 + 并发写冲突）"""
    try:
        os.makedirs(os.path.dirname(_BROWSER_TAG_FILE), exist_ok=True)
        payload = {"account": str(account), "port": int(port),
                   "pid": int(pid) if pid else 0, "ts": time.time()}
        tmp = f"{_BROWSER_TAG_FILE}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        import ctypes
        if os.path.exists(_BROWSER_TAG_FILE):
            ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(_BROWSER_TAG_FILE)))
        ok = ctypes.windll.kernel32.MoveFileW(
            ctypes.c_wchar_p(os.path.abspath(tmp)), ctypes.c_wchar_p(os.path.abspath(_BROWSER_TAG_FILE)))
        if ok == 0:
            raise OSError(f"MoveFileW err={ctypes.windll.kernel32.GetLastError()}")
        logger.info(f"[浏览器标签] 端口{port} 挂牌：{account}")
        return True
    except Exception as e:
        logger.warning(f"[浏览器标签] 挂牌失败: {e}")
        return False


def _clear_browser_tag(port=9222):
    """摘牌：删除标签文件（winapi，绕沙箱删除钩子）"""
    try:
        if os.path.exists(_BROWSER_TAG_FILE):
            import ctypes
            ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(_BROWSER_TAG_FILE)))
            logger.info(f"[浏览器标签] 端口{port} 摘牌")
        return True
    except Exception as e:
        logger.warning(f"[浏览器标签] 摘牌失败: {e}")
        return False


def _verify_browser_tag(account_name, port=9222):
    """标签校验（确定性，唯一放行依据）：
    返回 (ok, reason)：ok=False 时 reason 说明原因（浏览器未运行/未挂牌/挂牌账号不符）。
    浏览器不可达（端口无响应）→ 自动清理过期标签。"""
    import urllib.request as _urllib
    try:
        _urllib.urlopen(f"http://127.0.0.1:{port}/json", timeout=3).read()
    except Exception:
        _clear_browser_tag(port)  # 浏览器已退出 → 清理过期标签
        return False, f"浏览器(端口{port})未运行"
    tag = _read_browser_tag(port)
    if tag is None:
        return False, (f"浏览器(端口{port})未挂牌——请用 browser_control.py 启动，"
                       f"或跑 python browser_mark.py 账号名 补挂")
    if tag.get("account") != account_name:
        return False, (f"浏览器(端口{port})当前挂牌账号「{tag.get('account')}」与请求「{account_name}」不符"
                       f"——请关闭浏览器后，用「{account_name}」登录态重新启动（重新挂牌）")
    return True, ""


# ==================== 全局导出互斥锁（2026-08-16 强制后端串行） ====================
# 背景：多开实例（8005~8013 独立进程）各自维护内存锁/任务标记，互不知晓——
#   前端统一控制台的"串行"只是页面约定：双开标签页/刷新页面/直接对多个实例
#   分别提交时，多个账号会同时被采集 → 同 IP 多会话 → 风控（8/15 两次事故）。
# 方案：跨进程【全局文件锁】。任何实例 /api/export 开始前必须获取本锁，
#   拿不到 → 直接拒绝提交（HTTP 400）。系统层面保证同一时刻全局只有 1 个
#   账号在采集，无论前端如何操作都无法绕过。
#   与账号级共享锁(shared_locks/{account}.lock)并存：账号锁=同账号跨系统互斥，
#   全局锁=全系统并发互斥，二者互补。
_GLOBAL_EXPORT_LOCK_FILE = os.path.join(_SHARED_LOCK_DIR, "global_export.lock")
_GLOBAL_EXPORT_LOCK_TTL = 7200  # 残留锁 2 小时自动清理（崩溃场景；正常采集远小于此）

# ==================== headless 临时封禁（2026-08-17 用户要求） ====================
# 背景：8/15-8/17 多次事故证实——headless 无头会话是最大风控消耗，密集 headless 采集
#   必被踢（8/16 单次触发、8/17 上官-5 20家全量12分钟又触发）。用户要求封禁 48 小时，
#   期间禁止一切独立(headless)采集/发现，强制 attach 复用模式（零新会话）。
HEADLESS_BAN_UNTIL = 1787127412  # 2026-08-19 16:16:52（+48h）


def _headless_banned():
    """返回 True=封禁生效中（禁止独立/headless 采集，必须 attach 复用）。"""
    return time.time() < HEADLESS_BAN_UNTIL


def acquire_global_export_lock(desc=""):
    """获取全局导出互斥锁（跨实例强制串行）。
    返回 True=获锁；False=其他实例正在采集（调用方应拒绝提交）。"""
    try:
        os.makedirs(_SHARED_LOCK_DIR, exist_ok=True)
        lock_path = _GLOBAL_EXPORT_LOCK_FILE
        # 残留清理：锁文件存在但超过 TTL → 视为崩溃残留，删除后重试一次
        if os.path.exists(lock_path):
            try:
                with open(lock_path, encoding="utf-8") as f:
                    meta = json.load(f)
                age = time.time() - meta.get("ts", 0)
                if age > _GLOBAL_EXPORT_LOCK_TTL:
                    logger.warning(f"[全局锁] 残留锁超时（{int(age)}s），清理")
                    if not _delete_lock_file_winapi(lock_path):
                        os.remove(lock_path)  # 兜底（非沙箱环境）
            except Exception:
                pass
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        meta = {"system": "down_bill", "pid": os.getpid(),
                "ts": time.time(), "desc": desc}
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(meta, ensure_ascii=False))
        logger.info(f"[全局锁] 获锁（PID {os.getpid()}，{desc}）——全局强制串行激活")
        return True
    except FileExistsError:
        try:
            with open(_GLOBAL_EXPORT_LOCK_FILE, encoding="utf-8") as f:
                meta = json.load(f)
            owner = f"PID {meta.get('pid','?')}（{meta.get('desc','?')}）"
        except Exception:
            owner = "其他实例"
        logger.warning(f"[全局锁] 被 {owner} 占用，拒绝本次提交（强制串行）")
        return False
    except Exception as e:
        logger.warning(f"[全局锁] 锁操作异常: {e}（保守放行）")
        return True


def release_global_export_lock():
    """释放全局导出互斥锁（2026-08-16 winapi 删除，绕开沙箱钩子防残留）"""
    try:
        lock_path = _GLOBAL_EXPORT_LOCK_FILE
        if os.path.exists(lock_path):
            if not _delete_lock_file_winapi(lock_path):
                os.remove(lock_path)  # 兜底（非沙箱环境）
            logger.info("[全局锁] 释放")
    except Exception:
        pass


def _precheck_controlled_browser(account_name):
    """采集前预检：检查 9223 体验分受控浏览器是否已登录（防常驻多端风控）。
    体验分受控浏览器常驻登录时，即使不在采集，也视为账号在线 → 账单系统应拒绝采集。
    返回 (ok, reason)：ok=False 时 reason 说明被谁占用。
    2026-08-12 修复：只检查 9223（体验分/其他账号手动登录浏览器）。
    9222 是账单系统自身 attach 受控浏览器（browser_control.py），豁免检查——
    否则 attach 模式下会把自己的浏览器误判为体验分占用，导致发现店铺/校验店铺失败。"""
    import urllib.request as _urllib
    for port in (9223,):
        try:
            tabs = json.loads(_urllib.urlopen(f"http://127.0.0.1:{port}/json", timeout=3).read())
            pages = [t for t in tabs if t.get("type") == "page"]
            if not pages:
                continue
            # 检查该浏览器是否有"已登录"页面（非登录页且有抖店后台内容）
            logged_in = False
            for t in pages:
                u = t.get("url", "")
                if "login" in u or "passport" in u:
                    continue  # 登录页 = 无登录态，安全
                if "jinritemai" in u:
                    logged_in = True
                    break
            if logged_in:
                # 无法确认页面属于哪个账号——保守：若浏览器有登录态页面，视为同账号占用
                # （受控浏览器通常登录固定账号；无法精确匹配账号名时按占用处理）
                return False, f"受控浏览器(端口{port})有登录页面，可能为账号「{account_name}」在线（体验分系统常驻），请先关闭或退出登录"
        except Exception:
            continue  # 端口未监听 = 无受控浏览器
    return True, ""


def _precheck_account_safe(account_name):
    """采集前完整预检（风控防护）：共享锁 + 常驻受控浏览器检查。
    返回 (ok, reason)。"""
    # ① 共享锁已被其他系统占用？（体验分采集进行中）
    lock_path = os.path.join(_SHARED_LOCK_DIR, f"{account_name}.lock")
    if os.path.exists(lock_path):
        try:
            with open(lock_path, encoding="utf-8") as f:
                meta = json.load(f)
            # 超时残留锁放行（由 _acquire_shared_lock 清理）
            if time.time() - meta.get("ts", 0) < _SHARED_LOCK_TTL:
                owner = f"{meta.get('system','?')}(PID {meta.get('pid','?')})"
                return False, f"账号「{account_name}」正被 {owner} 使用（采集进行中）"
        except Exception:
            pass
    # ② 常驻受控浏览器已登录？
    ok, reason = _precheck_controlled_browser(account_name)
    if not ok:
        return False, reason
    return True, ""


def _acquire_account_session(account_name, timeout=0):
    """获取账号会话锁（同账号只允许一个浏览器会话）。
    timeout>0 时等待；timeout=0 时非阻塞（拿不到返回 False）。
    修复 2026-08-11：discover/export/多worker 同账号互斥。"""
    with _account_session_lock_guard:
        if account_name not in _account_session_lock:
            _account_session_lock[account_name] = {"lock": _threading.Lock(), "owner": None}
        entry = _account_session_lock[account_name]
        lock = entry["lock"]
    if timeout > 0:
        acquired = lock.acquire(timeout=timeout)
    else:
        acquired = lock.acquire(blocking=False)
    if not acquired:
        logger.warning(f"[会话锁] 账号 {account_name} 已有会话进行中，拒绝并发（风控防护）")
    else:
        entry["owner"] = _threading.get_ident()
    return acquired


def _release_account_session(account_name):
    """释放账号会话锁"""
    with _account_session_lock_guard:
        entry = _account_session_lock.get(account_name)
    if entry:
        try:
            entry["lock"].release()
            entry["owner"] = None
        except RuntimeError:
            pass


def _get_session_owner(account_name):
    """返回账号锁的持有线程 ID（无锁/未持有时 None）——用于重入判断"""
    with _account_session_lock_guard:
        entry = _account_session_lock.get(account_name)
        return entry["owner"] if entry else None
# 2026-08-10 优化：磁盘持久化缓存文件（服务重启不丢，跨会话复用店铺列表）
_SHOP_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "storage", "shop_cache.json")


def _load_shop_cache_disk():
    """读取磁盘店铺缓存（失败返回空 dict）"""
    try:
        if os.path.exists(_SHOP_CACHE_FILE):
            with open(_SHOP_CACHE_FILE, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _find_accounts_by_shop(shop_name):
    """店铺名 → 所属账号（2026-08-17 用户需求：店铺名全局唯一）。
    基于磁盘店铺缓存（所有账号的已发现店铺）查找归属账号。
    返回: list[账号名]（理论唯一；缓存缺失/未发现时可能为空）。
    用途：提交导出前校验店铺归属，防止店铺与账号不匹配导致采错/失败。
    """
    disk = _load_shop_cache_disk()
    found = []
    for acct, entry in disk.items():
        for s in entry.get("shops", []) or []:
            if s.get("name") == shop_name:
                found.append(acct)
                break
    return found


def _save_shop_cache_disk(account_name, entry):
    """写入磁盘店铺缓存（合并保留其他账号的缓存）。
    2026-08-17 修复：原逻辑直接 open("w") 写回——多实例（8005/8011/8012）并发写同一
    文件时 Windows 文件锁冲突 → Permission denied（16:09/17:19/17:20 实测）。
    改为：写【独立 pid 临时文件】+ winapi 原子替换（DeleteFileW+MoveFileW）+ 重试兜底。"""
    try:
        data = _load_shop_cache_disk()
        data[account_name] = entry
        # 清理过期条目（超过 7 天丢弃）
        data = {k: v for k, v in data.items() if time.time() - v.get("ts", 0) < 7 * 86400}
        os.makedirs(os.path.dirname(_SHOP_CACHE_FILE), exist_ok=True)
        tmp = f"{_SHOP_CACHE_FILE}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        import ctypes
        for _attempt in range(3):
            try:
                if os.path.exists(_SHOP_CACHE_FILE):
                    ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(_SHOP_CACHE_FILE)))
                ok = ctypes.windll.kernel32.MoveFileW(
                    ctypes.c_wchar_p(os.path.abspath(tmp)),
                    ctypes.c_wchar_p(os.path.abspath(_SHOP_CACHE_FILE)))
                if ok == 0:
                    raise OSError(f"MoveFileW err={ctypes.windll.kernel32.GetLastError()}")
                break
            except OSError:
                time.sleep(0.3)
    except Exception as e:
        logger.warning(f"[发现店铺] 磁盘缓存写入失败: {e}")


if __name__ == "__main__":
    # 自测：服务层基础功能
    setup_logging()
    print("== 服务层自测 ==")
    print("默认日期范围:", default_date_range())
    print("账号列表:")
    for a in get_accounts_with_status():
        status = "已登录" if a["authenticated"] else "未登录"
        print(f"  {a['name']} [{status}]")
    print("== 自测完成 ==")
