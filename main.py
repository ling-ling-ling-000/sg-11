# main.py
# 下载导出账单软件 - 命令行主入口
# 流程：选账号 → 选店铺 → 选日期范围 → 选任务类型 → 采集导出 → 输出文件清单
# 约定：交互全部在本文件；service.py 保持无 input()（为后续 Web 化预留）

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import SHOPS, ACCOUNTS, CONFIG
from service import (
    setup_logging,
    ensure_login,
    run_task,
    default_date_range,
    get_accounts_with_status,
    AccountNotAuthenticatedError,
)

TASK_NAMES = {
    "1": ("fund_bill", "资金账单导出"),
    "2": ("tax_report", "涉税信息报送数据导出"),
    "3": ("account_center", "账号中心页面截图数据"),
    "4": ("qianchuan_bill", "巨量千川流水对账"),
}


def banner():
    print()
    print("=" * 60)
    print("  下载导出账单软件 v1.0")
    print("  数据源：抖店后台 + 巨量千川")
    print("  输出：WPS 表格（xlsx）")
    print("=" * 60)
    print()


def select_account():
    """选择账号"""
    accounts = get_accounts_with_status()
    if not accounts:
        print("未发现任何账号配置/登录态！")
        sys.exit(1)

    print("\n[1/4] 选择账号：")
    for i, a in enumerate(accounts, start=1):
        mark = "✓" if a["authenticated"] else "✗(需登录)"
        print(f"  {i}. {a['name']} {mark}")

    while True:
        choice = input(f"请输入编号 (1-{len(accounts)})：").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(accounts):
            acct = accounts[int(choice) - 1]
            if not acct["authenticated"]:
                print(f"账号「{acct['name']}」未登录，请先扫码登录...")
                try:
                    ensure_login(acct["name"])
                except AccountNotAuthenticatedError as e:
                    print(f"  ✗ {e}")
                    sys.exit(1)
            return acct["name"]
        print("输入无效，请重试")


def select_shop(account_name):
    """选择店铺"""
    shops = ACCOUNTS.get(account_name, {}).get("shops") or SHOPS
    print(f"\n[2/4] 选择店铺（账号：{account_name}）：")
    for i, s in enumerate(shops, start=1):
        print(f"  {i}. {s['name']}")
    while True:
        choice = input(f"请输入编号 (1-{len(shops)})：").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(shops):
            return shops[int(choice) - 1]
        print("输入无效，请重试")


def select_date_range():
    """选择日期范围"""
    default_start, default_end = default_date_range(CONFIG["default_days"])
    print(f"\n[3/4] 选择日期范围（默认近 {CONFIG['default_days']} 天）：")
    start = input(f"  开始日期 [{default_start}]：").strip() or default_start
    end = input(f"  结束日期 [{default_end}]：").strip() or default_end
    return start, end


def select_task():
    """选择导出任务"""
    print("\n[4/4] 选择导出任务：")
    all_keys = list(TASK_NAMES.keys())
    for key in all_keys:
        print(f"  {key}. {TASK_NAMES[key][1]}")
    print(f"  {len(all_keys)+1}. 全部导出")
    while True:
        choice = input(f"请输入编号 (1-{len(all_keys)+1})：").strip()
        if choice in TASK_NAMES:
            return [TASK_NAMES[choice][0]]
        if choice == str(len(all_keys) + 1):
            return [TASK_NAMES[k][0] for k in all_keys]
        print("输入无效，请重试")


# 任务ID → (类型, 中文名) 反查
TASK_ID_BY_TYPE = {v[0]: k for k, v in TASK_NAMES.items()}


def main():
    setup_logging()
    banner()

    account_name = select_account()
    shop = select_shop(account_name)
    start_date, end_date = select_date_range()
    task_types = select_task()

    print(f"\n开始执行：账号[{account_name}] 店铺[{shop['name']}] 日期[{start_date} ~ {end_date}]")
    print(f"任务：{', '.join(task_types)}\n")

    results = []
    for task in task_types:
        task_id = TASK_ID_BY_TYPE.get(task)
        task_label = TASK_NAMES.get(task_id, (None, task))[1] if task_id else task
        print(f"── 正在执行：{task_label} ──")
        try:
            path = run_task(task, account_name, shop, start_date, end_date)
            results.append((task, True, path))
            print(f"  ✓ 导出成功：{path}")
        except Exception as e:
            results.append((task, False, str(e)))
            print(f"  ✗ 执行失败：{e}")
        print()

    # 汇总
    print("=" * 60)
    print("导出结果汇总：")
    ok = [r for r in results if r[1]]
    fail = [r for r in results if not r[1]]
    for _, success, path in results:
        mark = "✓" if success else "✗"
        print(f"  {mark} {path if success else '失败: ' + path}")
    print(f"\n成功 {len(ok)} 项，失败 {len(fail)} 项")
    print("导出目录：" + os.path.abspath(CONFIG["output_dir"]))
    print("=" * 60)


if __name__ == "__main__":
    main()
