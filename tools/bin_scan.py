#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
二进制字符串扫描器（PC 端 DLL / .NET 程序集 / 安卓 vdex 通用）。

比 `strings` 强的地方：
  * 同时抽 UTF-8/ASCII 串 和 UTF-16LE 串（.NET 的 #US 字符串是 UTF-16，普通 strings 抓不到）
  * 支持按关键词做「双编码」字节直搜，并打印命中前后上下文
  * --count 模式只报每个文件命中几次，用于先定位"哪个文件里有这个机型名"

用法：
  python bin_scan.py <文件或目录> [--find "kw1,kw2"] [--count] [--all] [--max 30] [--ctx 120] [--min 5]
"""

import os
import sys

try:
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass


def utf8_runs(buf, minlen=5):
    out, cur = [], bytearray()
    for b in buf:
        if 0x20 <= b <= 0x7E or 0x80 <= b <= 0xFF:
            cur.append(b)
        else:
            if len(cur) >= minlen:
                out.append(cur.decode("utf-8", "replace"))
            cur = bytearray()
    if len(cur) >= minlen:
        out.append(cur.decode("utf-8", "replace"))
    return out


def utf16_runs(buf, minlen=4):
    """抽 UTF-16LE 串，两种对齐都试。"""
    out = []
    for parity in (0, 1):
        cur = []
        i = parity
        while i + 1 < len(buf):
            try:
                ch = buf[i:i + 2].decode("utf-16-le", "replace")
            except Exception:
                ch = "\ufffd"
            ok = (ch.isprintable() and ch != "\ufffd" and ord(ch) >= 0x20) or (
                0x4E00 <= ord(ch) <= 0x9FFF)
            if ok:
                cur.append(ch)
            else:
                if len(cur) >= minlen:
                    out.append("".join(cur))
                cur = []
            i += 2
        if len(cur) >= minlen:
            out.append("".join(cur))
    return out


def find_all(buf, kw):
    """返回 (编码, 偏移) 列表：UTF-8 与 UTF-16LE 两种编码都找。"""
    hits = []
    for enc in ("utf-8", "utf-16-le"):
        needle = kw.encode(enc, "ignore")
        start = 0
        while True:
            p = buf.find(needle, start)
            if p < 0:
                break
            hits.append((enc, p))
            start = p + 1
    return hits


def ctx(buf, off, span=120):
    lo = max(0, off - span)
    hi = min(len(buf), off + span)
    chunk = buf[lo:hi]
    a = "".join(ch if (0x20 <= ord(ch) < 0x7F) else "." for ch in
                chunk.decode("utf-8", "replace"))
    # UTF-16LE 视图
    try:
        u = chunk.decode("utf-16-le", "replace")
        u = "".join(ch if ch.isprintable() else "." for ch in u)
    except Exception:
        u = ""
    return a.strip(), u.strip()


def scan_file(fp, kws, minlen, maxn, ctxspan, dump_all):
    with open(fp, "rb") as f:
        buf = f.read()
    rs = utf8_runs(buf, minlen) + utf16_runs(buf, minlen)

    if dump_all:
        dump = fp + ".strings.txt"
        with open(dump, "w", encoding="utf-8", errors="replace") as f:
            f.write("\n".join(rs))
        print("   all strings ->", dump, f"({len(rs)})")

    results = []
    for kw in kws:
        raw_hits = find_all(buf, kw)
        str_hits = [s for s in rs if kw.lower() in s.lower()]
        results.append((kw, raw_hits, str_hits))
    return buf, rs, results


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    targets, kws = [], []
    minlen, maxn, ctxspan = 5, 30, 120
    count_mode = dump_all = False
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--find" and i + 1 < len(argv):
            kws += [x.strip() for x in argv[i + 1].split(",") if x.strip()]
            i += 2; continue
        if a == "--count":
            count_mode = True; i += 1; continue
        if a == "--all":
            dump_all = True; i += 1; continue
        if a == "--min" and i + 1 < len(argv):
            minlen = int(argv[i + 1]); i += 2; continue
        if a == "--max" and i + 1 < len(argv):
            maxn = int(argv[i + 1]); i += 2; continue
        if a == "--ctx" and i + 1 < len(argv):
            ctxspan = int(argv[i + 1]); i += 2; continue
        if a.startswith("--"):
            print("unknown option", a); return 2
        targets.append(a); i += 1

    files = []
    for t in targets:
        if os.path.isdir(t):
            for root, _, fs in os.walk(t):
                for f in fs:
                    if f.lower().endswith((".dll", ".exe", ".sys", ".json", ".xml", ".ini",
                                           ".cfg", ".db", ".apk", ".dex", ".vdex", ".so", ".dat",
                                           ".bin", ".txt", ".yml", ".yaml")):
                        files.append(os.path.join(root, f))
        elif os.path.isfile(t):
            files.append(t)

    if count_mode:
        rows = []
        for fp in files:
            try:
                with open(fp, "rb") as f:
                    buf = f.read()
            except Exception:
                continue
            n = sum(len(find_all(buf, kw)) for kw in kws)
            rows.append((n, fp))
        rows.sort(reverse=True)
        for n, fp in rows[:maxn]:
            if n:
                print(f"{n:6d}  {fp}")
        return 0

    for fp in files:
        print("=" * 78)
        print("FILE:", fp)
        try:
            buf, rs, results = scan_file(fp, kws, minlen, maxn, ctxspan, dump_all)
        except Exception as e:
            print("  !! ", e); continue
        for kw, raw_hits, str_hits in results:
            print(f"\n  [{kw}] raw={len(raw_hits)} strings={len(str_hits)}")
            for enc, off in raw_hits[:maxn]:
                a, u = ctx(buf, off, ctxspan)
                print(f"    <{enc}@{off}> {a[:220]}")
                if len(u) and u != a:
                    print(f"       u16: {u[:200]}")
            for s in str_hits[:maxn]:
                print("    str:", s[:220].replace("\ufffd", "?"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
