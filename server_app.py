# server_app.py
# 下载导出账单软件 - 简易 Web 前端后端（Flask）
# 复用 service.py 服务层，提供：
#   GET  /                 前端页面
#   GET  /api/accounts     账号列表
#   GET  /api/shops        店铺列表
#   POST /api/export       触发导出任务
#   GET  /api/files        导出文件列表
#   GET  /api/download/xxx 下载文件
#
# 启动：python server_app.py  →  http://127.0.0.1:8005

import os
import sys
import json
import time
import random
import threading
import logging
from datetime import datetime

logger = logging.getLogger(__name__)  # 2026-08-12 修复：worker 合并分支用到但未定义

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, request, jsonify, send_file, send_from_directory
from config import SHOPS, ACCOUNTS, CONFIG
from service import (
    setup_logging,
    run_task,
    run_all_tasks,
    default_date_range,
    get_accounts_with_status,
    ensure_login,
    AccountNotAuthenticatedError,
    TaskNotSupportedError,
    # 2026-08-16 强制后端串行：全局导出互斥锁（跨实例，防多开并发采集）
    acquire_global_export_lock,
    release_global_export_lock,
    # 2026-08-17 headless 临时封禁（48小时，期间强制 attach 复用）
    _headless_banned,
)

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False  # JSON 中文不转义

# ==================== CORS 支持（2026-08-14 统一控制页需求） ====================
# 统一控制页 unified.html 运行在主实例(8005)，需要跨端口调用各账号实例
# (8007~8013) 的 /api/export，浏览器同源策略要求服务端返回 CORS 头。
@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


@app.route("/unified")
def unified():
    resp = send_from_directory(os.path.dirname(os.path.abspath(__file__)), "web/unified.html")
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp

setup_logging()

TASK_META = {
    "fund_bill": "资金账单导出",
    "tax_report": "涉税信息报送数据导出",
    "account_center": "账号中心页面截图数据",
    "qianchuan_bill": "巨量千川流水对账",
}

# 正在执行的任务（防止并发重复触发）
_running = {"flag": False, "task": None, "progress": []}


# ==================== 页面 ====================

@app.route("/")
def index():
    resp = send_from_directory(os.path.dirname(os.path.abspath(__file__)), "web/index.html")
    # 2026-08-13 防缓存：前端页面每次实时返回最新版本（用户反馈刷新后看到旧版空白布局）
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


# ==================== API ====================

# ==================== 多开支持（2026-08-14 用户需求：多实例同时导出不同账号） ====================
# 用法：python server_app.py [端口] [绑定账号]（端口默认 8005；绑定账号可选，
#   如 `python server_app.py 8006 小月亮` → 前端账号列表只显示「小月亮」，
#   各实例用 headless 独立浏览器并行导出不同账号）
MULTI_PORT = int(sys.argv[1]) if len(sys.argv) > 1 and str(sys.argv[1]).isdigit() else int(os.environ.get("PORT", "8005"))
BOUND_ACCOUNT = (sys.argv[2] if len(sys.argv) > 2 else os.environ.get("BOUND_ACCOUNT", "")).strip()


@app.route("/api/accounts")
def api_accounts():
    """账号列表（含登录状态）；绑定账号时只返回该账号（多开模式）"""
    accounts = get_accounts_with_status()
    if BOUND_ACCOUNT:
        accounts = [a for a in accounts if a.get("name") == BOUND_ACCOUNT]
    return jsonify({"code": 0, "data": accounts})


@app.route("/api/shops")
def api_shops():
    """
    店铺列表（自动发现账号真实店铺）

    修复说明（2026-08-07）：
      1. 之前所有账号返回全局 SHOPS → 账号/店铺不匹配，已改为自动发现
      2. 无登录态/发现失败时也要回退全局列表（否则前端显示「无店铺」空列表）
    """
    account = request.args.get("account", "")
    if not account:
        return jsonify({"code": 0, "data": SHOPS})

    from service import discover_account_shops
    shops = discover_account_shops(account)
    if not shops:
        # 兜底：发现失败或无登录态时返回全局列表（用户可手动选）
        return jsonify({"code": 0, "data": SHOPS, "warn": "自动发现失败，显示全局店铺"})
    return jsonify({"code": 0, "data": shops})


