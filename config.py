# config.py
# 下载导出账单软件 - 配置文件
# 功能：从抖店/千川后台导出账单数据为 WPS 表格（xlsx）

import os

# ==================== 店铺列表 ====================
# 每个店铺条目：name=店铺名（用于文件名），url=资金账单页面地址，
#               shop_id=店铺ID（千川流水对账命名用，务必填「绑定店铺」行的店铺ID，
#                       不能填千川账户头像下的账户ID！参考：听曼 店铺ID=290166323，
#                       千川账户ID=1868877995038793 不可用）
SHOPS = [
    {
        "name": "YEAE听曼专卖店",
        "shop_id": "290166323",   # 店铺ID（千川流水对账命名用）
        "url": "https://fxg.jinritemai.com/ffa/mshop/shop/account/bill-manage",
    },
    {
        "name": "示例店铺-上官",
        "shop_id": "000000",
        "url": "https://fxg.jinritemai.com/ffa/mshop/shop/account/bill-manage",
    },
]

# ==================== 多账号配置 ====================
# 每个账号有独立的登录态文件（storage/auth_xxx.json）
# 登录时输入账号名，采集时选择账号
# 说明：本软件已与抖店体验分采集系统(doudian-scraper)隔离，
#       不再自动读取外部登录态；需自行在此配置账号并扫码登录。
ACCOUNTS = {
    "默认": {
        "auth_file": "storage/auth.json",
        "shops": SHOPS,  # 可为此账号单独配置店铺列表
    },
}

# ==================== 通用配置 ====================
# 2026-08-15 修复：所有目录改为基于 __file__ 的【绝对路径】——
#   消除 cwd（工作目录）依赖：之前从非项目根目录启动实例时，
#   "storage"/"output"/"log" 相对路径解析失败 → 假"无登录态"/输出错位。
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG = {
    "headless": False,          # 是否无头模式
    "slow_mo": 300,             # 浏览器操作间隔（毫秒）
    "timeout": 45000,           # 页面加载超时（毫秒）
    "output_dir": os.path.join(BASE_DIR, "output"),           # 导出文件目录（绝对路径）
    "screenshot_dir": os.path.join(BASE_DIR, "output", "screenshots"),  # 账号中心截图目录（绝对路径）
    "log_dir": os.path.join(BASE_DIR, "log"),                 # 日志目录（绝对路径）
    "default_days": 30,         # 默认日期范围（天）
}

# 导出文件命名规则（用户要求）：
#   资金账单-店铺名-ID-软件.xlsx
#   税务登记-店铺名-ID-软件.xlsx
#   盘点-店铺名-ID-软件.xlsx
#   店铺名-ID-推广-千川账号ID-软件.xlsx  （2026-08-13 用户新命名规范）
FILE_PREFIX = {
    "fund_bill": "资金账单",
    "tax_report": "税务登记",
    "account_center": "盘点",
    "qianchuan_bill": "推广",
}
FILE_SUFFIX = "软件"
