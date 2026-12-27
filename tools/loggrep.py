#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""受限输出的日志/字符串检索：每行截断、总数封顶、可去重。用于超大日志安全侦察。

用法:
  python loggrep.py <文件或目录> [<文件或目录> ...] --re "正则" [--max 80] [--len 160] [--uniq]
"""

import os
import re
import sys

try:
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass


def read_lines(path):
    for enc in ("utf-8", "gbk"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                return f.readlines()
        except (UnicodeDecodeError, LookupError):
            continue
        except Exception:
            return []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.readlines()
    except Exception:
        return []


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    paths, pat = [], None
    maxn, maxlen, uniq, strip = 80, 160, False, None
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--re" and i + 1 < len(argv):
            pat = argv[i + 1]; i += 2; continue
        if a == "--strip" and i + 1 < len(argv):
            strip = re.compile(argv[i + 1]); i += 2; continue
        if a == "--max" and i + 1 < len(argv):
            maxn = int(argv[i + 1]); i += 2; continue
        if a == "--len" and i + 1 < len(argv):
            maxlen = int(argv[i + 1]); i += 2; continue
        if a == "--uniq":
            uniq = True; i += 1; continue
        paths.append(a); i += 1

    if not pat:
        print("need --re"); return 2
    rx = re.compile(pat, re.IGNORECASE)

    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, _, fs in os.walk(p):
                for f in fs:
                    fp = os.path.join(root, f)
                    if os.path.isfile(fp):
                        files.append(fp)
        elif os.path.isfile(p):
            files.append(p)

    shown, seen = 0, set()
    for fp in files:
        for ln, line in enumerate(read_lines(fp), 1):
            if not rx.search(line):
                continue
            s = line.rstrip("\n")[:maxlen]
            if uniq:
                if s in seen:
                    continue
                seen.add(s)
            print(f"{os.path.basename(fp)}:{ln}: {s}")
            shown += 1
            if shown >= maxn:
                print(f"... 达到上限 {maxn} 条，停止")
                return 0
    print(f".. 共 {shown} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