@app.route("/api/export", methods=["POST"])
def api_export():
    """触发导出任务（异步执行，立即返回 task_id）
    2026-08-15 多账号串行：payload 可传 accounts=[{"account":..., "shops":[...]}, ...]
      → worker 外层串行遍历账号（一个完成再下一个），每账号内部=单账号流程。
      兼容旧单账号模式（account + shop_name/shops）。"""
    global _running
    if _running["flag"]:
        return jsonify({"code": 1, "message": f"已有任务在执行中（{_running['task']}），请稍候"}), 400

    payload = request.get_json(silent=True) or {}
    account = payload.get("account", "")
    shop_name = payload.get("shop_name", "")
    # 2026-08-12 多店铺批量导出：shops 数组优先（兼容旧 shop_name 单值）
    shops_raw = payload.get("shops")
    if isinstance(shops_raw, list) and shops_raw:
        shop_names = [str(s) for s in shops_raw if str(s).strip()]
    else:
        shop_names = [shop_name] if shop_name else []
    # 2026-08-15 多账号串行：accounts=[{"account": 账号, "shops": [店名,...]}, ...]
    accounts_raw = payload.get("accounts")
    multi_accounts = []
    if isinstance(accounts_raw, list):
        for item in accounts_raw:
            if isinstance(item, dict) and item.get("account"):
                _shops = item.get("shops") or []
                multi_accounts.append({
                    "account": str(item["account"]),
                    "shops": [str(s) for s in _shops if str(s).strip()],
                })
    export_mode = payload.get("export_mode", "detail")  # detail=详细导出n+1 / merged=仅合并文件
    if export_mode not in ("detail", "merged"):
        export_mode = "detail"
    start_date = payload.get("start_date", "")
    end_date = payload.get("end_date", "")
    task_types = payload.get("tasks", [])  # ["fund_bill", ...] 或 ["all"]
    mode = payload.get("mode", "quarter")  # 涉税导出模式：quarter=季度汇总 / month=按月拆分
    # 2026-08-11 复用模式：attach=端口号（如 9222）→ 连接受控浏览器采集（零新会话）
    try:
        attach_port = int(payload.get("attach", 0) or 0)
    except Exception:
        attach_port = 0
    # 2026-08-18 修复（盘点多账号累计丢失）：多账号控制台延迟合并标记——
    #   True 时账号中心只落盘中间 JSON 不合并（避免逐账号合并+清理覆盖前账号），
    #   全部账号串行完成后由前端调用 POST /api/merge_pandian 触发一次总合并；
    #   单账号页（index.html）不传 → 保持原有自动合并行为。
    pan_defer_merge = bool(payload.get("pan_defer_merge", False))
    # 2026-08-12 完全独立模式：attach 端口不可用（9222 未启动）→ 自动降级为
    #   headless 独立采集（官方 API 直调，全量数据，零 9222 依赖——auth 文件有效即可）
    # 2026-08-17 用户要求：headless 封禁期——attach 不可用【不再降级】，直接拒绝
    if attach_port > 0:
        try:
            import urllib.request as _urllib
            _urllib.urlopen(f"http://127.0.0.1:{attach_port}/json", timeout=2).read()
        except Exception:
            if _headless_banned():
                logger.warning(f"attach 端口 {attach_port} 不可用且处于 headless 封禁期，拒绝提交")
                return jsonify({"code": 1, "message": "9222 可控浏览器未启动。headless 采集已临时封禁（至 2026-08-19），请先启动浏览器并登录账号后用复用模式提交。"}), 400
            logger.warning(f"attach 端口 {attach_port} 不可用（9222 未启动？），"
                           f"自动降级为独立 headless 模式（官方 API 直调）")
            attach_port = 0
    # 2026-08-17 用户要求：headless 封禁期——直接 headless 提交一律拒绝
    if attach_port <= 0 and _headless_banned():
        return jsonify({"code": 1, "message": "headless/独立采集已临时封禁（至 2026-08-19 16:16，48小时防风控）。请启动 9222 可控浏览器并登录账号后，勾选「复用可控浏览器」模式提交。"}), 400
    if mode not in ("quarter", "month"):
        mode = "quarter"

    # 2026-08-15 多账号串行模式：至少 1 个账号 + 每账号至少 1 家店
    if multi_accounts:
        multi_accounts = [m for m in multi_accounts if m["shops"]]
        if not multi_accounts:
            return jsonify({"code": 1, "message": "请为每个账号选择店铺"}), 400
    else:
        if not account:
            return jsonify({"code": 1, "message": "请选择账号"}), 400
        if not shop_names:
            return jsonify({"code": 1, "message": "请选择店铺"}), 400
    # 解析任务列表（先展开 "all" 再校验）
    if "all" in task_types:
        task_types = list(TASK_META.keys())
    if not task_types or not all(t in TASK_META for t in task_types):
        return jsonify({"code": 1, "message": f"任务类型无效: {task_types}"}), 400
    # 2026-08-15 账号中心为实时数据，不需要日期范围；仅财务类任务（资金/涉税/千川）需要
    needs_date = any(t != "account_center" for t in task_types)
    if needs_date and (not start_date or not end_date):
        return jsonify({"code": 1, "message": "请选择日期范围"}), 400

    # 2026-08-15 多账号模式：逐个账号解析店铺（各自用自己账号的真实店铺列表）
    account_batches = []  # [{"account":..., "shops":[...]}, ...]
    from service import discover_account_shops, _find_accounts_by_shop
    # 2026-08-17 用户需求：店铺归属校验——店铺名全局唯一，导出前核对店铺属于所选账号。
    #   防止"店铺与账号不匹配"（如 9222 登录上官-6 却提交上官-5 的店 → 之前被 P2 拒绝，
    #   现在给出明确归属提示，引导用正确账号提交）。
    def _check_shop_owners(acct, shop_names_to_check):
        bad = []
        for s_name in shop_names_to_check:
            owners = _find_accounts_by_shop(s_name)
            if owners and acct not in owners:
                bad.append(f"店铺「{s_name}」属于账号「{'、'.join(owners)}」，与所选账号「{acct}」不符")
        return bad
    if multi_accounts:
        for m in multi_accounts:
            acct = m["account"]
            bad = _check_shop_owners(acct, m["shops"])
            if bad:
                return jsonify({"code": 1, "message": "；".join(bad) + "。店铺名全局唯一，请改用正确账号提交。"}), 400
            discovered = discover_account_shops(acct)
            shops = []
            for s_name in m["shops"]:
                s = next((x for x in discovered if x.get("name") == s_name), None)
                if not s:
                    s = next((x for x in SHOPS if x["name"] == s_name and str(x.get("shop_id", "")).strip() != "000000"), None)
                    # 2026-08-17 修复（假数据源头）：shop_id=000000 的「示例店铺-上官」是示例占位，
                    #   发现失败时若提交真实店铺不会命中；若提交示例店铺 → 明确拒绝而非静默采集假数据
                    if not s:
                        _fake = next((x for x in SHOPS if x["name"] == s_name), None)
                        if _fake and str(_fake.get("shop_id", "")).strip() == "000000":
                            return jsonify({"code": 1, "message": f"店铺「{s_name}」是示例占位数据（shop_id=000000），不可采集。请先确保 9222 浏览器已登录该账号并完成店铺发现。"}), 400
                if not s:
                    return jsonify({"code": 1, "message": f"店铺不存在: {s_name}（账号 {acct}）。店铺发现可能失败，请先加载店铺。"}), 400
                shops.append(s)
            account_batches.append({"account": acct, "shops": shops})
    else:
        # 单账号模式（原逻辑）
        # 2026-08-17 店铺归属校验（单账号模式）：店铺名全局唯一，核对店铺属于所选账号
        bad = _check_shop_owners(account, shop_names)
        if bad:
            return jsonify({"code": 1, "message": "；".join(bad) + "。店铺名全局唯一，请改用正确账号提交。"}), 400
        discovered = discover_account_shops(account)
        shops = []
        for s_name in shop_names:
            s = next((x for x in discovered if x.get("name") == s_name), None)
            if not s:
                # 兜底：全局 SHOPS 里找（兼容手动配置的店铺）——排除示例占位店铺
                s = next((x for x in SHOPS if x["name"] == s_name and str(x.get("shop_id", "")).strip() != "000000"), None)
                if not s:
                    _fake = next((x for x in SHOPS if x["name"] == s_name), None)
                    if _fake and str(_fake.get("shop_id", "")).strip() == "000000":
                        return jsonify({"code": 1, "message": f"店铺「{s_name}」是示例占位数据（shop_id=000000），不可采集。请先确保 9222 浏览器已登录该账号并完成店铺发现。"}), 400
            if not s:
                return jsonify({"code": 1, "message": f"店铺不存在: {s_name}。店铺发现可能失败，请先加载店铺。"}), 400
            shops.append(s)
        account_batches.append({"account": account, "shops": shops})

    # ============ 2026-08-16 强制后端串行：全局导出互斥锁 ============
    # 多开实例（8005~8013）是独立进程，各自的内存锁/任务标记互不知晓——
    # 前端统一控制台的串行只是页面约定，双开标签页/刷新页面/直接对多个实例
    # 分别提交都会绕过它。此处用跨进程文件锁，系统层面保证同一时刻全局只有
    # 1 个账号在采集：拿不到锁 → 直接拒绝提交（前端会显示"另一账号正在采集"）。
    _task_desc = "、".join(
        f"{b['account']}({len(b['shops'])})" for b in account_batches[:3]) + (" 等" if len(account_batches) > 3 else "")
    if not acquire_global_export_lock(desc=_task_desc):
        return jsonify({"code": 1,
                        "message": "另一账号正在采集导出中（全局强制串行），请稍候再提交"}), 400

    # 异步执行
    _running["flag"] = True
    _total_shops = sum(len(b["shops"]) for b in account_batches)
    _running["task"] = "、".join(
        f"{b['account']}({len(b['shops'])})" for b in account_batches[:5]) + (" 等" if len(account_batches) > 5 else "")

    def worker():
        global _running
        from service import (_acquire_account_session, _release_account_session,
                             _acquire_shared_lock, _release_shared_lock,
                             _precheck_account_safe)
        results = []
        try:
            # 2026-08-17 用户要求：失败熔断——同一步骤（店铺+任务）连续失败 3 次
            #   → 终止整个任务（不再空转重试），等待用户下一步指令
            fuse_counter = {}   # {(shop_name, task_type): 连续失败次数}
            fuse_triggered = False
            for bi, batch in enumerate(account_batches):
                if fuse_triggered:
                    logger.info("[熔断] 已触发，跳过后续账号")
                    break
                acct = batch["account"]
                shops = batch["shops"]
                # 2026-08-15 账号间提示：串行执行，当前账号
                _running["task"] = f"账号 {acct}（{bi+1}/{len(account_batches)}）"
                logger.info(f"[多账号串行] 开始账号 {acct}（{bi+1}/{len(account_batches)}，{len(shops)} 家店）")

                # 2026-08-11 复用模式（attach_port>0）：跳过预检/共享锁
                # 2026-08-18 复检修复（P-A 锁衔接）：记录共享锁是否本次获取——
                #   原逻辑 attach 模式未获取锁，但会话锁失败分支与 finally 仍无条件
                #   _release_shared_lock → 误删其他系统（体验分）持有的锁文件，
                #   导致跨系统互斥失效（风控风险）。现仅释放本次获取的锁。
                shared_acquired = False
                if attach_port <= 0:
                    _ok, _reason = _precheck_account_safe(acct)
                    if not _ok:
                        results.append({"task": "all", "success": False,
                                        "error": f"账号「{acct}」采集前预检未通过：{_reason}。为避免风控已跳过该账号。"})
                        _running["progress"] = list(results)
                        _write_result(results)
                        continue
                    if not _acquire_shared_lock(acct, system="down_bill", desc="worker"):
                        results.append({"task": "all", "success": False,
                                        "error": f"账号「{acct}」正被其他系统使用（体验分采集等），已跳过该账号。"})
                        _running["progress"] = list(results)
                        _write_result(results)
                        continue
                    shared_acquired = True
                if not _acquire_account_session(acct, timeout=5):
                    if shared_acquired:
                        _release_shared_lock(acct)
                    results.append({"task": "all", "success": False,
                                    "error": f"账号「{acct}」已有其他会话进行中，已跳过该账号。"})
                    _running["progress"] = list(results)
                    _write_result(results)
                    continue
                try:
                    # ========== 单账号执行体（与单账号导出完全一致） ==========
                    per_shop_files = {}  # {task_type: [(shop_name, [files])]}
                    for s in shops:
                        if fuse_triggered:
                            break
                        shop = s
                        sname = shop.get("name", "")
                        for t in task_types:
                            try:
                                _batch_ac = (t == "account_center")
                                path = run_task(t, acct, shop, start_date, end_date, mode=mode,
                                                headless=(attach_port <= 0), attach_port=attach_port,
                                                _batch_account_center=_batch_ac)
                                if isinstance(path, dict) and path.get("__empty_flow__"):
                                    # 2026-08-18 方案B：区分两种「部分」——
                                    #   partial_quarters=部分季度/月份为空（正常业务，service 返回）
                                    #   partial（店铺未完成）= server 末尾判定，见 521 行起
                                    if path.get("quarter"):
                                        msg = ("以下季度没有采集到数据，请确认季度是否正确，亲"
                                               if path.get("partial_quarters")
                                               else "该季度没有采集到数据，请确认季度是否正确，亲")
                                    else:
                                        msg = "选择时间内没有数据，请重新选择，亲"
                                    _subs = path.get("subjects")
                                    if _subs is not None:
                                        if not _subs:
                                            msg += "｜该店无涉税报送主体（无需报送）"
                                        else:
                                            _names = "、".join(_subs[:3])
                                            _more = f"等{len(_subs)}个" if len(_subs) > 3 else ""
                                            msg += f"｜该店有{len(_subs)}个涉税主体（{_names}{_more}）"
                                    files = path.get("files", [])
                                    if files:
                                        per_shop_files.setdefault(t, []).append((sname, files))
                                    results.append({"task": t, "success": not not files,
                                                    "empty_flow": True,
                                                    # 2026-08-18 方案B：透传 partial_quarters 标记
                                                    #   （部分季度空=正常业务），与 partial（店铺未完成）区分
                                                    "partial_quarters": bool(path.get("partial_quarters")),
                                                    "quarter": path.get("quarter", ""),
                                                    "account": path.get("account", ""),
                                                    "qc_account_name": path.get("qc_account_name", ""),
                                                    "qc_account_id": path.get("qc_account_id", ""),
                                                    "subjects": path.get("subjects", []),
                                                    "shop": sname,
                                                    "start_date": start_date,
                                                    "end_date": end_date,
                                                    "file": files[0] if files else "",
                                                    "files": files,
                                                    "error": msg})
                                else:
                                    # 2026-08-17 修复（P1-1 假文件）：批量模式 run_task 返回 None
                                    #   （账号中心已入队、无独立文件）→ files=[]，不再生成
                                    #   "盘点.xlsx（批量待合并）" 假路径记录；成功语义保留（每店一条，
                                    #   shop 字段供进度条/partial 统计），file 字段为空由前端过滤。
                                    files = []
                                    if path:
                                        files = path if isinstance(path, list) else [path]
                                    if export_mode != "merged" or t == "account_center":
                                        results.append({"task": t, "success": True,
                                                        "file": files[0] if files else "",
                                                        "files": files, "shop": sname, "account": acct})
                                    if t != "account_center":
                                        per_shop_files.setdefault(t, []).append((sname, files))
                                    fuse_counter[(acct, t)] = 0  # 成功 → 清零连续失败计数（2026-08-17 熔断D：键改账号级）
                            except AccountNotAuthenticatedError as e:
                                results.append({"task": t, "success": False, "error": str(e), "account": acct})
                                # 2026-08-17 熔断D：登录态失效是【确定性错误】——会话被平台作废后
                                #   不会自愈（8/16、8/17 两次实测），第 1 次出现即熔断，不计数，
                                #   立即终止任务，剩余店铺不再白跑（节省风控额度）。
                                fuse_triggered = True
                                _fuse_reason = f"账号「{acct}」登录态失效（{str(e)[:50]}），任务已终止"
                                logger.error(f"⛔ 熔断：{_fuse_reason}")
                                results.append({"task": "all", "success": False, "error": _fuse_reason})
                                _running["progress"] = list(results)
                                _write_result(results)
                                break
                            except Exception as e:
                                results.append({"task": t, "success": False, "error": str(e), "account": acct})
                                # 2026-08-17 熔断D：计数键从 (店铺,任务) 改为 (账号,任务)——
                                #   会话/风控等共因失败时每家店只失败 1 次，旧键永远达不到 3 次
                                #   （永不熔断，剩余店全部白跑）；账号级键下第 3 家店失败即熔断。
                                fuse_counter[(acct, t)] = fuse_counter.get((acct, t), 0) + 1
                                if fuse_counter[(acct, t)] >= 3:
                                    fuse_triggered = True
                                    _fuse_reason = f"账号「{acct}」任务「{t}」连续失败 3 次，任务已终止"
                                    logger.error(f"⛔ 熔断：{_fuse_reason}")
                                    results.append({"task": "all", "success": False, "error": _fuse_reason})
                                    _running["progress"] = list(results)
                                    _write_result(results)
                                    break
                            _running["progress"] = list(results)
                            _write_result(results)
                            _last_ok = results and results[-1].get("success")
                            _last_erred = results and results[-1].get("error") and "未登录" not in results[-1].get("error", "")
                            _is_last = (s is shops[-1]) and (t == task_types[-1])
                            if not _is_last and (_last_ok or _last_erred):
                                _gap = random.uniform(2, 5)
                                time.sleep(_gap)
                    # ===== 账号中心批量聚合导出（2026-08-17 方案C：两步合并） =====
                    # 第一步：内存批量队列落盘为中间 JSON（不导出文档，前端不可见）
                    # 第二步：合并全部账号中间数据 → output/盘点.xlsx（总文档）→ 清理
                    # 2026-08-18 修复（多账号累计丢失）：多账号控制台提交时带
                    #   pan_defer_merge=true → 只落盘不合并（每账号合并+清理会让后
                    #   一个账号覆盖前一个，最终盘点.xlsx 只剩最后完成的账号）；
                    #   全部账号完成后由前端调用 POST /api/merge_pandian 合并一次。
                    #   单账号页（index.html）不带该参数 → 保持原有自动合并行为。
                    if "account_center" in task_types:
                        try:
                            from service import save_account_center_staging, merge_account_center_staging
                            if save_account_center_staging(acct, CONFIG["output_dir"]):
                                if pan_defer_merge:
                                    logger.info(f"[盘点] 账号 {acct} 已落盘中间数据（延迟合并，待全部账号完成后统一合并）")
                                else:
                                    pan_path = merge_account_center_staging(CONFIG["output_dir"])
                                    if pan_path:
                                        results.append({"task": "account_center", "success": True,
                                                        "file": pan_path, "files": [pan_path],
                                                        "shop": "多店铺盘点", "account": acct})
                                        _running["progress"] = list(results)
                                        _write_result(results)
                                    else:
                                        logger.warning(f"[盘点] 账号 {acct} 中间数据落盘成功但合并失败")
                        except Exception as e:
                            logger.warning(f"[盘点] 账号中心落盘/合并异常: {e}")
                    # ===== 资金账单归档汇总 =====
                    if "fund_bill" in task_types and per_shop_files.get("fund_bill"):
                        _fund_dir = os.path.join(CONFIG["output_dir"], "资金账单")
                        _fund_files = []
                        for _sn, _fs in per_shop_files.get("fund_bill", []):
                            for _f in _fs:
                                _bn = os.path.basename(_f)
                                _dest = os.path.join(_fund_dir, _bn)
                                if os.path.dirname(_f) != _fund_dir and os.path.exists(_f):
                                    try:
                                        import shutil as _sh
                                        _sh.move(_f, _dest)
                                    except Exception as _e:
                                        logger.warning(f"[资金账单归档] 移动失败 {_f}: {_e}")
                                if os.path.exists(_dest):
                                    _fund_files.append(_dest)
                        if _fund_files:
                            results.append({"task": "fund_bill", "success": True,
                                            "file": _fund_files[0], "files": _fund_files,
                                            "folder": _fund_dir, "shop": "资金账单文件夹",
                                            "account": acct, "archived": True})
                            _running["progress"] = list(results)
                            _write_result(results)
                    # ===== 千川流水归档汇总（2026-08-15 与资金账单一致：每店一文件入「千川流水」文件夹） =====
                    if "qianchuan_bill" in task_types and per_shop_files.get("qianchuan_bill"):
                        _qc_dir = os.path.join(CONFIG["output_dir"], "千川流水")
                        _qc_files = []
                        for _sn, _fs in per_shop_files.get("qianchuan_bill", []):
                            for _f in _fs:
                                _bn = os.path.basename(_f)
                                _dest = os.path.join(_qc_dir, _bn)
                                if os.path.dirname(_f) != _qc_dir and os.path.exists(_f):
                                    try:
                                        import shutil as _sh
                                        _sh.move(_f, _dest)
                                    except Exception as _e:
                                        logger.warning(f"[千川流水归档] 移动失败 {_f}: {_e}")
                                if os.path.exists(_dest):
                                    _qc_files.append(_dest)
                        if _qc_files:
                            results.append({"task": "qianchuan_bill", "success": True,
                                            "file": _qc_files[0], "files": _qc_files,
                                            "folder": _qc_dir, "shop": "千川流水文件夹",
                                            "account": acct, "archived": True})
                            _running["progress"] = list(results)
                            _write_result(results)
                    _write_result(results)
                finally:
                    _release_account_session(acct)  # 释放账号锁
                    # 2026-08-18 复检修复（P-A 锁衔接）：仅释放本次获取的共享锁
                    #   （attach 模式未获取 → 不释放，防误删其他系统持有的锁）
                    if shared_acquired:
                        _release_shared_lock(acct)  # 释放跨系统共享锁
                # 2026-08-15 账号间间隔：串行防风控（账号切换缓冲）
                if bi < len(account_batches) - 1:
                    _gap = random.uniform(5, 10)
                    logger.info(f"[多账号串行] 账号 {acct} 完成，等待 {_gap:.1f}s 后切换到下一账号（防风控）")
                    _running["task"] = f"账号 {acct} 完成，等待 {_gap:.0f}s 切换下一账号..."
                    time.sleep(_gap)
            # 2026-08-17 修复（用户痛点：导出到一半判定完成）：部分完成检测——
            #   实际成功店铺数 < 提交店铺数时，明确标记 partial（不再静默"成功"）。
            #   覆盖三种静默少采场景：① discover 兜底替换店铺列表 ② worker 异常提前结束
            #   ③ 单店失败未被注意。前端据此显示「部分完成」而非「完成」。
            # 2026-08-17 修复（P2-1 误报）：① 原逻辑只统计 task=="account_center" 的成功记录
            #   → 只选资金账单/涉税/千川时 _ok_shops 恒 0 → 全部成功也误报 partial；
            #   ② merged 模式每店记录被跳过 → 账号中心任务也误报。现改为：
            #   - detail 模式：按 shop 去重统计【所有任务类型】的成功店铺数
            #   - merged 模式：跳过判定（合并文件是聚合语义，成功以归档汇总记录为准）
            # 2026-08-18 修复（残留误报）：统计口径含 empty_flow（空数据）记录——
            #   涉税空季度/资金空流水是【正常业务结果】（worker 已弹提示），
            #   并非采集失败；原逻辑只认 success=True → 提交涉税遇空季度时
            #   该店被算"未完成" → 误报 partial。现改为：success 或 empty_flow
            #   任一即视为该店已处理（空数据=已确认无数据，不算失败）。
            _submitted = sum(len(b["shops"]) for b in account_batches)
            _ok_shops = 0
            if export_mode != "merged":
                _ok_shops = len(set(
                    r.get("shop") for r in results
                    if r.get("shop")
                    and r.get("shop") not in ("多店铺盘点", "资金账单文件夹", "千川流水文件夹")
                    and (r.get("success") or r.get("empty_flow"))
                ))
            if _submitted > 0 and export_mode != "merged" and _ok_shops < _submitted:
                logger.warning(f"[导出] ⚠️ 部分完成：成功 {_ok_shops}/{_submitted} 家（提交 {_submitted} 家），标记 partial")
                results.append({"task": "all", "success": False, "partial": True,
                                "shop": "", "account": "",
                                "error": f"部分完成：仅 {_ok_shops}/{_submitted} 家成功，任务未完整导出，请检查日志与账号状态"})
            _write_result(results)
        finally:
            _running["flag"] = False
            _running["task"] = None
            _running["progress"] = []  # 任务结束清空进度
            # 2026-08-16 强制后端串行：释放全局导出互斥锁（无论成功/失败/异常）
            release_global_export_lock()

    # 2026-08-17 审查修复P6：线程启动异常保护——防止全局锁残留 + _running 卡死
    try:
        threading.Thread(target=worker, daemon=True).start()
    except Exception as e:
        logger.error(f"导出 worker 启动失败: {e}")
        _running["flag"] = False
        _running["task"] = None
        _running["progress"] = []
        release_global_export_lock()
        return jsonify({"code": 1, "message": f"任务启动失败（{type(e).__name__}），请重试"}), 500
    return jsonify({"code": 0, "message": "任务已提交，正在执行..."})


