#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PadAsPhone-CamCoop —— 摄像头协同检测工具（PC 侧，通过 adb 读取平板信息）

它怎么判断“这台平板支不支持摄像头协同”？

  电脑端（小米电脑管家）的 MiDistCameraClient.log 里，平板会通过“小米互联 /
  分布式硬件”上报自己的硬件元数据。如果这条记录里有

      dh_owner: com.xiaomi.vtcamera   （dh_type: 2 就是 CAMERA）
      并且 dh_attr 里有 "cameraId"

  就说明这台平板有“摄像头协同”的摄像头硬件提供者 —— 这是支持的前提。
  至于能不能用，只差电脑端按 device_type 过滤这一步：
      PHONE=1 -> 接受，创建虚拟摄像头
      PAD=2   -> 打 "[Hardware]Not phone, ignore" 丢掉
  PadAsPhone-CamCoop 模块改的就是这个 device_type。

本工具“模拟一次电脑 <-> 平板的交互”：
  结束 MiSmartShareHost 进程（会自动拉起）-> 电脑端重新发现平板 ->
  平板重新上报硬件 -> 抓新的 [Hardware]OnHardwareOnline 记录并解析。
  如果一直等不到，会强停一次平板的互联服务（com.xiaomi.mi_connect_service /
  com.milink.service）再重试。整个过程不改任何配置，只重启进程。

用法：
  python tools\\check_camcoop.py                # 自动检测 + 触发一次
  python tools\\check_camcoop.py --no-trigger   # 只看现有日志，不重启任何进程
  python tools\\check_camcoop.py --serial 85603108 --adb "D:\\camcoop-tc\\sdk\\platform-tools\\adb.exe"
  python tools\\check_camcoop.py --report report.txt

注意：
  - 需要 adb + USB 调试（用来读平板信息、必要时强停服务）；
  - 需要在装有小米电脑管家的 Windows 电脑上运行（读它的日志）；
  - 只在 Pad 6 Pro / HyperOS 3.0（构建号 OS3.0.306.4.WMYCNXM；系统属性 ro.mi.os.version.name 显示 4.0）/ 小米电脑管家 6.0.0.39 上验证过。
