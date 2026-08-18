# -*- coding: utf-8 -*-
# 临时实测脚本：验证全局导出互斥锁跨进程互斥（2026-08-16）
# 用法：python _test_global_lock.py <进程ID> <sleep秒>
# 两个进程同时跑，各自 acquire → sleep → release，看是否只有一个能拿到锁
import sys
import time
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from service import acquire_global_export_lock, release_global_export_lock

pid = sys.argv[1] if len(sys.argv) > 1 else "A"
sleep_sec = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0

print(f"[P{pid}] 尝试获取全局锁 @ {time.strftime('%H:%M:%S')}...")
ok = acquire_global_export_lock(desc=f"test-{pid}")
print(f"[P{pid}] 获取结果: {'✅ 成功（独占）' if ok else '❌ 失败（已被占用）'}")

if ok:
    print(f"[P{pid}] 持锁 {sleep_sec}s...")
    time.sleep(sleep_sec)
    release_global_export_lock()
    print(f"[P{pid}] 已释放")
else:
    print(f"[P{pid}] 未获锁，直接退出")

# 输出残留锁状态供检查
import json
lf = os.path.join(r"D:\测试\shared_locks", "global_export.lock")
if os.path.exists(lf):
    with open(lf, encoding="utf-8") as f:
        print(f"[P{pid}] 锁文件内容: {f.read()}")
else:
    print(f"[P{pid}] 锁文件不存在（已释放干净）")