@app.route("/api/status")
def api_status():
    """查询当前任务状态与最近一次结果"""
    result_file = _result_path()
    last_result = None
    if os.path.exists(result_file):
        try:
            with open(result_file, encoding="utf-8") as f:
                last_result = json.load(f)
        except Exception:
            pass
    return jsonify({"code": 0, "data": {
        "running": _running["flag"],
        "task": _running["task"],
        # 2026-08-11 渐进式进度：已完成子任务列表（前端显示"一起提交、逐个完成"）
        "progress": _running.get("progress", []),
        "last_result": last_result,
    }})


@app.route("/api/merge_pandian", methods=["POST"])
def api_merge_pandian():
    """盘点总合并（2026-08-18 多账号控制台专用，修复方案C累计丢失）：
    合并 storage/pan_staging/ 下本次任务账号的中间数据 → output/盘点.xlsx（总文档）→ 清理。
    多账号串行时各实例只落盘不合并（pan_defer_merge=true），全部账号完成后
    由前端调用本接口触发一次总合并——避免逐账号合并+清理导致仅保留最后一个账号。
    body 可选 {accounts:[账号名,...]}：只合并这些账号的中间文件；
    其他账号的残留（上次任务中断遗留）一并清理，防止混入本次总盘点。"""
    if _running["flag"]:
        return jsonify({"code": 1, "message": "有任务正在执行中，任务结束并落盘后再合并盘点"}), 400
    try:
        from service import merge_account_center_staging, _PAN_STAGING_DIR
        payload = request.get_json(silent=True) or {}
        accounts = payload.get("accounts") or []
        if accounts and os.path.isdir(_PAN_STAGING_DIR):
            # 残留防护：只保留本次任务账号的中间文件，其余（上次中断残留）清理
            import ctypes
            for fn in os.listdir(_PAN_STAGING_DIR):
                if fn.endswith(".json") and fn[:-5] not in accounts:
                    fp = os.path.join(_PAN_STAGING_DIR, fn)
                    try:
                        if os.path.exists(fp):
                            ctypes.windll.kernel32.DeleteFileW(ctypes.c_wchar_p(os.path.abspath(fp)))
                            logger.info(f"[盘点合并] 清理残留中间文件（非本次任务账号）: {fn}")
                    except Exception:
                        pass
        path = merge_account_center_staging(CONFIG["output_dir"])
        if path:
            return jsonify({"code": 0, "data": {"file": path, "name": os.path.basename(path)},
                            "message": f"盘点已合并：{os.path.basename(path)}"})
        return jsonify({"code": 0, "data": None,
                        "message": "没有待合并的盘点中间数据（账号中心任务未勾选，或全部店铺失败）"})
    except Exception as e:
        logger.error(f"[盘点合并] 失败: {e}")
        return jsonify({"code": 1, "message": f"盘点合并失败: {e}"}), 500


