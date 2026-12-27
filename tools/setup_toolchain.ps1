# 本机构建 LSPosed 模块所需的最小工具链（JDK + Android SDK 的 platform/build-tools）
# 幂等：已装则跳过。全程无交互。
$ErrorActionPreference = "Stop"
$root = "D:\HuaweiMoveData\Users\华为电脑\Documents\deepseek-harness\default-workspace\xiaomi-camcoop\.toolchain"
New-Item -ItemType Directory -Force -Path $root | Out-Null

function Log($m) { Write-Output ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $m) }

# ---------- 1. JDK 17 ----------
$jdk = "$root\jdk"
if (-not (Test-Path "$jdk\bin\javac.exe")) {
    Log "下载 JDK 17 (Temurin)"
    $zip = "$root\jdk.zip"
    Invoke-WebRequest -Uri "https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse" -OutFile $zip -UseBasicParsing
    Log "解压 JDK"
    $tmp = "$root\jdk_tmp"
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
    if (Test-Path $jdk) { Remove-Item $jdk -Recurse -Force }
    Move-Item $inner.FullName $jdk
    Remove-Item $zip -Force
    Log "JDK ok"
} else { Log "JDK 已存在，跳过" }

$env:JAVA_HOME = $jdk
$env:PATH = "$jdk\bin;$env:PATH"
& "$jdk\bin\java.exe" -version 2>&1 | ForEach-Object { Log $_ }

# ---------- 2. Android cmdline-tools ----------
$sdk = "$root\sdk"
$sdkmgr = "$sdk\cmdline-tools\latest\bin\sdkmanager.bat"
if (-not (Test-Path $sdkmgr)) {
    Log "下载 Android cmdline-tools"
    $zip = "$root\cmdtools.zip"
    Invoke-WebRequest -Uri "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip" -OutFile $zip -UseBasicParsing
    Log "解压 cmdline-tools"
    $tmp = "$root\cmdtools_tmp"
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    New-Item -ItemType Directory -Force -Path "$sdk\cmdline-tools" | Out-Null
    $inner = Join-Path $tmp "cmdline-tools"
    if (Test-Path "$sdk\cmdline-tools\latest") { Remove-Item "$sdk\cmdline-tools\latest" -Recurse -Force }
    Move-Item $inner "$sdk\cmdline-tools\latest"
    Remove-Item $zip -Force
    Remove-Item $tmp -Recurse -Force
    Log "cmdline-tools ok"
} else { Log "cmdline-tools 已存在，跳过" }

# ---------- 3. 平台与构建工具 ----------
Log "接受许可并安装 platforms;android-36 / build-tools;36.0.0 / platform-tools"
$env:ANDROID_HOME = $sdk
cmd /c "echo y| `"$sdkmgr`" --sdk_root=`"$sdk`" --licenses" 2>&1 | ForEach-Object { Log $_ }
& $sdkmgr --sdk_root="$sdk" "platforms;android-36" "build-tools;36.0.0" "platform-tools" 2>&1 | ForEach-Object { Log $_ }

Log "=== 校验 ==="
foreach ($p in @("$sdk\platforms\android-36\android.jar", "$sdk\build-tools\36.0.0\aapt2.exe",
                 "$sdk\build-tools\36.0.0\d8.bat", "$sdk\build-tools\36.0.0\apksigner.bat",
                 "$sdk\build-tools\36.0.0\zipalign.exe")) {
    Log ("{0}  {1}" -f (Test-Path $p), $p)
}
Log "TOOLCHAIN_DONE"
