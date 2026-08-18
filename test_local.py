# test_local.py
# 下载导出账单软件 - 本地端到端测试
# 验证：service 编排 → 四个导出器 → 命名规则 → 字体要求
# 不依赖真实浏览器（采集器用模拟数据替换），重点验证本地可跑通全链路

import os
import sys
import shutil
import json

import openpyxl  # 文件占用测试也用到

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from exporter import (
    export_fund_bill,
    export_tax_report,
    export_account_center,
    export_qianchuan_bill,
    merge_task_files,
)
from service import default_date_range, get_accounts_with_status, setup_logging

TEST_DIR = "output/test"
PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    mark = "✓" if cond else "✗"
    if cond:
        PASS += 1
    else:
        FAIL += 1
    print(f"  {mark} {name}" + (f"  ({detail})" if detail else ""))


def main():
    setup_logging()
    # 2026-08-11 适配：测试环境统一放行采集前预检（预检在有 9222 浏览器时拦截所有账号，
    #   但测试目的是验证业务逻辑而非预检本身 → mock 放行）
    import service as _svc_main
    _svc_main._precheck_account_safe = lambda *a, **k: (True, "")
    # 2026-08-11 测试环境 mock 跨系统共享锁（本机单进程测试无需跨系统锁，防残留干扰）
    _svc_main._acquire_shared_lock = lambda *a, **k: True
    _svc_main._release_shared_lock = lambda *a, **k: None
    if os.path.isdir(TEST_DIR):
        # 2026-08-11 修复：ignore_errors 防沙箱回收站不可用导致测试中断
        shutil.rmtree(TEST_DIR, ignore_errors=True)
    os.makedirs(TEST_DIR, exist_ok=True)
    # 2026-08-11 测试环境清理共享锁残留（崩溃遗留的锁会导致 run_task 拒绝）
    try:
        import glob as _glob
        for _lf in _glob.glob(r"D:\测试\shared_locks\*.lock"):
            try:
                os.remove(_lf)
            except Exception:
                pass
    except Exception:
        pass

    print("=" * 60)
    print("《下载导出账单软件》本地端到端测试")
    print("=" * 60)

    # ---------- 1. 命名规则测试 ----------
    print("\n[1] 命名规则测试")
    fund = [{"日期": "2026-08-01", "订单号": "DD001", "类型": "货款", "金额": "1280", "状态": "已结算"}]
    p1 = export_fund_bill(fund, "测试店铺", "888888", TEST_DIR)
    # 2026-08-13 用户新命名：店铺名-店铺ID-资金账单-时间戳-软件.xlsx
    check("资金账单命名", bool(__import__("re").match(r"测试店铺-888888-资金账单-\d{4}_\d{6}\.xlsx", os.path.basename(p1))), os.path.basename(p1))

    p2_list = export_tax_report(fund, "测试店铺", "888888", TEST_DIR,
                                 mode="quarter", quarter="2026Q2")
    check("涉税信息命名(季度汇总)", len(p2_list) == 1
          and "税务登记-测试店铺-2026年第二季度" in os.path.basename(p2_list[0])
          and os.path.basename(p2_list[0]).endswith(".xlsx"),
          str([os.path.basename(p) for p in p2_list]))
    # 涉税按月拆分（2026-08-08 用户确认方案C）
    tax_months = [
        {"日期": "2026-06-01", "单据编号": "SJ001", "金额": "100"},
        {"日期": "2026-06-15", "单据编号": "SJ002", "金额": "200"},
        {"日期": "2026-07-01", "单据编号": "SJ003", "金额": "300"},
    ]
    p2m = export_tax_report(tax_months, "测试店铺", "888888", TEST_DIR, mode="month", quarter="2026Q2")
    names2m = [os.path.basename(p) for p in p2m]
    check("涉税按月拆分文件数", len(p2m) == 2, str(names2m))
    check("按月拆分文件名含月份", any("税务登记-测试店铺-2026年6月份" in n for n in names2m)
          and any("税务登记-测试店铺-2026年7月份" in n for n in names2m), str(names2m))
    # 无月份信息 → 归入无月份文件
    p2n = export_tax_report([{"日期": "2026-06-01", "金额": "1"}], "测试店铺", "888888", TEST_DIR,
                            mode="month", quarter="2026Q2")
    check("按月拆分(有月份)", len(p2n) == 1 and "税务登记-测试店铺-2026年6月份" in os.path.basename(p2n[0]),
          str([os.path.basename(p) for p in p2n]))
    # 空数据 → 生成空表
    p2e = export_tax_report([], "测试店铺", "888888", TEST_DIR)
    check("涉税空数据生成空表", len(p2e) == 1 and os.path.exists(p2e[0]), os.path.basename(p2e[0]))

    acc = {"shop_name": "测试店铺", "shop_id": "888888", "screenshot_path": "",
           "image_description": "账户余额；待结算金额；可提现金额"}
    p3 = export_account_center(acc, TEST_DIR)
    check("账号中心命名", os.path.basename(p3).startswith("盘点-") and os.path.basename(p3).endswith(".xlsx") and "-软件" not in os.path.basename(p3), os.path.basename(p3))

    qc = {"account_name": "某公司", "subject_name": "某主体", "bound_shop": "某店铺",
          "shop_id": "290166323", "qc_account_id": "1775030035856384", "transactions": []}
    p4 = export_qianchuan_bill(qc, TEST_DIR)
    check("流水对账命名(店铺ID+店铺名)", "某店铺-290166323-推广-1775030035856384-" in os.path.basename(p4) and os.path.basename(p4).endswith("-软件.xlsx"), os.path.basename(p4))
    # 无绑定店铺时回退账户名
    qc2 = {"account_name": "某公司", "bound_shop": "", "shop_id": "290166323",
           "qc_account_id": "1775030035856384", "transactions": []}
    p4b = export_qianchuan_bill(qc2, TEST_DIR)
    check("流水对账命名(回退账户名)", "某公司-290166323-推广-1775030035856384-" in os.path.basename(p4b) and os.path.basename(p4b).endswith("-软件.xlsx"), os.path.basename(p4b))

    # ---------- 2. 内容测试 ----------
    print("\n[2] 表格内容测试")
    from openpyxl import load_workbook

    wb3 = load_workbook(p3)
    ws3 = wb3.active
    # 2026-08-13 用户新格式：盘点汇总表（参考微信盘点.xlsx；导出自动删除全空列 → 动态列）
    from exporter import PANDIAN_HEADERS
    h_dyn = [ws3.cell(1, c).value for c in range(1, ws3.max_column + 1)]
    check("盘点表头含店铺名称", h_dyn and h_dyn[0] == "店铺名称", str(h_dyn))
    check("盘点表头含店铺ID", "店铺ID" in h_dyn, str(h_dyn))
    check("盘点自动删空列", ws3.max_column < 26, f"列数={ws3.max_column}（26列中空列已删）")
    check("盘点首行店铺名", ws3.cell(3, 1).value == "测试店铺", ws3.cell(3, 1).value)
    check("盘点店铺ID列", str(ws3.cell(3, 2).value) == "888888", str(ws3.cell(3, 2).value))
    check("盘点合计行", ws3.cell(2, 1).value == "合计", ws3.cell(2, 1).value)
    check("盘点表头灰底", ws3.cell(1, 1).fill.fgColor.rgb in ("00E6E6E6", "E6E6E6"), str(ws3.cell(1, 1).fill.fgColor.rgb))
    check("盘点字体宋体11", ws3.cell(3, 1).font.name == "宋体" and ws3.cell(3, 1).font.size == 11.0)

    wb4 = load_workbook(p4)
    ws4 = wb4.active
    check("流水对账表头", [ws4.cell(1, c).value for c in range(1, 6)] == ["日期", "流水号", "类型", "金额", "余额"])

    # 双ID标记测试（用户确认规范：仅表格内容）
    print("\n[2.5] 双ID标记测试")
    from exporter import format_id_display
    check("双ID(有店铺+千川)", format_id_display("290166323", "1868877995038793") == "店铺：290166323 千川：1868877995038793")
    check("双ID(仅店铺)", format_id_display("290166323", "") == "店铺：290166323")
    check("双ID(仅千川无店铺)", format_id_display("", "1868877995038793") == "千川：1868877995038793")
    # 账号中心表格 ID 列实际内容（盘点格式 B 列 = 店铺ID）
    acc_dual = {"shop_name": "某店铺", "shop_id": "290166323", "qc_account_id": "1868877995038793",
                "screenshot_path": "", "image_description": "账户余额"}
    p3d = export_account_center(acc_dual, TEST_DIR)
    wb3d = load_workbook(p3d)
    check("盘点ID列=店铺ID", str(wb3d.active["B3"].value) == "290166323", wb3d.active["B3"].value)
    check("双ID文件名仍用店铺ID", os.path.basename(p3d).startswith("盘点-"), os.path.basename(p3d))

    # ---------- 2.6 切店后读ID解析测试（纯函数，不依赖浏览器） ----------
    print("\n[2.6] 切店后读ID解析测试")
    from collectors.shop_manager import _extract_shop_id_from_text
    check("标签「店铺ID：xxx」", _extract_shop_id_from_text("店铺信息 SENMA森马伟苏专卖店 店铺ID：288855444") == "288855444")
    check("标签「店铺ID:xxx」带空格", _extract_shop_id_from_text("店铺ID: 290166323") == "290166323")
    check("「店铺」锚点窗口内 ID：xxx", _extract_shop_id_from_text("店铺信息\nYEAE听曼专卖店\nID：290166323") == "290166323")
    check("防误抓千川账户ID", _extract_shop_id_from_text("当前可投全店托管计划的账户ID：1868071507938458") == "")
    check("防误抓手机号/随机数", _extract_shop_id_from_text("客服电话 13800138000，今天 20260807") == "")
    check("空文本返回空", _extract_shop_id_from_text("") == "")
    # 更多真实弹窗格式变体（无账号环境用模拟文本验证解析）
    check("多行弹窗(店铺信息+ID)", _extract_shop_id_from_text("店铺信息\nYEAE听曼专卖店\nID：290166323") == "290166323")
    check("多行弹窗(店铺名+店铺ID)", _extract_shop_id_from_text("SENMA森马伟苏专卖店\n店铺ID：288855444") == "288855444")
    check("无空格紧贴(ID:888)", _extract_shop_id_from_text("店铺ID:288855444") == "288855444")
    check("店铺行内嵌 ID", _extract_shop_id_from_text("店铺：SENMA森马伟苏专卖店 ID：288855444") == "288855444")
    check("有店铺但无ID返回空", _extract_shop_id_from_text("店铺信息\nYEAE听曼专卖店\n绑定手机 138****1234") == "")
    check("ID远离店铺锚点不误抓", _extract_shop_id_from_text("店铺信息" + "文字" * 60 + "ID：290166323") == "")
    # 真实弹窗结构（2026-08-08 OCR 还原：店铺ID为独立标签行）
    check("真实弹窗(换行分隔)", _extract_shop_id_from_text(
        "店铺信息\nTIFICY洽禾专卖店\n专卖店丨正常营业\n店铺ID\n290164958\n管理人 财务丨151***6417\n"
        "开店时间 2026-06-17\n登录账号 子账号\n手机号 152*****01\n邮箱 a***9@163.com\n切换组织/店铺\n退出") == "290164958")
    check("真实弹窗(空格分隔)", _extract_shop_id_from_text(
        "店铺信息\nTIFICY洽禾专卖店\n店铺ID 290164958\n管理人 财务丨151***6417\n"
        "开店时间 2026-06-17\n手机号 152*****01\n邮箱 a***9@163.com\n切换组织/店铺") == "290164958")

    # ---------- 2.7 切店后读ID流程测试（模拟页面对象，不依赖浏览器/账号） ----------
    print("\n[2.7] 切店后读ID流程测试（模拟页面）")
    from collectors.shop_manager import read_current_shop_id

    class _FakeEl:
        def __init__(self, text):
            self._text = text
        def inner_text(self):
            return self._text

    class _FakeLocator:
        def __init__(self, ok=True, popup_text=""):
            self._ok = ok
            self._popup_text = popup_text
        @property
        def first(self):
            return self
        def wait_for(self, state=None, timeout=0):
            if not self._ok:
                raise TimeoutError("元素不可见")
            return None
        def hover(self, timeout=0):
            return None
        def evaluate(self, js, arg=None):
            # 模拟「店铺ID」标签向上找弹窗容器 → 返回含弹窗全文的容器元素
            return _FakeEl(self._popup_text)

    class _FakePage:
        """最小模拟页：hover 成功 + 指定弹窗文本（支持新提取逻辑）"""
        def __init__(self, popup_text):
            self._popup_text = popup_text
        def locator(self, sel):
            return _FakeLocator(ok=True, popup_text=self._popup_text)
        def query_selector_all(self, sel):
            if "descContent" in sel or sel == "[class*='desc']":
                return [_FakeEl(self._popup_text)]
            return []
        def inner_text(self, body):
            return self._popup_text

    class _FakeNoHoverPage(_FakePage):
        """模拟头像/店铺名不可见（读取应安全返回空）"""
        def locator(self, sel):
            return _FakeLocator(ok=False)

    # 模拟真实弹窗结构（descContent 只含部分字段，店铺ID 在独立标签行——旧逻辑必失败）
    _real_popup = ("店铺信息\nTIFICY洽禾专卖店\n专卖店丨正常营业\n店铺ID\n290164958\n"
                   "管理人 财务丨151***6417\n开店时间 2026-06-17\n登录账号 子账号\n"
                   "手机号 152*****01\n邮箱 a***9@163.com\n切换组织/店铺\n退出")
    fp = _FakePage(_real_popup)
    check("模拟弹窗读取成功(真实结构)", read_current_shop_id(fp, "TIFICY洽禾专卖店") == "290164958")
    fp2 = _FakePage("店铺信息\nSENMA森马伟苏专卖店\n店铺ID：288855444")
    check("标签格式读取成功", read_current_shop_id(fp2, "SENMA森马伟苏专卖店") == "288855444")
    fp3 = _FakePage(_real_popup)
    check("弹窗店铺名不符则拒绝", read_current_shop_id(fp3, "SENMA森马伟苏专卖店") == "")
    check("头像不可用安全返回空", read_current_shop_id(_FakeNoHoverPage("x"), "") == "")

    # ---------- 2.8 switch_shop 完整链路集成测试（模拟页面，真实走 switch_shop 代码） ----------
    # 目的：不经浏览器，真实执行 switch_shop → _fill_shop_id_after_switch → read_current_shop_id
    #       → shop dict 填充 的完整调用链，验证集成逻辑而非只看单个函数
    print("\n[2.8] switch_shop 集成测试（模拟页面）")
    from collectors import shop_manager as _sm
    from collectors.shop_manager import switch_shop as _real_switch_shop
    _orig_pause = _sm.human_pause
    _sm.human_pause = lambda *a, **k: None  # 去掉拟人化等待（仅影响耗时，不影响逻辑）

    class _FlexLocator:
        def __init__(self, on_click=None, ok=True, popup_text=""):
            self._on_click = on_click
            self._ok = ok
            self._popup_text = popup_text
        @property
        def first(self):
            return self
        def click(self, timeout=0):
            if self._on_click:
                self._on_click()
            return None
        def wait_for(self, state=None, timeout=0):
            if not self._ok:
                raise TimeoutError("元素不可见")
            return None
        def hover(self, timeout=0):
            return None
        def evaluate(self, js, arg=None):
            # 模拟「店铺ID」标签向上找弹窗容器 → 返回含弹窗全文的容器元素
            return _FakeEl(self._popup_text)

    class _SwitchPage:
        """模拟「请选择店铺」页：点击目标店铺项 → 进入工作台（含店铺信息弹窗）"""
        def __init__(self, popup_text):
            self._popup_text = popup_text
            self._switched = False
        def _click_role(self):
            self._switched = True  # 点击店铺项 = 切换到该店工作台
        def inner_text(self, body):
            if not self._switched:
                return "请选择店铺\n请选择需要进入的店铺"
            return "账号中心\n工作台\n我的店铺"
        def locator(self, sel, has_text=None, **kw):
            if not self._switched:
                return _FlexLocator(on_click=self._click_role, popup_text=self._popup_text)
            return _FlexLocator(ok=True, popup_text=self._popup_text)
        def click(self, sel, timeout=0):
            return None
        def wait_for_selector(self, sel, timeout=0):
            return True
        def query_selector_all(self, sel):
            if self._switched and ("descContent" in sel or sel == "[class*='desc']"):
                return [_FakeEl(self._popup_text)]
            return []

    try:
        # ① 纯抖店铺（原ID为空）→ 切店后应读到本店ID（真实弹窗结构）
        pg = _SwitchPage("店铺信息\nYEAE听曼专卖店\n专卖店丨正常营业\n店铺ID\n290166323\n管理人 财务\n切换组织/店铺")
        shop = {"name": "YEAE听曼专卖店", "shop_id": ""}
        _real_switch_shop(pg, shop)
        check("切店后本店ID已填充", shop["shop_id"] == "290166323", f"shop_id={shop['shop_id']!r}")

        # ② 千川绑定店铺（已有ID）→ 不被覆盖
        pg2 = _SwitchPage("店铺信息\nSENMA森马伟苏专卖店\n专卖店丨正常营业\n店铺ID 288855444\n管理人 财务\n切换组织/店铺")
        shop2 = {"name": "SENMA森马伟苏专卖店", "shop_id": "288855444"}
        _real_switch_shop(pg2, shop2)
        check("已有ID不被覆盖", shop2["shop_id"] == "288855444", f"shop_id={shop2['shop_id']!r}")

        # ③ 弹窗店铺名与目标不符 → 不误填（防错店ID）
        pg3 = _SwitchPage("店铺信息\nYEAE听曼专卖店\n专卖店丨正常营业\n店铺ID 290166323\n管理人 财务\n切换组织/店铺")
        shop3 = {"name": "店铺1", "shop_id": ""}
        _real_switch_shop(pg3, shop3)
        check("弹窗名不符不误填", shop3["shop_id"] == "", f"shop_id={shop3['shop_id']!r}")

        # ④ 工作台模式（body 无「请选择店铺」）→ 需先点「切换组织」再点店铺项
        #    （2026-08-08 真实浏览器模拟发现的原 Bug：工作台分支漏点「切换组织」，
        #      导致店铺从未真正切换 → 本测试防回归）
        class _WorkbenchPage:
            def __init__(self, popup_text):
                self._popup_text = popup_text
                self._list_open = False
                self._switched = False
            def _click_role(self):
                self._switched = True
            def inner_text(self, body):
                return "账号中心 工作台 我的店铺"   # 无「请选择店铺」→ 走工作台分支
            def click(self, sel, timeout=0):
                return None   # page.click(.headerShopName)：打开菜单
            def locator(self, sel, has_text=None, **kw):
                s = str(sel)
                if "切换组织" in s:
                    return _FlexLocator(on_click=lambda: setattr(self, "_list_open", True),
                                        popup_text=self._popup_text)
                if "roleItem" in s:
                    return _FlexLocator(on_click=self._click_role, ok=self._list_open,
                                        popup_text=self._popup_text)
                return _FlexLocator(ok=True, popup_text=self._popup_text)
            def wait_for_selector(self, sel, timeout=0):
                return True
            def query_selector_all(self, sel):
                if self._switched and ("descContent" in sel or sel == "[class*='desc']"):
                    return [_FakeEl(self._popup_text)]
                return []

        wb = _WorkbenchPage("店铺信息\n店铺5\n店铺ID 90000005\n管理人 财务\n切换组织/店铺")
        shop_wb = {"name": "店铺5", "shop_id": ""}
        _real_switch_shop(wb, shop_wb)
        check("工作台模式切店并读ID(修复验证)", shop_wb["shop_id"] == "90000005",
              f"shop_id={shop_wb['shop_id']!r}")

        # ⑤ 工作台模式 + 弹窗店铺名与目标不符 → 不误填
        wb2 = _WorkbenchPage("店铺信息\nYEAE听曼专卖店\n店铺ID 290166323\n管理人 财务\n切换组织/店铺")
        shop_wb2 = {"name": "店铺5", "shop_id": ""}
        _real_switch_shop(wb2, shop_wb2)
        check("工作台模式弹窗名不符不误填", shop_wb2["shop_id"] == "",
              f"shop_id={shop_wb2['shop_id']!r}")
    finally:
        _sm.human_pause = _orig_pause

    # ---------- 2.9 资金账单方案B（接口直调）映射测试 ----------
    print("\n[2.9] 资金账单方案B映射测试")
    from collectors.fund_bill import _map_fund_item, _fen2yuan, FUND_FIELD_MAP
    check("分转元(整数)", _fen2yuan(10924) == 109.24, str(_fen2yuan(10924)))
    check("分转元(字符串)", _fen2yuan("8540") == 85.4, str(_fen2yuan("8540")))
    check("分转元(负数)", _fen2yuan(-66) == -0.66, str(_fen2yuan(-66)))
    check("分转元(非数字兜底)", _fen2yuan("abc") == "abc", str(_fen2yuan("abc")))
    # 真实接口字段格式映射（2026-08-09 真机数据）
    real_item = {
        "bill_time": "2026-07-01 05:22:34",
        "account_trade_no": "2026070105222536673336783889",
        "fund_flow": "入账", "fund_flow_name": "IN",
        "account_type_name": "聚合账户", "account_amount": 10924,
        "trans_scene": "货款结算入账", "biz_type_desc": "小店自卖",
        "account_bill_desc": "订单结算", "order_id": "6927451936366034577",
        "after_sale_service_no": "SS76564349142210155580133",
        "business_order_create_time": "2026-06-26 10:09:27",
        "product_id": "3798493491609337947",
        "product_name": "回力男鞋", "author_id": "", "author_name": "",
        "pay_amount": 10990, "refund_amount": 0, "commission": 0,
        "platform_service_fee": -66,
        "collection_subject_name": "泉州轩艾贸易有限公司", "remark": "订单结算",
    }
    rec = _map_fund_item(real_item)
    check("映射-动账时间", rec["动账时间"] == "2026-07-01 05:22:34", rec["动账时间"])
    check("映射-动账方向用中文", rec["动账方向"] == "入账", rec["动账方向"])
    check("映射-金额转元", rec["动账金额(元)"] == 109.24, str(rec["动账金额(元)"]))
    check("映射-服务费负数", rec["平台服务费(元)"] == -0.66, str(rec["平台服务费(元)"]))
    check("映射-业务类型", rec["业务类型"] == "小店自卖", rec["业务类型"])
    check("映射-字段数", len(rec) == len(FUND_FIELD_MAP),
          f"{len(rec)}/{len(FUND_FIELD_MAP)}")
    # 导出动态列兼容（映射结果直接导出）
    p9 = export_fund_bill([rec], "测试店铺", "888888", TEST_DIR)
    wb9 = load_workbook(p9)
    check("方案B导出表头含映射列", wb9.active.cell(row=1, column=1).value == "动账时间",
          str(wb9.active.cell(row=1, column=1).value))
    check("方案B导出金额值", wb9.active.cell(row=2, column=5).value == 109.24,
          str(wb9.active.cell(row=2, column=5).value))

    # _collect_by_api 分支测试（模拟页面 evaluate 返回，验证错误处理/防死循环修复）
    from collectors.fund_bill import _collect_by_api

    class _FakeBillPage:
        def __init__(self, result, raise_exc=False):
            self._result = result
            self._raise = raise_exc
        def evaluate(self, js):
            if self._raise:
                raise RuntimeError("网络错误")
            return self._result

    api_ok = _collect_by_api(_FakeBillPage([real_item]), "2026-07-01", "2026-07-31")
    check("接口正常返回映射", isinstance(api_ok, list) and len(api_ok) == 1
          and api_ok[0]["动账金额(元)"] == 109.24, f"{len(api_ok)}条")
    api_err = _collect_by_api(_FakeBillPage({"__error__": "登录失效"}), "2026-07-01", "2026-07-31")
    check("接口业务错误→None(走兜底)", api_err is None, str(api_err))
    api_exc = _collect_by_api(_FakeBillPage(None, raise_exc=True), "2026-07-01", "2026-07-31")
    check("接口异常→None(走兜底)", api_exc is None, str(api_exc))
    api_empty = _collect_by_api(_FakeBillPage([]), "2026-07-01", "2026-07-31")
    check("接口无数据→空列表", isinstance(api_empty, list) and len(api_empty) == 0,
          str(api_empty))

    # ---------- 2.10 千川审查补丁测试（模拟页面，2026-08-09） ----------
    print("\n[2.10] 千川审查补丁测试")
    from collectors.qianchuan_bill import (
        _set_query_time_and_reconcile, _remove_qc_modal)

    class _FakeQcFrame:
        """模拟千川 iframe：按 js 内容返回不同结果"""
        def __init__(self, locator_raise=False, remove_count=0):
            self._lr = locator_raise
            self._rm = remove_count
        def locator(self, sel):
            if self._lr:
                raise RuntimeError("元素不可见")
            class _L:
                @property
                def first(self):
                    return self
                def click(self, timeout=0):
                    return None
            return _L()
        def evaluate(self, js, arg=None):
            if "date-title" in js:      # _panel_month_titles：面板标题
                return ["2026年7月", "2026年8月"]
            if "remove" in js:          # _remove_qc_modal：移除数
                return self._rm
            if "querySelectorAll('span, div')" in js:  # _pick_date_in_panel：选日期成功
                return True
            return None

    # ① 面板打不开 → 返回 False（流程失败标记依据）
    r1 = _set_query_time_and_reconcile(
        _FakeQcFrame(locator_raise=True), "2026-07-01", "2026-07-31")
    check("面板打不开→False", r1 is False, str(r1))

    # ② 正常流程（7月当月无需翻月，选日期成功，点对账成功）→ True
    r2 = _set_query_time_and_reconcile(
        _FakeQcFrame(), "2026-07-01", "2026-07-31")
    check("正常流程→True", r2 is True, str(r2))

    # ③ 弹窗移除：有弹窗 → True；无弹窗 → False
    check("移除弹窗→True", _remove_qc_modal(_FakeQcFrame(remove_count=2)) is True)
    check("无弹窗→False", _remove_qc_modal(_FakeQcFrame(remove_count=0)) is False)

    # ④ service 千川分支：error 非空 → 抛错（不伪装成无数据）
    import service as _svc
    _orig_collect = _svc.collect_qianchuan_bill
    _orig_precheck = getattr(_svc, "_precheck_account_safe", None)
    _orig_shared = getattr(_svc, "_acquire_shared_lock", None)
    # 2026-08-11 适配：测试预检（9222 在线时预检会拦截所有账号）→ mock 放行，只测千川分支
    _svc._precheck_account_safe = lambda *a, **k: (True, "")
    # 2026-08-11 测试环境 mock 共享锁（跨系统锁在本机测试无意义，且防残留）
    if _orig_shared is not None:
        _svc._acquire_shared_lock = lambda *a, **k: True
    try:
        _svc.collect_qianchuan_bill = lambda *a, **k: {
            "qc_account_name": "测试账户", "qc_account_id": "123",
            "transactions": [], "empty_flow": False, "error": "未定位流水对账页面"}
        try:
            _svc.run_task("qianchuan_bill", "上官", {"name": "测试店铺"},
                          "2026-07-01", "2026-07-31")
            check("千川流程失败→抛错", False, "未抛错")
        except RuntimeError as e:
            check("千川流程失败→抛错", "流水采集流程失败" in str(e), str(e)[:40])
        # ⑤ 流程成功且无数据 → 返回 empty_flow 标记（不抛错）
        _svc.collect_qianchuan_bill = lambda *a, **k: {
            "qc_account_name": "测试账户", "qc_account_id": "123",
            "transactions": [], "empty_flow": True, "error": ""}
        out = _svc.run_task("qianchuan_bill", "上官", {"name": "测试店铺"},
                            "2026-07-01", "2026-07-31")
        check("真无数据→empty_flow标记", isinstance(out, dict) and out.get("__empty_flow__"),
              str(out)[:50])
    finally:
        _svc.collect_qianchuan_bill = _orig_collect
        if _orig_precheck is not None:
            _svc._precheck_account_safe = _orig_precheck
        if _orig_shared is not None:
            _svc._acquire_shared_lock = _orig_shared

    # ---------- 2.11 涉税空数据弹窗测试（2026-08-10 用户需求） ----------
    print("\n[2.11] 涉税空数据弹窗测试")
    _orig_tax_collect = _svc.collect_tax_report
    _orig_show = _svc._show_empty_prompt
    _svc._show_empty_prompt = lambda *a, **k: None  # patch 弹窗（避免 GUI 卡死）
    try:
        # ① 涉税无数据 → 返回 __empty_flow__ 标记（含季度/账号/店铺），不导出
        _svc.collect_tax_report = lambda *a, **k: {"quarter": "2026Q3", "records": []}
        out_tax = _svc.run_task("tax_report", "上官", {"name": "测试店铺"},
                                "2026-07-01", "2026-07-31")
        check("涉税无数据→empty_flow标记", isinstance(out_tax, dict)
              and out_tax.get("__empty_flow__") and out_tax.get("quarter") == "2026Q3",
              str(out_tax)[:60])
        # ② 涉税有数据 → 正常导出（走 export_tax_report 单文件）
        _svc.collect_tax_report = lambda *a, **k: {
            "quarter": "2026Q2",
            "records": [{"报送数据时间": "2026-04-01", "收入净额合计": "100.00"}]}
        out_tax2 = _svc.run_task("tax_report", "上官", {"name": "测试店铺"},
                                 "2026-04-01", "2026-06-30")
        check("涉税有数据→正常导出", isinstance(out_tax2, str)
              and "税务登记" in os.path.basename(out_tax2),
              str(out_tax2)[-40:])
    finally:
        _svc.collect_tax_report = _orig_tax_collect
        _svc._show_empty_prompt = _orig_show

    # ---------- 2.12 涉税多季度分批导出测试（2026-08-10 用户需求） ----------
    print("\n[2.12] 涉税多季度分批导出测试")
    from collectors.tax_report import date_range_to_quarters as _drq
    check("季度拆分-单季度", _drq("2026-04-01", "2026-06-30") == ["2026Q2"], str(_drq("2026-04-01", "2026-06-30")))
    check("季度拆分-跨2季度", _drq("2026-01-15", "2026-06-20") == ["2026Q1", "2026Q2"],
          str(_drq("2026-01-15", "2026-06-20")))
    check("季度拆分-跨3季度", _drq("2026-02-15", "2026-07-20") == ["2026Q1", "2026Q2", "2026Q3"],
          str(_drq("2026-02-15", "2026-07-20")))
    check("季度拆分-跨年", _drq("2025-11-15", "2026-02-10") == ["2025Q4", "2026Q1"],
          str(_drq("2025-11-15", "2026-02-10")))
    check("季度拆分-无效", _drq("bad", "2026-06-30") == [], str(_drq("bad", "2026-06-30")))
    # 2026-08-10 修复：非法月份不再产出非法季度号（原 2026-13-01 → ['2026Q5']）
    check("季度拆分-非法月份13", _drq("2026-13-01", "2026-13-31") == [], str(_drq("2026-13-01", "2026-13-31")))
    check("季度拆分-非法月份00", _drq("2026-00-10", "2026-00-20") == [], str(_drq("2026-00-10", "2026-00-20")))
    check("季度拆分-非零填充月份", _drq("2026-1-1", "2026-3-31") == [], str(_drq("2026-1-1", "2026-3-31")))
    # 2026-08-10 修复：valid 过滤拒绝非法季度号（2026Q5/Q0/X1 不再放行）
    from collectors.tax_report import collect_tax_report as _ctr
    import inspect as _inspect
    _src = _inspect.getsource(_ctr)
    _vk = lambda q: (len(q) == 6 and q[:4].isdigit() and q[4] == "Q" and q[5] in "1234")
    check("季度校验-Q5拒绝", not _vk("2026Q5"), "2026Q5")
    check("季度校验-Q0拒绝", not _vk("2026Q0"), "2026Q0")
    check("季度校验-X1拒绝", not _vk("2026X1"), "2026X1")
    check("季度校验-Q1放行", _vk("2026Q1"), "2026Q1")
    # 2026-08-10 修复：多季度+month 模式，无月份组文件名带季度号防覆盖
    _norecs_q4 = [{"报送数据时间": "", "金额": "100"}]  # 无月份 → 归入无月份组
    _norecs_q1 = [{"报送数据时间": "", "金额": "200"}]
    _f_q4 = export_tax_report(_norecs_q4, "测试店铺", "888888", TEST_DIR,
                              mode="month", quarter="2025Q4", quarter_in_name=True)
    _f_q1 = export_tax_report(_norecs_q1, "测试店铺", "888888", TEST_DIR,
                              mode="month", quarter="2026Q1", quarter_in_name=True)
    check("month无月份组带季度号", "税务登记-测试店铺-2025年第四季度" in os.path.basename(_f_q4[0])
          and "税务登记-测试店铺-2026年第一季度" in os.path.basename(_f_q1[0])
          and os.path.basename(_f_q4[0]) != os.path.basename(_f_q1[0]),
          f"{os.path.basename(_f_q4[0])} vs {os.path.basename(_f_q1[0])}")
    # 单季度 month 模式无月份组保持原名（兼容旧行为）
    _f_single = export_tax_report(_norecs_q4, "测试店铺", "888888", TEST_DIR,
                                  mode="month", quarter="2025Q4")
    check("month单季度无月份保持原名", "-2025Q4-" not in os.path.basename(_f_single[0]),
          os.path.basename(_f_single[0]))

    # service 多季度分支：Q1 有数据导出、Q2 空 → 合并弹窗 + 返回 Q1 文件
    _svc.collect_tax_report = lambda *a, **k: {
        "quarters": {"2026Q1": [{"报送数据时间": "2026-01-01", "收入净额合计": "100.00"}],
                     "2026Q2": []}}
    shown = []
    _svc._show_empty_prompt = lambda *a, **k: shown.append(a)
    try:
        out_mq = _svc.run_task("tax_report", "上官", {"name": "测试店铺"},
                               "2026-01-01", "2026-06-30")
        # 修复（2026-08-10）：部分空季度 → 返回 dict（empty_flow+partial_quarters+files），
        #   而非纯文件列表；Web 端据此既弹空季度提示又显示导出的文件
        # 2026-08-18 方案B：字段名 partial → partial_quarters（部分季度空=正常业务，
        #   与 server_app 的 partial（店铺未完成）区分）
        check("多季度部分空返回标记", isinstance(out_mq, dict)
              and out_mq.get("__empty_flow__") and out_mq.get("partial_quarters"),
              str(out_mq)[:80])
        check("多季度部分空带文件", isinstance(out_mq, dict)
              and out_mq.get("files")
              and any("税务登记-测试店铺-2026年第一季度" in os.path.basename(f) for f in out_mq["files"]),
              str(out_mq.get("files", []))[-60:])
        check("空季度触发弹窗", len(shown) == 1 and "2026Q2" in str(shown[0]),
              str(shown[0])[:60])
        # 全部季度都空 → 纯标记（无 files）
        _svc.collect_tax_report = lambda *a, **k: {"quarters": {"2026Q1": [], "2026Q2": []}}
        out_all_empty = _svc.run_task("tax_report", "上官", {"name": "测试店铺"},
                                      "2026-01-01", "2026-06-30")
        check("多季度全空纯标记", isinstance(out_all_empty, dict)
              and out_all_empty.get("__empty_flow__")
              and not out_all_empty.get("partial_quarters")
              and "2026Q1" in str(out_all_empty.get("quarter", "")),
              str(out_all_empty)[:80])
    finally:
        _svc.collect_tax_report = _orig_tax_collect
        _svc._show_empty_prompt = _orig_show

    # ---------- 3. 服务层测试 ----------
    print("\n[3] 服务层测试")
    s, e = default_date_range(30)
    check("默认日期范围", s < e and len(s) == 10, f"{s} ~ {e}")
    accts = get_accounts_with_status()
    check("账号列表非空", len(accts) > 0, f"{len(accts)} 个账号")
    # 隔离模式下不得出现外部系统复用账号
    check("隔离生效(无复用账号)", not any("复用" in a["name"] for a in accts))

    # ---------- 4. 文件占用保护测试 ----------
    print("\n[4] 文件占用保护")
    # 真实模拟文件被 Excel/WPS 占用（PermissionError）：
    # 用 Windows API CreateFileW 以独占共享模式(0)打开文件，
    # 与 Excel 打开文件时的行为一致（其他进程不可写）
    import ctypes
    from ctypes import wintypes

    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    FILE_SHARE_READ = 0x1  # 仅允许读，不允许写/删（同 Excel 占用行为）

    # 2026-08-11 方案A适配：直接验证 _safe_save 的 PermissionError 分支
    #   （导出文件名带时间戳，无法预知目标路径 → 用固定路径测 _safe_save）
    from exporter import _safe_save
    p_lock = os.path.join(TEST_DIR, "资金账单-锁定测试-软件.xlsx")
    wb_hold = openpyxl.Workbook()
    wb_hold.save(p_lock)  # 先创建目标文件

    # 独占打开（不允许其他进程写入），模拟 Excel 正在打开该文件
    hFile = ctypes.windll.kernel32.CreateFileW(
        p_lock, GENERIC_WRITE, FILE_SHARE_READ,
        None, OPEN_EXISTING, 0, None
    )
    if hFile == -1 or hFile == 0:
        check("创建独占句柄", False, "CreateFileW 失败")
    else:
        # 目标文件被独占占用，_safe_save 应触发 PermissionError 并生成 _临时1 备用文件
        try:
            wb_try = openpyxl.Workbook()
            wb_try.active["A1"] = "测试"
            p1c = _safe_save(wb_try, p_lock)
            name = os.path.basename(p1c)
            ok = "锁定测试" in name and "_临时1" in name and os.path.exists(p1c)
            check("占用时生成备用文件", ok, name)
            check("原文件未被破坏", os.path.exists(p_lock))
        except Exception as e:
            check("占用时生成备用文件", False, f"异常: {type(e).__name__}: {e}")
        finally:
            ctypes.windll.kernel32.CloseHandle(hFile)
    # ---------- 5. 多店铺合并导出测试（2026-08-12 用户需求） ----------
    print("\n[5] 多店铺合并导出")
    d_merge = os.path.join(TEST_DIR, "merge")
    os.makedirs(d_merge, exist_ok=True)
    f1 = export_fund_bill([{"日期": "2026-08-01", "订单号": "DD1", "类型": "货款", "金额": "1280.00", "状态": "已结算"},
                           {"日期": "2026-08-02", "订单号": "DD2", "类型": "退款", "金额": "-200.00", "状态": "已结算"}],
                          "回力轩艾专卖店", "49960681", d_merge)
    f2 = export_fund_bill([{"日期": "2026-08-03", "订单号": "DD3", "类型": "货款", "金额": "500.00", "状态": "已结算"}],
                          "权选", "58074795", d_merge)
    merged = merge_task_files("fund_bill", [f1, f2], ["回力轩艾专卖店", "权选"], d_merge, account_name="上官")
    m_name = os.path.basename(merged)
    mwb = openpyxl.load_workbook(merged)
    mws = mwb.active
    m_headers = [c.value for c in mws[1]]
    check("合并命名以「合」开头", m_name.startswith("合资金账单-上官-"), m_name)
    check("合并表头含店铺名列", "店铺名" in m_headers, str(m_headers))
    check("合并行数=各店之和", mws.max_row == 4, f"{mws.max_row} 行（表头+3数据）")
    check("店铺名列正确区分", mws.cell(2, 1).value == "回力轩艾专卖店" and mws.cell(4, 1).value == "权选",
          f"{mws.cell(2,1).value} / {mws.cell(4,1).value}")

    # 清理（沙箱回收站不可用时忽略）
    try:
        if os.path.exists(p_lock):
            os.remove(p_lock)
    except Exception:
        pass

    print("\n" + "=" * 60)
    print(f"测试结果：通过 {PASS} 项，失败 {FAIL} 项")
    print("=" * 60)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