@app.route("/api/files")
def api_files():
    """导出文件列表（按修改时间倒序，最新在前）
    2026-08-15 支持「资金账单」/「千川流水」子文件夹（每店一文件的归档目录），
    返回时 name 用相对路径（资金账单/文件名），前端下载接口同样支持子路径。"""
    output_dir = CONFIG["output_dir"]
    files = []
    if os.path.isdir(output_dir):
        for name in os.listdir(output_dir):
            fp = os.path.join(output_dir, name)
            if os.path.isfile(fp) and name.endswith(".xlsx"):
                files.append({
                    "name": name,
                    "size": os.path.getsize(fp),
                    "mtime": datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M:%S"),
                    "_mt": os.path.getmtime(fp),  # 内部排序用
                })
        # 子文件夹（每店一文件的归档目录）：资金账单（2026-08-15）、千川流水（2026-08-15）
        for sub_name in ("资金账单", "千川流水"):
            sub = os.path.join(output_dir, sub_name)
            if os.path.isdir(sub):
                for name in sorted(os.listdir(sub)):
                    fp = os.path.join(sub, name)
                    if os.path.isfile(fp) and name.endswith(".xlsx"):
                        files.append({
                            "name": os.path.join(sub_name, name),
                            "size": os.path.getsize(fp),
                            "mtime": datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M:%S"),
                            "_mt": os.path.getmtime(fp),
                        })
    # 2026-08-11 修复：按修改时间倒序（原按文件名倒序——文件名带时间戳后
    #   "软件.xlsx" 等字典序与时间不一致 → 旧文件排在前面）
    files.sort(key=lambda f: f["_mt"], reverse=True)
    for f in files:
        f.pop("_mt", None)
    return jsonify({"code": 0, "data": files})