"""

import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import time

PAD_LOG_DIR = "/data/data/com.milink.service/cache/debug_log/"
PAD_CAM_PATTERN = "createLocalHardwareInfo, dhOwner=com.xiaomi.vtcamera"
HOST_IMAGE = "MiSmartShareHost.exe"
DEVICE_TYPE_NAMES = {0: "NONE", 1: "PHONE", 2: "PAD", 4: "PC"}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def run(cmd, timeout=30):
    """跑一个命令，返回 CompletedProcess（文本、UTF-8、错误替换）。"""
    return subprocess.run(
        cmd, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def adb_shell(adb, serial, cmd, timeout=25):
    return run([adb, "-s", serial, "shell", cmd], timeout=timeout)


def resolve_adb(explicit):
    if explicit:
        return explicit
    for env in ("CAMCOOP_ADB", "ADB_PATH", "ADB"):
        v = os.environ.get(env)
        if v and os.path.isfile(v):
            return v
    found = shutil.which("adb")
    if found:
        return found
    candidates = [
        r"D:\camcoop-tc\sdk\platform-tools\adb.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe"),
    ]
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return None


def resolve_pc_log(explicit):
    if explicit:
        return explicit if os.path.exists(explicit) else None
    program_data = os.environ.get("ProgramData", r"C:\ProgramData")
    candidates = [
        os.path.join(program_data, "MI", "AIoT", "Log", "MiDistCameraClient.log"),
        os.path.join(program_data, "Xiaomi", "AIoT", "Log", "MiDistCameraClient.log"),
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    base = os.path.join(program_data, "MI")
    if os.path.isdir(base):
        for root, _dirs, files in os.walk(base):
            if "MiDistCameraClient.log" in files:
                return os.path.join(root, "MiDistCameraClient.log")
    return None


def load_lines(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


def list_adb_devices(adb):
    p = run([adb, "devices"])
    out = []
    for line in p.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ("device", "offline", "unauthorized", "no permissions"):
            out.append((parts[0], parts[1]))
    return out


# --------------------------------------------------------------------------- #
# 平板侧读取
# --------------------------------------------------------------------------- #
def get_prop_map(adb, serial):
    p = adb_shell(adb, serial, "getprop")
    props = {}
    for line in p.stdout.splitlines():
        m = re.match(r"^\[(.*?)\]\s*:\s*\[(.*?)\]\s*$", line.strip())
        if m:
            props[m.group(1)] = m.group(2)
    return props


def pad_grep_count(adb, serial, filename):
    cmd = 'grep -c "{}" {}{}'.format(PAD_CAM_PATTERN, PAD_LOG_DIR, filename)
    try:
        p = adb_shell(adb, serial, cmd)
    except Exception:
        return None
    s = p.stdout.strip()
    return int(s) if s.isdigit() else None


def pad_file_exists(adb, serial, filename):
    try:
        p = adb_shell(adb, serial, 'test -f "{}{}" && echo yes'.format(PAD_LOG_DIR, filename))
    except Exception:
        return None
    return p.stdout.strip() == "yes"


def pad_package_installed(adb, serial, pkg):
    try:
        p = adb_shell(adb, serial, "pm path " + pkg)
    except Exception:
        return None
    return p.stdout.strip().startswith("package:")


def collect_pad(adb, serial):
    info = {}
    try:
        props = get_prop_map(adb, serial)
    except Exception:
        props = {}
    info["model"] = props.get("ro.product.model", "?")
    info["marketname"] = props.get("ro.product.marketname") or props.get("ro.product.model", "")
    info["brand"] = props.get("ro.product.brand", "")
    info["device"] = props.get("ro.product.device", "")
    info["hyperos"] = props.get("ro.mi.os.version.name") or props.get("ro.miui.ui.version.name") or ""
    info["hyperos_is_hyperos"] = bool(props.get("ro.mi.os.version.name"))
    info["hyperos_code"] = props.get("ro.mi.os.version.code", "")
    info["android"] = props.get("ro.build.version.release", "")
    info["sdk"] = props.get("ro.build.version.sdk", "")
    info["characteristics"] = props.get("ro.build.characteristics", "")

    info["mi_connect"] = pad_package_installed(adb, serial, "com.xiaomi.mi_connect_service")
    info["milink"] = pad_package_installed(adb, serial, "com.milink.service")
    info["module_installed"] = pad_package_installed(adb, serial, "com.camcoop.padphone")

    info["device_id"] = ""
    try:
        p = adb_shell(
            adb, serial,
            "cat /data/data/com.milink.service/shared_prefs/distributed_hardware_setting.xml",
        )
        m = re.search(r'<string name="local_device_id">([^<]+)</string>', p.stdout)
        if m:
            info["device_id"] = m.group(1)
    except Exception:
        pass

    info["vtcamera_running"] = None
    try:
        p = adb_shell(adb, serial, "ps -A")
        info["vtcamera_running"] = "com.xiaomi.vtcamera" in p.stdout
    except Exception:
        pass

    info["hw_log"] = pad_grep_count(adb, serial, "com.milink.crossdeviceservice.log")
    info["hw_log_old"] = pad_grep_count(adb, serial, "com.milink.crossdeviceservice.log.1")
    info["vtcamera_log"] = pad_file_exists(adb, serial, "com.xiaomi.vtcamera.log")
    return info


def pad_has_camera_evidence(info):
    if info.get("vtcamera_running"):
        return True
    if (info.get("hw_log") or 0) > 0 or (info.get("hw_log_old") or 0) > 0:
        return True
    return False


# --------------------------------------------------------------------------- #
# 电脑端日志解析
# --------------------------------------------------------------------------- #
def parse_hardware_event(line):
    """解析一行 [Hardware]OnHardwareOnline/OnHardwareOffline，失败返回 None。"""
    online = "[Hardware]OnHardwareOnline" in line
    offline = "[Hardware]OnHardwareOffline" in line
    if not (online or offline):
        return None

    m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})", line)
    ts = m.group(1) if m else ""

    m = re.search(r"device_id: ([^,]+), device_name: (.*?), device_type: (\d+), dh_attr:", line)
    if not m:
        # 兜底：有些版本不打印 dh_attr
        m = re.search(r"device_id: ([^,]+), device_name: (.*?), device_type: (\d+)", line)
    if not m:
        return None

    dev_id, dev_name, dev_type = m.group(1), m.group(2), int(m.group(3))

    attr = ""
    if "dh_attr: " in line:
        attr = line.split("dh_attr: ", 1)[1].split(", dh_id: ", 1)[0]

    owner, dh_type = "", -1
    m2 = re.search(r"dh_owner: ([^,]+), dh_property: ([^,]+), dh_type: (\d+)", line)
    if m2:
        owner, dh_type = m2.group(1), int(m2.group(3))

    return {
        "kind": "online" if online else "offline",
        "ts": ts,
        "id": dev_id,
        "name": dev_name,
        "type": dev_type,
        "attr": attr,
        "cameras": attr.count('"cameraId"'),
        "facings": re.findall(r'"facing"\s*:\s*"([^"]+)"', attr),
        "owner": owner,
        "dh_type": dh_type,
    }


def event_matches(ev, device_id, device_name):
    if device_id and ev["id"].lower() == device_id.lower():
        return True
    if device_name:
        a, b = ev["name"].strip().lower(), device_name.strip().lower()
        if a == b:
            return True
        # 兼容市场名和日志名不完全一致（例如多了后缀）
        if len(b) >= 5 and (b in a or a in b):
            return True
    return False


def event_summary(ev):
    type_name = DEVICE_TYPE_NAMES.get(ev["type"], str(ev["type"]))
    faces = ", ".join(ev["facings"]) if ev["facings"] else "-"
    return (
        "{}  名称='{}'  device_type={} ({})  dh_owner={}  dh_type={}  摄像头={} 个 [{}]".format(
            ev["ts"], ev["name"], ev["type"], type_name,
            ev["owner"] or "?", ev["dh_type"], ev["cameras"], faces,
        )
    )


def find_latest_online(lines, device_id, device_name):
    latest = None
    for ln in lines:
        ev = parse_hardware_event(ln)
        if ev and ev["kind"] == "online" and event_matches(ev, device_id, device_name):
            latest = ev
    return latest


def seen_device_names(lines, limit=30000):
    names = []
    for ln in lines[-limit:]:
        ev = parse_hardware_event(ln)
        if ev and ev["kind"] == "online":
            n = ev["name"].strip()
            if n not in names:
                names.append(n)
    return names


def wait_for_new_online(pc_log, start_count, device_id, device_name, timeout):
    deadline = time.time() + timeout
    while True:
        try:
            lines = load_lines(pc_log)
        except OSError:
            return None, []
        base = start_count if len(lines) >= start_count else 0
        for ln in lines[base:]:
            ev = parse_hardware_event(ln)
            if ev and ev["kind"] == "online" and event_matches(ev, device_id, device_name):
                return ev, lines
        if time.time() >= deadline:
            return None, lines
        time.sleep(0.5)


# --------------------------------------------------------------------------- #
# 触发一次“电脑 <-> 平板”的发现
# --------------------------------------------------------------------------- #
def list_host_pids():
    try:
        p = run(
            ["tasklist", "/FI", "IMAGENAME eq " + HOST_IMAGE, "/FO", "CSV", "/NH"],
            timeout=15,
        )
    except Exception:
        return []
    pids = []
    for ln in p.stdout.splitlines():
        row = next(csv.reader([ln]), [])
        if len(row) >= 2 and row[0].strip().lower() == HOST_IMAGE.lower():
            try:
                pids.append(int(row[1]))
            except ValueError:
                pass
    return pids


def kill_host_process():
    try:
        p = run(["taskkill", "/F", "/IM", HOST_IMAGE], timeout=20)
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="PadAsPhone-CamCoop 摄像头协同检测（模拟一次电脑<->平板交互）"
    )
    parser.add_argument("--adb", help="adb.exe 路径（默认从 PATH / 环境变量查找）")
    parser.add_argument("--serial", help="adb 设备序列号（默认取唯一的在线设备）")
    parser.add_argument("--pc-log", help="MiDistCameraClient.log 路径")
    parser.add_argument("--no-trigger", action="store_true", help="只看已有日志，不重启 MiSmartShareHost")
    parser.add_argument("--no-pad-restart", action="store_true", help="等待失败时不强停平板互联服务")
    parser.add_argument("--timeout", type=float, default=20.0, help="每次等待新日志的秒数（默认 20）")
    parser.add_argument("--report", help="把输出保存为 UTF-8 文本文件（如 report.txt）")
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    report_lines = []

    def say(s=""):
        report_lines.append(s)
        print(s)

    say("==== PadAsPhone-CamCoop 摄像头协同检测 ====")
    say("时间: " + time.strftime("%Y-%m-%d %H:%M:%S"))

    adb = resolve_adb(args.adb)
    if not adb:
        say("")
        say("[错误] 找不到 adb.exe。请安装 Android platform-tools，或把 adb 加到 PATH，")
        say("       或用 --adb 指定路径（如 --adb \"D:\\platform-tools\\adb.exe\"）。")
        return 2
    say("adb: " + adb)

    try:
        devices = list_adb_devices(adb)
    except FileNotFoundError:
        say("[错误] 无法执行 adb: " + adb)
        return 2
    except Exception as e:  # noqa: BLE001
        say("[错误] 运行 adb devices 失败: " + str(e))
        return 2

    online = [d for d in devices if d[1] == "device"]
    serial = args.serial
    if serial:
        if (serial, "device") not in devices:
            say("[错误] adb 里没有处于 device 状态的 {}。当前: {}".format(serial, devices))
            return 2
    else:
        if not online:
            say("[错误] 没有在线的 adb 设备。请检查 USB 调试授权（adb devices 里应为 device）。")
            if devices:
                say("       当前: " + str(devices))
            return 2
        if len(online) > 1:
            say("[错误] 发现多个在线设备，请用 --serial 指定一个: " + str([d[0] for d in online]))
            return 2
        serial = online[0][0]

    say("adb 序列号: " + serial)
    say("")

    # ---- 平板侧 ----
    info = collect_pad(adb, serial)
    say("[平板侧]")
    model_line = "{} ({} / {})".format(info["model"], info["device"], info["brand"])
    say("  型号: " + model_line)
    os_label = "HyperOS" if info.get("hyperos_is_hyperos") else ("MIUI" if info["hyperos"] else "")
    if info["hyperos_code"]:
        sys_line = "{} {} (code {}) ".format(os_label, info["hyperos"] or "?", info["hyperos_code"])
    else:
        sys_line = "{} {} ".format(os_label, info["hyperos"] or "?")
    sys_line += "/ Android {} (SDK {})".format(info["android"] or "?", info["sdk"] or "?")
    say("  系统: " + sys_line)
    if info["marketname"] and info["marketname"] != info["model"]:
        say("  市场名: " + info["marketname"])
    if info["device_id"]:
        say("  本机 device_id: " + info["device_id"])

    def yn(v, yes="已安装", no="未安装", unknown="读取失败"):
        return unknown if v is None else (yes if v else no)

    say("  互联组件: com.xiaomi.mi_connect_service={}, com.milink.service={}".format(
        yn(info["mi_connect"]), yn(info["milink"])))
    say("  PadAsPhone-CamCoop 模块: " + yn(info["module_installed"]))
    say("  vtcamera 进程: " + ("运行中" if info["vtcamera_running"] else
                                ("未见" if info["vtcamera_running"] is False else "读取失败")))

    def count_text(cur, old):
        parts = []
        parts.append("当前日志 {} 条".format(cur) if cur is not None else "当前日志 读取失败")
        parts.append("轮转日志 {} 条".format(old) if old is not None else "轮转日志 读取失败")
        return "，".join(parts)

    say("  createLocalHardwareInfo(vtcamera) 日志: " + count_text(info["hw_log"], info["hw_log_old"]))
    say("")

    # ---- 电脑端日志 ----
    pc_log = resolve_pc_log(args.pc_log)
    if not pc_log:
        say("[电脑端日志] 没找到 MiDistCameraClient.log。")
        say("  请确认：这是装了小米电脑管家的 Windows 电脑；或使用 --pc-log 指定路径。")
        return 2
    say("[电脑端日志]")
    say("  路径: " + pc_log)
    try:
        lines = load_lines(pc_log)
    except OSError as e:
        say("[错误] 读取日志失败: " + str(e))
        return 2

    target_id = info["device_id"]
    target_name = info["marketname"]
    latest_existing = find_latest_online(lines, target_id, target_name)
    if latest_existing:
        say("  最近一次匹配这台平板的硬件上线:")
        say("    " + event_summary(latest_existing))
    else:
        say("  现有日志里还没有匹配这台平板的硬件上线记录。")
        seen = seen_device_names(lines)
        if seen:
            say("  日志里出现过的其他设备: " + ", ".join(seen[:6]))
    say("")

    # ---- 触发交互 ----
    start_count = len(lines)
    triggered = False
    new_event = None
    gate_count = 0
    lines_after = lines

    if args.no_trigger:
        say("[触发] 已按 --no-trigger 跳过（只看现有记录）。")
    else:
        say("[触发：模拟一次电脑 <-> 平板交互]")
        say("  将结束 MiSmartShareHost（会自动拉起）让电脑端重新发现平板；")
        say("  如果此时正在用平板摄像头开会会被短暂中断。")
        before = list_host_pids()
        if before:
            say("  当前 MiSmartShareHost PID: " + ", ".join(str(x) for x in before))
        else:
            say("  当前未见 MiSmartShareHost 在运行（请确认小米电脑管家已打开）。")
        rc, msg = kill_host_process()
        if rc == 0:
            say("  已结束 MiSmartShareHost，等待它自动拉起…")
        elif before:
            say("  结束 MiSmartShareHost 失败 (rc={})：{}".format(rc, msg[:200]))
            say("  如果失败，请尝试手动在任务管理器结束它，或以管理员身份重跑本工具。")
            say("  仍然继续等待日志更新…")
        triggered = True

        # 等它重新起来（最多 10 秒），让用户看到 PID 变化
        new_pids = []
        for _ in range(10):
            time.sleep(1)
            new_pids = list_host_pids()
            if new_pids:
                break
        if new_pids:
            say("  MiSmartShareHost 已重新启动: PID " + ", ".join(str(x) for x in new_pids))
        else:
            say("  10 秒内未观察到 MiSmartShareHost 重启；继续等待日志…")

        new_event, lines_after = wait_for_new_online(
            pc_log, start_count, target_id, target_name, args.timeout)
        if new_event:
            say("  收到新的硬件上线记录:")
            say("    " + event_summary(new_event))
        else:
            say("  在 {:.0f} 秒内没有等到新的 OnHardwareOnline 记录。".format(args.timeout))

        if not new_event and not args.no_pad_restart:
            say("")
            say("[重试] 强停平板互联服务（会自己拉起），让平板重新上报一次…")
            for pkg in ("com.xiaomi.mi_connect_service", "com.milink.service"):
                try:
                    p = adb_shell(adb, serial, "am force-stop " + pkg)
                    err = p.stderr.strip()
                    say("  am force-stop {}: {}".format(pkg, "完成" if p.returncode == 0 else "失败 " + err[:120]))
                except Exception as e:  # noqa: BLE001
                    say("  am force-stop {}: 异常 {}".format(pkg, e))
            time.sleep(10)
            if list_host_pids():
                kill_host_process()
                say("  再次结束 MiSmartShareHost，等待它重新拉起并重新发现平板…")
                time.sleep(2)
            new_event, lines_after = wait_for_new_online(
                pc_log, start_count, target_id, target_name, args.timeout)
            if new_event:
                say("  收到新的硬件上线记录:")
                say("    " + event_summary(new_event))
            else:
                say("  仍然没有等到新的 OnHardwareOnline 记录。")

        base = start_count if len(lines_after) >= start_count else 0
        gate_count = sum(1 for ln in lines_after[base:] if "[Hardware]Not phone, ignore" in ln)
        if gate_count:
            say("  本次触发后的新日志里出现 {} 条 [Hardware]Not phone, ignore（按设备类型拒绝了）。".format(gate_count))
        say("")

    # ---- 结论 ----
    chosen = new_event or latest_existing
    say("==== 结论 ====")

    if chosen is None:
        say("[无法判断] 电脑端日志里没有找到这台平板的硬件上线记录。")
        if pad_has_camera_evidence(info):
            say("  但平板侧能看到 vtcamera 进程或 createLocalHardwareInfo(vtcamera) 日志，")
            say("  说明平板本地有摄像头协同的提供者。电脑端没收到，优先检查：")
            say("    1) 平板和电脑在同一 Wi-Fi、同一小米账号；")
            say("    2) 小米电脑管家已连接/配对平板（可先在电脑管家里做一次其他协同功能）；")
            say("    3) 电脑管家版本是否支持摄像头协同；")
            say("    4) 重新运行本工具，或手动重启一次平板和小米电脑管家后重测。")
        else:
            say("  平板侧也没看到 vtcamera 的运行/注册日志，这台平板可能不支持摄像头协同")
            say("  （也可能只是日志被清理了，建议重启平板后再测一次）。")
        rc = 2
    else:
        camera_capable = chosen["cameras"] > 0 or chosen["owner"] == "com.xiaomi.vtcamera"
        type_name = DEVICE_TYPE_NAMES.get(chosen["type"], str(chosen["type"]))
        say("  匹配设备: {} ({})".format(chosen["name"].strip(), chosen["id"]))
        say("  device_type: {} ({})".format(chosen["type"], type_name))
        say("  dh_owner: {}   dh_type: {}   摄像头: {} 个".format(
            chosen["owner"] or "?", chosen["dh_type"], chosen["cameras"]))
        say("")
        if camera_capable:
            if chosen["type"] == 1:
                say("[支持] 这台平板支持「摄像头协同」，电脑端当前也已接受（device_type=1 PHONE）。")
                say("  Windows 相机 / 腾讯会议 / 微信里应该能选到它（前置/后置）。")
            else:
                say("[支持] 这台平板支持「摄像头协同」，但电脑端按设备类型把它拦住了。")
                say("  电脑端只接受 PHONE=1；当前 device_type={} ({})," .format(chosen["type"], type_name))
                say("  日志里会出现 [Hardware]Not phone, ignore。")
                say("  装上 PadAsPhone-CamCoop 模块（把本机设备类型改成 PHONE）后就可能被接受。")
            rc = 0
        else:
            say("[不支持] 电脑端收到了这台平板的硬件通告，但里面没有摄像头硬件。")
            say("  dh_owner={}，dh_type={}，camera 数={}。".format(
                chosen["owner"] or "?", chosen["dh_type"], chosen["cameras"]))
            say("  PadAsPhone-CamCoop 只是把设备类型从 PAD 改成 PHONE，")
            say("  不能给一台没有摄像头协同能力的平板增加这个功能。")
            rc = 1

    say("")
    say("说明: 本检测只触发一次电脑<->平板的硬件发现；真正的摄像头使用还要在电脑端")
    say("      打开 Windows 相机/腾讯会议等选到该虚拟摄像头（需要模块已生效）。")

    if args.report:
        try:
            with open(args.report, "w", encoding="utf-8") as f:
                f.write("\n".join(report_lines) + "\n")
            say("报告已保存: " + os.path.abspath(args.report))
        except OSError as e:
            say("[警告] 写报告失败: " + str(e))

    return rc


if __name__ == "__main__":
    sys.exit(main())
