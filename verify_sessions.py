# -*- coding: utf-8 -*-
"""逐账号实测登录态：关 9222 → browser_control 加载 auth → 看页面是否工作台（非 headless，可靠）。
2026-08-17 用户要求「检查登录态文件是否都还可用」（第三次，需实测证据）。
"""
import ctypes
import json
import subprocess
import time
import urllib.request

PY = r"C:\Users\Administrator\.workbuddy\binaries\python\versions\3.13.12\python.exe"
CWD = r"D:\测试\down_bill_software"
ACCTS = ["上官-1", "上官-2", "上官-3", "上官-4", "上官-5", "上官-6"]


def kill_9222():
    out = subprocess.run(["netstat", "-ano"], capture_output=True).stdout
    if not out:
        return
    text = out.decode("gbk", errors="ignore")
    pids = set()
    for line in text.splitlines():
        if ":9222" in line and "LISTEN" in line:
            pids.add(line.split()[-1])
    for pid in pids:
        try:
            h = ctypes.windll.kernel32.OpenProcess(1, False, int(pid))  # PROCESS_TERMINATE
            if h:
                ctypes.windll.kernel32.TerminateProcess(h, 1)
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            pass
    time.sleep(2)


def get_page_url():
    try:
        tabs = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=3).read())
        for t in tabs:
            if t.get("type") == "page":
                return t.get("url", "")
    except Exception:
        pass
    return ""


print("=== 逐账号登录态实测（9222 加载 auth 文件，非 headless）===")
results = {}
for acct in ACCTS:
    kill_9222()
    p = subprocess.Popen([PY, "browser_control.py", acct], cwd=CWD,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(14)
    url = get_page_url()
    if url and "login" not in url and "jinritemai" in url:
        results[acct] = "有效"
    elif url and "login" in url:
        results[acct] = "失效(登录页)"
    else:
        results[acct] = "异常(无页面)"
    print(f"  {acct}: {results[acct]}  |  {url[:55]}")
    # 关闭当前验证用的浏览器
    kill_9222()

print("=== 最终结论 ===")
for a, r in results.items():
    print(f"  {a}: {r}")