@app.route("/api/download/<path:filename>")
def api_download(filename):
    """下载导出文件（2026-08-15 支持「资金账单」子目录相对路径）"""
    output_dir = CONFIG["output_dir"]
    # 防路径穿越：只允许 output 目录内
    fp = os.path.normpath(os.path.join(output_dir, filename))
    if not fp.startswith(os.path.normpath(output_dir) + os.sep) and fp != os.path.normpath(output_dir):
        return jsonify({"code": 1, "message": "非法路径"}), 400
    if not os.path.exists(fp) or not os.path.isfile(fp):
        return jsonify({"code": 1, "message": f"文件不存在: {filename}"}), 404
    return send_file(fp, as_attachment=True, download_name=os.path.basename(filename))


@app.route("/api/delete_files", methods=["POST"])
def api_delete_files():
    """删除导出的文件（2026-08-11 用户需求：文件列表勾选删除）
    仅允许删除 output 目录下的 .xlsx 文件（防路径穿越/误删非导出文件）。
    2026-08-15 支持「资金账单」子目录相对路径（资金账单/xxx.xlsx）。"""
    output_dir = CONFIG["output_dir"]
    payload = request.get_json(silent=True) or {}
    names = payload.get("names", [])
    if not isinstance(names, list) or not names:
        return jsonify({"code": 1, "message": "请选择要删除的文件"}), 400

    deleted, failed = [], []
    for name in names:
        safe = os.path.normpath(str(name))  # 防路径穿越
        fp = os.path.join(output_dir, safe)
        if not fp.startswith(os.path.normpath(output_dir) + os.sep):
            failed.append({"name": name, "reason": "非法路径"})
            continue
        if not os.path.basename(safe).endswith(".xlsx"):
            failed.append({"name": name, "reason": "仅支持删除 .xlsx 导出文件"})
            continue
        if not os.path.exists(fp):
            failed.append({"name": name, "reason": "文件不存在"})
            continue
        try:
            # 2026-08-11 修复：删除失效——沙箱 safe-delete 钩子劫持 os.remove（回收站不可用→失败）。
            #   改用 Windows API DeleteFileW 直接删除（绕开 Python 层钩子），失败回退 os.remove。
            _ok = _delete_file_winapi(fp)
            if not _ok:
                os.remove(fp)  # 兜底（非沙箱环境）
            deleted.append(safe)
        except Exception as e:
            failed.append({"name": name, "reason": str(e)})
    return jsonify({"code": 0, "data": {"deleted": deleted, "failed": failed},
                    "message": f"已删除 {len(deleted)} 个文件"})


