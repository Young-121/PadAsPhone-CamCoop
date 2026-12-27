#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
小米「摄像头协同」逆向侦察器 —— 纯标准库，不需要 JDK / jadx / apktool。

用途：从一个 APK / DEX / VDEX / ELF 二进制里，把所有跟「摄像头协同 + 机型白名单」
      有关的字符串、类名、方法名、日志 tag 捞出来，用来定位要 hook 的方法。

用法：
    python apk_scan.py <文件或目录> [选项]

选项：
    --kw  额外关键词（逗号分隔）
    --classes   只列出类名(形如 Lcom/x/...;)与方法签名候选
    --model     只列出疑似机型/产品名字符串
    --all       把所有字符串 dump 到 <文件>.strings.txt（供后续 grep）
    --max       控制台每类最多打印多少条（默认 40）

示例：
    python apk_scan.py MiConnectService.apk --all
    python apk_scan.py oat/arm64/MiConnectService.vdex
"""

import os
import re
import sys
import zipfile

try:  # GBK 控制台下不要因为个别字符炸掉
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except Exception:
    pass

DEFAULT_KW = [
    # 功能名 / 能力名
    "camera", "camcoop", "coop", "webcam", "uvc", "virtualcam",
    "capabilit", "capab", "feature", "func", "support", "whitelist", "allow",
    # 互联框架
    "connect", "milink", "milink", "interconnect", "cast", "mirror", "share",
    # 设备身份
    "model", "device_type", "deviceType", "product", "brand", "manufactur",
    # 中文
    "摄像头", "协同", "白名单", "机型", "不支持", "支持机型",
]

MODEL_RE = re.compile(
    r"(Xiaomi|Redmi|POCO|MI\s?[0-9]|Mi\s?[0-9]|Pad|Book|Note)"
    r"[\w\s\.\-+]{0,20}", re.IGNORECASE)
CLASS_RE = re.compile(r"^L[\w/$]+;")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


# ---------------------------------------------------------------- DEX 解析
def _uleb128(buf, pos):
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def dex_strings(buf):
    """返回 dex 里 string_ids 指向的全部字符串（类名/方法名/字段名/字面量都在这）。"""
    if buf[:4] != b"dex\n":
        return []
    if len(buf) < 0x70:
        return []
    size = int.from_bytes(buf[0x38:0x3C], "little")
    off = int.from_bytes(buf[0x3C:0x40], "little")
    if not (0 < size < 2_000_000) or off <= 0 or off + size * 4 > len(buf):
        return []
    out = []
    for i in range(size):
        p = int.from_bytes(buf[off + i * 4: off + i * 4 + 4], "little")
        if p <= 0 or p >= len(buf):
            continue
        try:
            _, q = _uleb128(buf, p)
        except Exception:
            continue
        end = q
        while end < len(buf) and buf[end] != 0:
            end += 1
        raw = buf[q:end]
        try:
            s = raw.decode("utf-8", "replace").replace("\x00", "")
        except Exception:
            continue
        if s:
            out.append(s)
    return out


def printable_runs(buf, minlen=6):
    """兜底：从任意二进制里抽出可打印串（含 UTF-8 中文）。"""
    runs = []
    cur = bytearray()
    for b in buf:
        if 0x20 <= b <= 0x7E or 0x80 <= b <= 0xFF:
            cur.append(b)
            if len(cur) > 8192:
                runs.append(bytes(cur)); cur = bytearray()
        else:
            if len(cur) >= minlen:
                runs.append(bytes(cur))
            cur = bytearray()
    if len(cur) >= minlen:
        runs.append(bytes(cur))
    out = []
    for r in runs:
        try:
            s = r.decode("utf-8", "replace")
        except Exception:
            continue
        # 全是乱码的丢掉
        ok = sum(1 for ch in s if ch.isprintable() or CJK_RE.match(ch))
        if ok >= max(4, len(s) // 2):
            out.append(s)
    return out


def collect(path):
    """返回 (字符串列表, 说明)。"""
    with open(path, "rb") as f:
        buf = f.read()
    head = buf[:8]

    if head[:4] == b"dex\n":
        return dex_strings(buf), "dex"

    if zipfile.is_zipfile(path):
        got, kinds = [], ["apk"]
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.endswith(".dex")]
            if not names:
                kinds.append("no-dex(代码可能已被 odex 抽走, 需要 vdex)")
            for n in names:
                got.extend(dex_strings(z.read(n)))
                kinds.append(n)
            # assets / 配置文件里的关键词也顺手看
            for n in z.namelist():
                if n.endswith((".json", ".xml", ".cfg", ".conf")) and z.getinfo(n).file_size < 2_000_000:
                    try:
                        txt = z.read(n).decode("utf-8", "ignore")
                    except Exception:
                        continue
                    got.extend(re.findall(r'"[\w\.\-]{2,64}"', txt)[:2000])
        return got, "+".join(kinds)

    if head[:4] == b"vdex":
        return printable_runs(buf), "vdex(raw)"

    return printable_runs(buf), "raw"


# ---------------------------------------------------------------- 输出
def is_hit(s, kws):
    low = s.lower()
    return any(k in low for k in kws)


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    targets = []
    opts = {"--classes": False, "--model": False, "--all": False, "--max": "40"}
    extra_kw, i = [], 1
    while i < len(argv):
        a = argv[i]
        if a.startswith("--"):
            if a == "--kw" and i + 1 < len(argv):
                extra_kw += [x.strip().lower() for x in argv[i + 1].split(",") if x.strip()]
                i += 2
                continue
            if a in opts:
                opts[a] = True if a != "--max" else (argv[i + 1] if i + 1 < len(argv) else "40")
                i += 2 if a == "--max" else 1
                continue
            print("unknown option", a)
            return 2
        targets.append(a)
        i += 1

    files = []
    for t in targets:
        if os.path.isdir(t):
            for root, _, fs in os.walk(t):
                for f in fs:
                    if f.lower().endswith((".apk", ".dex", ".vdex", ".oat", ".jar", ".bin", ".dll", ".exe")):
                        files.append(os.path.join(root, f))
        elif os.path.isfile(t):
            files.append(t)
        else:
            print("skip (not found):", t)

    kws = [k.lower() for k in DEFAULT_KW] + extra_kw
    maxn = int(opts["--max"])
    total_hits = 0

    for fp in files:
        print("=" * 70)
        print("FILE:", fp, f"({os.path.getsize(fp)/1024:.0f} KB)")
        try:
            ss, kind = collect(fp)
        except Exception as e:
            print("  !! 读取失败:", e)
            continue
        print(f"  kind={kind}  strings={len(ss)}")

        if opts["--all"]:
            dump = fp + ".strings.txt"
            with open(dump, "w", encoding="utf-8", errors="replace") as f:
                f.write("\n".join(ss))
            print("  all strings ->", dump)

        hits = sorted({s for s in ss if is_hit(s, kws)})
        classes = sorted({s for s in ss if CLASS_RE.match(s) and is_hit(s, kws + ["camera", "coop", "capab"])})
        models = sorted({s for s in ss if MODEL_RE.search(s) and 3 < len(s) < 64
                         and not s.startswith("L")})

        def show(tag, items):
            print(f"\n  [{tag}] {len(items)}")
            for s in items[:maxn]:
                print("   ", s[:160].replace("\ufffd", "?"))

        if opts["--classes"]:
            show("class/method candidates", classes)
        if opts["--model"]:
            show("model-like strings", models)
        if not opts["--classes"] and not opts["--model"]:
            show("keyword hits", hits)

        total_hits += len(hits)

    print("=" * 70)
    print("done. total keyword hits:", total_hits)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
