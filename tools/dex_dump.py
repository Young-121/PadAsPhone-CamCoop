#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DEX 结构解析：列出指定类的字段/方法签名（用于挑 hook 点）。纯标准库。

用法:
  python dex_dump.py <apk|dex> --re "类名正则" [--max 40] [--members]
"""

import re
import struct
import sys
import zipfile

try:
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass


class Dex:
    def __init__(self, buf):
        self.b = buf
        self.strings = self._strings()
        self.types = self._table(0x40, 4, lambda o: self._u32(o))
        self.protos = self._protos()
        self.methods = self._methods()
        self.fields = self._fields()
        self.class_defs = self._class_defs()

    # --- primitives
    def _u32(self, o):
        return struct.unpack_from("<I", self.b, o)[0]

    def _u16(self, o):
        return struct.unpack_from("<H", self.b, o)[0]

    def _uleb(self, o):
        val, shift = 0, 0
        while True:
            c = self.b[o]
            o += 1
            val |= (c & 0x7F) << shift
            if not (c & 0x80):
                return val, o
            shift += 7

    def _table(self, off_field, width, fn):
        size = self._u32(off_field)
        off = self._u32(off_field + 4)
        # 防止畸形 dex 导致越界
        if size > 3_000_000 or off + size * width > len(self.b):
            return []
        return [fn(off + i * width) for i in range(size)]

    def _strings(self):
        size = self._u32(0x38)
        off = self._u32(0x3C)
        if size > 3_000_000 or off + size * 4 > len(self.b):
            return []
        out = []
        for i in range(size):
            p = self._u32(off + i * 4)
            try:
                _, q = self._uleb(p)
            except Exception:
                out.append("")
                continue
            e = q
            while e < len(self.b) and self.b[e] != 0:
                e += 1
            out.append(self.b[q:e].decode("utf-8", "replace"))
        return out

    def _protos(self):
        size = self._u32(0x48)
        off = self._u32(0x4C)
        if size > 3_000_000 or off + size * 12 > len(self.b):
            return []
        return [(self._u32(off + i * 12), self._u32(off + i * 12 + 4),
                 self._u32(off + i * 12 + 8)) for i in range(size)]

    def _methods(self):
        size = self._u32(0x58)
        off = self._u32(0x5C)
        if size > 3_000_000 or off + size * 8 > len(self.b):
            return []
        return [(self._u16(off + i * 8), self._u16(off + i * 8 + 2),
                 self._u32(off + i * 8 + 4)) for i in range(size)]

    def _fields(self):
        size = self._u32(0x50)
        off = self._u32(0x54)
        if size > 3_000_000 or off + size * 8 > len(self.b):
            return []
        return [(self._u16(off + i * 8), self._u16(off + i * 8 + 2),
                 self._u32(off + i * 8 + 4)) for i in range(size)]

    def _class_defs(self):
        size = self._u32(0x60)
        off = self._u32(0x64)
        if size > 1_000_000 or off + size * 32 > len(self.b):
            return []
        def rd(o):
            return {"class_idx": self._u32(o), "access": self._u32(o + 4),
                    "super_idx": self._u32(o + 8), "ifaces_off": self._u32(o + 12),
                    "source_idx": self._u32(o + 16), "ann_off": self._u32(o + 20),
                    "class_data_off": self._u32(o + 24), "static_values_off": self._u32(o + 28)}
        return [rd(off + i * 32) for i in range(size)]

    # --- helpers
    def tname(self, idx):
        if idx < 0 or idx >= len(self.types):
            return "?"
        si = self.types[idx]
        return self.strings[si] if 0 <= si < len(self.strings) else "?"

    def desc(self, d):
        """把 Lfoo/Bar; 变成 foo.Bar"""
        if d.startswith("L") and d.endswith(";"):
            return d[1:-1].replace("/", ".")
        return d

    def proto_sig(self, pi):
        if pi >= len(self.protos):
            return "()?"
        shorty_i, ret_i, params_off = self.protos[pi]
        ret = self.tname(ret_i)
        params = []
        if params_off:
            n = self._u32(params_off)
            if n < 64 and params_off + 4 + n * 2 <= len(self.b):
                for k in range(n):
                    params.append(self.tname(self._u16(params_off + 4 + k * 2)))
        return "(" + ",".join(self.desc(p) for p in params) + ")" + self.desc(ret)

    def class_methods(self, cd):
        """返回 [(name, sig, flags, code_off, is_direct)]"""
        off = cd["class_data_off"]
        if not off:
            return []
        out = []
        sf, off = self._uleb(off)
        if_sz, off = self._uleb(off)
        dm, off = self._uleb(off)
        vm, off = self._uleb(off)
        # 跳过字段
        for _ in range(sf + if_sz):
            _, off = self._uleb(off)
            _, off = self._uleb(off)
        for count, is_direct in ((dm, True), (vm, False)):
            idx = 0
            for _ in range(count):
                diff, off = self._uleb(off)
                idx += diff
                flags, off = self._uleb(off)
                code_off, off = self._uleb(off)
                if idx >= len(self.methods):
                    continue
                cls_i, proto_i, name_i = self.methods[idx]
                name = self.strings[name_i] if name_i < len(self.strings) else "?"
                out.append((name, self.proto_sig(proto_i), flags, code_off, is_direct))
        return out

    def methods_ref_string(self, target_idx):
        """返回 [(类名, 方法名, 签名)] —— 代码里引用了指定字符串常量的方法。"""
        out = []
        for cd in self.class_defs:
            ci = cd["class_idx"]
            if ci >= len(self.types):
                continue
            cname = self.desc(self.tname(ci))
            for nm, sig, fl, co, direct in self.class_methods(cd):
                if not co:
                    continue
                if self._code_refs_string(co, target_idx):
                    out.append((cname, nm, sig))
        return out

    def _code_refs_string(self, code_off, target_idx):
        try:
            insns_size = self._u32(code_off + 12)
            base = code_off + 16
            if insns_size <= 0 or insns_size > 400000:
                return False
            k = 0
            while k < insns_size - 1:
                u0 = self._u16(base + k * 2)
                op = u0 & 0xFF
                if op == 0x1A:  # const-string vAA, string@BBBB
                    if self._u16(base + (k + 1) * 2) == target_idx:
                        return True
                    k += 2
                    continue
                if op == 0x1B and k < insns_size - 2:  # const-string/jumbo
                    if self._u32(base + (k + 1) * 2) == target_idx:
                        return True
                    k += 3
                    continue
                k += 1
        except Exception:
            return False
        return False

    def find_string_idx(self, lit):
        return [i for i, s in enumerate(self.strings) if s == lit]

    def class_fields(self, cd):
        off = cd["class_data_off"]
        if not off:
            return []
        out = []
        sf, off = self._uleb(off)
        if_sz, off = self._uleb(off)
        dm, off = self._uleb(off)
        vm, off = self._uleb(off)
        for count, is_static in ((sf, True), (if_sz, False)):
            idx = 0
            for _ in range(count):
                diff, off = self._uleb(off)
                idx += diff
                flags, off = self._uleb(off)
                if idx < len(self.fields):
                    _, type_i, name_i = self.fields[idx]
                    nm = self.strings[name_i] if name_i < len(self.strings) else "?"
                    out.append((nm, self.desc(self.tname(type_i)), flags, is_static))
        return out

    def static_values(self, cd):
        """解码 static_values（静态字段的 ConstantValue），返回 {字段名: 值}。"""
        off = cd["static_values_off"]
        if not off:
            return {}
        try:
            n, off = self._uleb(off)
        except Exception:
            return {}
        vals = []
        for _ in range(min(n, 64)):
            v, off = self._encoded_value(off)
            if off < 0:
                break
            vals.append(v)
        # 静态字段按 class_data 中 sf 的顺序与值一一对应
        statics = [f for f in self.class_fields(cd) if f[3]]
        return {f[0]: vals[i] for i, f in enumerate(statics) if i < len(vals)}

    def _encoded_value(self, o):
        try:
            b = self.b[o]; o += 1
        except Exception:
            return None, -1
        t = b & 0x1F
        arg = b >> 5
        if t == 0x00:  # byte
            v = int.from_bytes(self.b[o:o + 1], "little", signed=True) if arg == 0 else 0
            return v, o + 1
        if t in (0x02, 0x03, 0x06):  # short/char/int
            n = arg + 1
            return int.from_bytes(self.b[o:o + n], "little", signed=(t != 0x03)), o + n
        if t == 0x04:  # long
            n = arg + 1
            return int.from_bytes(self.b[o:o + n], "little", signed=True), o + n
        if t in (0x10, 0x11):  # float/double
            n = arg + 1
            return self.b[o:o + n].hex(), o + n
        if t == 0x17:  # string
            n = arg + 1
            si = int.from_bytes(self.b[o:o + n], "little")
            return self.strings[si] if si < len(self.strings) else si, o + n
        if t == 0x1A:  # enum
            n = arg + 1
            fi = int.from_bytes(self.b[o:o + n], "little")
            return f"enum_field#{fi}", o + n
        if t == 0x1B:  # field
            n = arg + 1
            return f"field#{int.from_bytes(self.b[o:o + n], 'little')}", o + n
        if t == 0x1C:  # array
            n, o = self._uleb(o)
            for _ in range(min(n, 256)):
                _, o = self._encoded_value(o)
            return "array", o
        if t == 0x1D:  # annotation
            return "annotation", o
        if t == 0x1E:  # null
            return None, o
        if t == 0x1F:  # boolean
            return bool(arg), o
        return None, o


def flags_str(f):
    parts = []
    mapping = [(0x1, "public"), (0x2, "private"), (0x4, "protected"), (0x8, "static"),
               (0x10, "final"), (0x20, "sync"), (0x100, "native"), (0x400, "abstract"),
               (0x1000, "synthetic"), (0x4000, "bridge"), (0x8000, "varargs"),
               (0x20000, "declsync")]
    for bit, name in mapping:
        if f & bit:
            parts.append(name)
    return " ".join(parts)


def loads(path):
    with open(path, "rb") as f:
        head = f.read(4)
    if head == b"dex\n":
        with open(path, "rb") as f:
            return [f.read()]
    if zipfile.is_zipfile(path):
        out = []
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith(".dex"):
                    out.append(z.read(n))
        return out
    return []


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    targets, pat, maxn, members, member_pat, ref_str = [], None, 40, True, None, None
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--re" and i + 1 < len(argv):
            pat = argv[i + 1]; i += 2; continue
        if a == "--member-re" and i + 1 < len(argv):
            member_pat = re.compile(argv[i + 1]); i += 2; continue
        if a == "--ref-str" and i + 1 < len(argv):
            ref_str = argv[i + 1]; i += 2; continue
        if a == "--max" and i + 1 < len(argv):
            maxn = int(argv[i + 1]); i += 2; continue
        if a == "--no-members":
            members = False; i += 1; continue
        targets.append(a); i += 1
    if not pat and not ref_str:
        print("need --re or --ref-str"); return 2
    rx = re.compile(pat) if pat else None

    if ref_str:
        shown = 0
        for t in targets:
            for di, buf in enumerate(loads(t)):
                try:
                    dex = Dex(buf)
                except Exception as e:
                    print("skip dex", di, e); continue
                idxs = dex.find_string_idx(ref_str)
                print(f"# 字符串 {ref_str!r} 在 dex#{di} 中的 string_idx: {idxs[:5]}")
                for ti in idxs[:2]:
                    for cname, nm, sig in dex.methods_ref_string(ti):
                        print(f"  {cname}.{nm}{sig}")
                        shown += 1
                        if shown >= maxn:
                            print(f"... 达到上限 {maxn}")
                            return 0
        print(f".. 共 {shown} 处")
        return 0

    shown = 0
    for t in targets:
        for di, buf in enumerate(loads(t)):
            try:
                dex = Dex(buf)
            except Exception as e:
                print("skip dex", di, e); continue
            for cd in dex.class_defs:
                ci = cd["class_idx"]
                if ci >= len(dex.types):
                    continue
                cname = dex.desc(dex.tname(ci))
                if not rx.search(cname):
                    continue
                fields = dex.class_fields(cd)
                methods = dex.class_methods(cd) if members else []
                if member_pat is not None:
                    hit = any(member_pat.search(m[0]) for m in methods) or \
                          any(member_pat.search(f[0]) for f in fields)
                    if not hit:
                        continue
                print("-" * 70)
                print(f"{cname}   (dex#{di})")
                sup = dex.tname(cd["super_idx"]) if cd["super_idx"] != 0xFFFFFFFF else ""
                print(f"  extends {dex.desc(sup) if sup else '-'}   flags={flags_str(cd['access'])}")
                if cd["ifaces_off"]:
                    try:
                        n = dex._u32(cd["ifaces_off"])
                        ifs = [dex.desc(dex.tname(dex._u16(cd["ifaces_off"] + 4 + k * 2)))
                               for k in range(min(n, 32))]
                        print("  implements " + ", ".join(ifs))
                    except Exception:
                        pass
                if members:
                    sv = dex.static_values(cd)
                    for nm, ty, fl, _st in fields:
                        extra = f" = {sv.get(nm)!r}" if nm in sv else ""
                        print(f"    field  {flags_str(fl):24} {ty} {nm}{extra}")
                    for nm, sig, fl, co, direct in methods:
                        tag = "D" if direct else "V"
                        print(f"    method[{tag}] {flags_str(fl):30} {sig} {nm}"
                              + ("" if co else "   <no-code>"))
                shown += 1
                if shown >= maxn:
                    print(f"... 达到上限 {maxn}")
                    return 0
    print(f".. 共 {shown} 个类")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
