# -*- coding: utf-8 -*-
"""
8005 服务启动前沙盒预检（2026-08-12 新增）

背景：8005 服务若在 WorkBuddy 沙盒内启动，删除文件功能会失效
      （safe-delete 钩子劫持 os.remove → 回收站不可用 → SAFE_DELETE_FAIL_CLOSED）。
本脚本验证"当前终端环境启动的服务，删除功能是否正常"。

用法：python sandbox_check.py
  ✅ 输出通过 → 当前环境启动 8005 删除功能正常
  ❌ 输出失败 → 当前环境在沙盒内，须换启动方式（用户正常终端 / 无沙盒方式）

注意：判定标准是【回收站可用性】，不是 shim 是否加载
      （WorkBuddy 的 python 总会加载 shim，但沙盒外回收站可用照样能删）。
"""
import os

BASE = os.path.dirname(os.path.abspath(__file__))
fp = os.path.join(BASE, "output", ".sandbox_check.tmp")


def main():
    try:
        with open(fp, "w", encoding="utf-8") as f:
            f.write("sandbox check")
        os.remove(fp)
        print("✅ 沙盒预检通过：os.remove 正常（回收站可用），本环境启动 8005 服务删除功能正常")
        return 0
    except Exception as e:
        print(f"❌ 沙盒预检失败：{type(e).__name__}: {str(e)[:150]}")
        print("   当前环境在 WorkBuddy 沙盒内！在此启动 8005 会导致删除文件功能失效。")
        print("   请改为：①用户正常 cmd/PowerShell 终端启动；②或 AI 助手用无沙盒方式启动")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