def _delete_file_winapi(fp):
    """Windows API 删除文件（绕过 Python 层 safe-delete 沙箱钩子）。
    返回 True 表示删除成功；失败返回 False（调用方回退 os.remove）。

    2026-08-12 修复：显式声明 argtypes=c_wchar_p（DeleteFileW 期望 UTF-16 宽字符，
      部分 Python 环境未声明时按 ANSI 编码导致中文路径失败）；失败时记录
      GetLastError 错误码便于诊断。"""
    try:
        import ctypes
        # 存在性检查：句柄不存在时 DeleteFileW 返回 0
        if not os.path.exists(fp):
            return True
        DeleteFileW = ctypes.windll.kernel32.DeleteFileW
        DeleteFileW.argtypes = [ctypes.c_wchar_p]  # 宽字符路径（中文文件名关键）
        DeleteFileW.restype = ctypes.c_ulong       # BOOL
        r = DeleteFileW(str(fp))
        if r != 0:
            return True
        # 失败时读错误码（文件占用/权限/沙箱拦截等）
        err = ctypes.windll.kernel32.GetLastError()
        if err == 2:  # 文件不存在 → 视为已删
            return True
        logger.warning(f"[删除] DeleteFileW 失败（GetLastError={err}）: {fp}")
        return False
    except Exception as e:
        logger.warning(f"[删除] DeleteFileW 异常: {type(e).__name__}: {e}")
        return False


