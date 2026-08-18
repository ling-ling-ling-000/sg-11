# login_helper.py
# 下载导出账单软件 - 登录态管理模块（多账号 + 双平台）
# 支持：
#   1. 本项目的登录态（storage/auth_*.json）
#   2. 无登录态时启动浏览器弹二维码扫码
#   3. 抖店(fxg.jinritemai.com) 与 巨量千川(ad.oceanengine.com) 双平台登录

import os
import glob
from playwright.sync_api import sync_playwright

LOGIN_URL_DOUDIAN = "https://fxg.jinritemai.com/login"
LOGIN_URL_QIANCHUAN = "https://ad.oceanengine.com/login"
# 2026-08-15 修复：改为基于 __file__ 的绝对路径（原为相对 "storage"，
#   从非项目根目录启动进程时解析失败 → 假"无登录态"）
STORAGE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "storage")

# ==================== 系统隔离开关 ====================
# 背景：下载账单软件 与 抖店体验分采集系统(doudian-scraper) 已做信息隔离，
#       本软件不再读取/复用 doudian-scraper/storage/ 下的登录态。
# 说明：以下代码保留（不删除），便于日后用户指令「取消隔离」时恢复。
# 取消隔离方法：将 ISOLATED 改为 False 即可恢复跨系统登录态复用。
ISOLATED = True

# 复用现有 doudian-scraper 项目的登录态目录（仅 ISOLATED=False 时启用）
LEGACY_STORAGE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "doudian-scraper", "storage"))


def _get_auth_file(account_name="默认"):
    """根据账号名获取登录态文件路径"""
    return f"{STORAGE_DIR}/auth_{account_name}.json"


def ensure_storage_dir():
    """确保存储目录存在"""
    os.makedirs(STORAGE_DIR, exist_ok=True)


def is_authenticated(account_name="默认"):
    """检查指定账号是否已有有效登录态"""
    auth_file = _get_auth_file(account_name)
    return os.path.exists(auth_file) and os.path.getsize(auth_file) > 100


def _list_legacy_accounts():
    """（隔离模式禁用）复用 doudian-scraper 已有登录态"""
    legacy_accounts = []
    if ISOLATED:
        return legacy_accounts
    if os.path.isdir(LEGACY_STORAGE):
        for f in sorted(glob.glob(os.path.join(LEGACY_STORAGE, "auth_*.json"))):
            name = os.path.basename(f).replace("auth_", "").replace(".json", "")
            if os.path.getsize(f) > 100:
                legacy_accounts.append((f"{name}(复用)", f, os.path.getsize(f)))
    return legacy_accounts


def list_authenticated_accounts():
    """
    列出所有已有登录态的账号（仅本项目，隔离模式下不读取外部系统）
    返回: [(账号名, 登录态文件路径, 文件大小)]
    """
    ensure_storage_dir()
    accounts = []

    # 本项目的登录态
    for f in sorted(glob.glob(f"{STORAGE_DIR}/auth_*.json")):
        name = os.path.basename(f).replace("auth_", "").replace(".json", "")
        accounts.append((name, f, os.path.getsize(f)))

    # 隔离模式下不合并 doudian-scraper 登录态
    if not ISOLATED:
        existing = {a[0] for a in accounts}
        for name, f, size in _list_legacy_accounts():
            legacy_name = name.replace("(复用)", "")
            if legacy_name not in existing:
                accounts.append((name, f, size))

    return accounts


def get_auth_file_for_account(account_name="默认"):
    """返回账号的登录态文件路径"""
    # 隔离模式下，拒绝解析 (复用) 账号
    if account_name.endswith("(复用)") and ISOLATED:
        return _get_auth_file(account_name)
    # 处理带 (复用) 后缀的账号名（仅在取消隔离后启用）
    if account_name.endswith("(复用)"):
        legacy_name = account_name.replace("(复用)", "")
        f = os.path.join(LEGACY_STORAGE, f"auth_{legacy_name}.json")
        if os.path.exists(f):
            return f
    return _get_auth_file(account_name)



def do_login(account_name="默认", platform="doudian"):
    """
    执行登录流程：
    1. 打开有界面浏览器
    2. 跳转到对应平台登录页
    3. 等待用户手动完成登录（扫码）
    4. 保存登录态到文件

    Args:
        account_name: 账号名
        platform: "doudian"(抖店) 或 "qianchuan"(千川)
    """
    auth_file = _get_auth_file(account_name)
    ensure_storage_dir()

    login_url = LOGIN_URL_QIANCHUAN if platform == "qianchuan" else LOGIN_URL_DOUDIAN
    platform_name = "巨量千川" if platform == "qianchuan" else "抖店"

    print("=" * 60)
    print(f"{platform_name}登录助手 - [{account_name}]")
    print("=" * 60)
    print("即将打开浏览器，请完成登录（扫码或密码）...")
    print("登录成功后，程序会自动保存登录状态。")
    print("=" * 60)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, slow_mo=300)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        page.goto(login_url, wait_until="domcontentloaded")
        print(f"已打开登录页：{login_url}")
        print("请完成登录...")

        try:
            # 等待 URL 离开 login 页面（视为登录成功）
            page.wait_for_url(lambda url: "/login" not in url, timeout=300000)
            print("检测到登录成功！")
        except Exception:
            print("等待超时，请确认是否已登录...")
            input("按回车键继续保存登录状态...")

        context.storage_state(path=auth_file)
        print(f"登录状态已保存至：{auth_file}")


if __name__ == "__main__":
    import sys

    print("可用登录态账号：")
    for name, path, size in list_authenticated_accounts():
        print(f"  {name} ({size} bytes) -> {path}")

    if len(sys.argv) > 1:
        acct = sys.argv[1]
        plat = sys.argv[2] if len(sys.argv) > 2 else "doudian"
        do_login(acct, plat)
