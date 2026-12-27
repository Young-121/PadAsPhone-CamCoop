#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
无 Gradle 的 LSPosed 模块构建脚本（仅需 JDK + Android build-tools）。

所有编译动作都在纯 ASCII 的暂存目录里进行（aapt2/d8 对中文路径支持很差），
产物再拷回工作区 <root>/out/。

用法: python build_module.py [--tc D:\\camcoop-tc]
"""

import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
MOD = os.path.join(ROOT, "module")
OUT = os.path.join(ROOT, "out")
TC = r"D:\camcoop-tc"


def run(cmd, **kw):
    print("$", " ".join(str(c) for c in cmd))
    p = subprocess.run(cmd, **kw)
    if p.returncode != 0:
        raise SystemExit(f"failed ({p.returncode}): {' '.join(str(c) for c in cmd)}")
    return p


def main(argv):
    tc = TC
    if "--tc" in argv:
        tc = argv[argv.index("--tc") + 1]
    jdk = os.path.join(tc, "jdk")
    sdk = os.path.join(tc, "sdk")
    bt = os.path.join(sdk, "build-tools", "36.0.0")
    android_jar = os.path.join(sdk, "platforms", "android-36", "android.jar")

    for p in (os.path.join(jdk, "bin", "javac.exe"), os.path.join(bt, "d8.bat"),
              os.path.join(bt, "aapt2.exe"), os.path.join(bt, "apksigner.bat"), android_jar):
        if not os.path.exists(p):
            raise SystemExit("missing toolchain file: " + p)

    # ---------- 0. 复制到 ASCII 暂存目录 ----------
    stage = os.path.join(tc, "build")
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    stage_mod = os.path.join(stage, "module")
    shutil.copytree(MOD, stage_mod)
    mod = stage_mod

    classes = os.path.join(stage, "classes")
    gen = os.path.join(stage, "gen")
    dex_out = os.path.join(stage, "dex")
    for d in (classes, gen, dex_out):
        os.makedirs(d)

    xposed_api = os.path.join(mod, "libs", "xposed-api-82.jar")

    # ---------- 1. 编译 Java ----------
    srcs = []
    for root, _, files in os.walk(os.path.join(mod, "src")):
        for f in files:
            if f.endswith(".java"):
                srcs.append(os.path.join(root, f))
    run([os.path.join(jdk, "bin", "javac.exe"), "-source", "8", "-target", "8",
         "-encoding", "UTF-8", "-Xlint:none",
         "-cp", android_jar + os.pathsep + xposed_api,
         "-d", classes] + srcs)

    # ---------- 2. 资源 + 清单 ----------
    run([os.path.join(bt, "aapt2.exe"), "compile", "--dir",
         os.path.join(mod, "res"), "-o", os.path.join(stage, "res.zip")])

    base_apk = os.path.join(stage, "base.apk")
    run([os.path.join(bt, "aapt2.exe"), "link",
         "-o", base_apk,
         "-I", android_jar,
         "--manifest", os.path.join(mod, "AndroidManifest.xml"),
         "-A", os.path.join(mod, "assets"),
         os.path.join(stage, "res.zip"),
         "--java", gen,
         "--min-sdk-version", "29",
         "--target-sdk-version", "36"])

    # ---------- 3. dex ----------
    cls_jar = os.path.join(stage, "classes.jar")
    with zipfile.ZipFile(cls_jar, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(classes):
            for f in files:
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, classes).replace(os.sep, "/"))

    run([os.path.join(bt, "d8.bat"), "--release", "--min-api", "29",
         "--lib", android_jar, "--output", dex_out, cls_jar], shell=True)

    # ---------- 4. 合成 APK ----------
    unsig = os.path.join(stage, "unsigned.apk")
    shutil.copyfile(base_apk, unsig)
    with zipfile.ZipFile(unsig, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(dex_out, "classes.dex"), "classes.dex")

    with zipfile.ZipFile(unsig) as z:
        names = z.namelist()
        print("entries:", [n for n in names if n.endswith(".dex") or n.startswith("assets/")])

    # ---------- 5. zipalign + 签名 ----------
    aligned = os.path.join(stage, "aligned.apk")
    run([os.path.join(bt, "zipalign.exe"), "-f", "4", unsig, aligned])

    # 持久 keystore：保证多次构建签名一致，可以直接 adb install -r 覆盖安装
    ks = os.path.join(tc, "debug.jks")
    if not os.path.exists(ks):
        run([os.path.join(jdk, "bin", "keytool.exe"), "-genkeypair", "-v",
             "-keystore", ks, "-storepass", "android", "-keypass", "android",
             "-alias", "androiddebugkey", "-keyalg", "RSA", "-keysize", "2048",
             "-validity", "10000", "-dname", "CN=Android Debug,O=Android,C=US"])

    final_stage = os.path.join(stage, "PadAsPhone-CamCoop.apk")
    run([os.path.join(bt, "apksigner.bat"), "sign",
         "--ks", ks, "--ks-pass", "pass:android", "--key-pass", "pass:android",
         "--ks-key-alias", "androiddebugkey", "--out", final_stage, aligned], shell=True)

    run([os.path.join(bt, "apksigner.bat"), "verify", "--print-certs", final_stage], shell=True)

    os.makedirs(OUT, exist_ok=True)
    final = os.path.join(OUT, "PadAsPhone-CamCoop.apk")
    shutil.copyfile(final_stage, final)
    print("\nBUILD OK ->", final, f"({os.path.getsize(final)/1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