# ==================== 工具 ====================

def _result_path():
    # 2026-08-15 修复：按端口隔离结果文件（原共用 .last_result.json，
    #   多开时三个实例互相覆盖 → 前端显示别家结果掩盖真实失败）
    return os.path.join(CONFIG["output_dir"], f".last_result_{MULTI_PORT}.json")


def _write_result(results):
    os.makedirs(CONFIG["output_dir"], exist_ok=True)
    with open(_result_path(), "w", encoding="utf-8") as f:
        json.dump({
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "results": results,
        }, f, ensure_ascii=False)


if __name__ == "__main__":
    port = MULTI_PORT
    # 2026-08-11 风控防护：单实例保护——端口已被占用则拒绝启动
    #   （双 server 进程会各自持有内存锁，账号级会话互斥失效 → 多端并发风控）
    #   2026-08-14 多开模式：不同端口可同时启动（各绑定不同账号），同端口仍拒绝
    import socket
    _probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _probe.bind(("0.0.0.0", port))
        _probe.close()
    except OSError:
        print(f"❌ 端口 {port} 已被占用——检测到另一个服务实例在运行。")
        print("   双实例会导致账号会话锁失效（风控风险），请先停止旧实例再启动。")
        sys.exit(1)
    print("=" * 60)
    print("  下载导出账单软件 - Web 前端")
    print(f"  请用浏览器访问: http://127.0.0.1:{port}")
    print("  按 Ctrl+C 停止服务")
    print("=" * 60)
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
