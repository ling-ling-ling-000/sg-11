# -*- coding: utf-8 -*-
# browser_mark.py — 手动挂牌/摘牌/查牌工具（2026-08-18 账号标签隔离方案）
# ============================================================
# 用途：9222 受控浏览器的账号标签管理。
#   正常流程：browser_control.py 启动浏览器时自动挂牌、浏览器退出时自动摘牌；
#   本工具用于【手动开的浏览器】（没用脚本启动）时补挂，或查看/清除标签。
# 用法：
#   python browser_mark.py 上官-5    补挂（挂牌前校验 9222 在运行）
#   python browser_mark.py --show    查牌（显示当前标签）
#   python browser_mark.py --clear   摘牌（删除标签）
#   python browser_mark.py --verify 上官-5   校验（挂的牌与账号是否一致）
# ============================================================

import os
import sys
import json
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from service import _write_browser_tag, _clear_browser_tag, _read_browser_tag

PORT = 9222


def _browser_running():
    """检查 9222 浏览器是否在运行（有页面）"""
    try:
        tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=3).read())
        pages = [t for t in tabs if t.get("type") == "page"]
        return len(pages) > 0, len(pages)
    except Exception:
        return False, 0


def show():
    tag = _read_browser_tag(PORT)
    if tag is None:
        print(f"ℹ️  9222 当前【未挂牌】")
        return
    ts = time.strftime("%m-%d %H:%M", time.localtime(tag.get("ts", 0))) if tag.get("ts") else "?"
    print(f"ℹ️  9222 当前挂牌：{tag.get('account')}（{ts}，pid={tag.get('pid')}）")


def mark(account):
    running, pages = _browser_running()
    if not running:
        print(f"❌ 9222 浏览器未运行（无法补挂）——请先启动浏览器（browser_control.py 或手动开）")
        sys.exit(1)
    print(f"ℹ️  9222 浏览器在运行（{pages} 个页面）")
    print(f"⚠️  请确认浏览器里当前登录的确实是「{account}」！")
    if _write_browser_tag(account, PORT):
        print(f"✅ 已挂牌：{account}")
        show()
    else:
        print(f"❌ 挂牌失败")
        sys.exit(1)


def clear():
    _clear_browser_tag(PORT)
    print(f"✅ 已摘牌（9222 不再归属任何账号，复用会被拒绝直到重新挂牌）")


def verify(account):
    tag = _read_browser_tag(PORT)
    if tag is None:
        print(f"❌ 校验失败：9222 未挂牌（需先挂牌）")
        sys.exit(1)
    if tag.get("account") == account:
        print(f"✅ 校验通过：挂牌「{tag.get('account')}」== 请求「{account}」")
    else:
        print(f"❌ 校验失败：挂牌「{tag.get('account')}」≠ 请求「{account}」——请关闭浏览器后用 {account} 登录态重开")
        sys.exit(1)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(0)
    if args[0] == "--show":
        show()
    elif args[0] == "--clear":
        clear()
    elif args[0] == "--verify" and len(args) > 1:
        verify(args[1])
    elif args[0] == "--verify":
        print("用法：python browser_mark.py --verify 账号名")
        sys.exit(1)
    elif len(args) == 1:
        mark(args[0])
    else:
        print(__doc__)
        sys.exit(1)
