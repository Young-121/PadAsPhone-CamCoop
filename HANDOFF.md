# PadAsPhone-CamCoop — 技术交接（2026-12-26 更新）

> 状态：**已完成、实测可用**。平板前后摄作为虚拟摄像头出现在 Windows，腾讯会议 / Windows 相机 / 设置预览均可选用，实测几乎无感延迟。
>
> 产物：[`out/PadAsPhone-CamCoop.apk`](out/PadAsPhone-CamCoop.apk)（12,755 字节，当前构建 / debug 签名）
> SHA-256：`CF1F09DCC9A5E0972B3FFFE56BEFCC51B294B9BDC3991289468C392B2B2D83CB`
>
> 本文档是内部交接 / 深度排障用，发帖请用 [`酷安发帖文案.md`](酷安发帖文案.md)。文中的设备 ID、IP、账号已脱敏为 `<PAD_ID>` / `<LAN_IP>`。

---

## 1. 环境

| 项 | 值 |
|---|---|
| 平板 | Xiaomi Pad 6 Pro，`liuqin` / `23046RP50C`，HyperOS 3.0（Android 16，构建号 OS3.0.306.4.WMYCNXM） |
| Root | SukiSU + LSPosed 2.2.2 |
| 电脑 | Windows + 小米电脑管家 6.0.0.39（实测机器是华为笔记本，非小米本） |
| 模块 | `com.camcoop.padphone` / LSPosed 里显示 `Pad as Phone (CamCoop)`，作用域 `com.xiaomi.mi_connect_service`、`com.milink.service` |
| 电脑端关键模块 | `MiDistributedCamera.dll`、`MiDistributedCameraHelp.dll`、`MiSmartShareHost`（并发会话管理也在这个进程里） |
| 电脑端日志 | `C:\ProgramData\MI\AIoT\Log\MiDistCameraClient.log`、`concurrent_session.txt` |
| 平板端日志 | `com.milink.service/cache/debug_log/*`（vtcamera.log、com.milink.crossdeviceservice.log）、`/data/adb/lspd/log/modules_*.log` |

---

## 2. 根因

电脑端 `MiDistributedCamera.dll` 的分布式硬件监听：

```
[Hardware]OnHardwareOnline, device_id: <PAD_ID>, device_name: Xiaomi Pad 6 Pro ,
    device_type: 2, ...
[Hardware]Not phone, ignore
```

- 枚举：`PHONE=1, PAD=2, PC=4`（`com.xiaomi.continuity.netbus.DeviceTypeV2`）。
- `MiDistributedCamera.dll` 里就是一句 `Not phone, ignore` —— **只接受 PHONE**，平板直接丢弃，虚拟摄像头不会创建。
- 排除过机型白名单：整个安装目录搜不到 `liuqin` / `23046RP50C`。
- 核心改动就是让平板把本机设备类型报成 1。

### 真正生效的链路

1. 平板 `com.xiaomi.mi_connect_service` 里的 `com.xiaomi.continuity.identity.device.DeviceInfo` 静态缓存
   `sDeviceType` 被模块置为 `1`（只有这个包的主进程与 `:idm` 进程能成功定位该类；`com.milink.service` 侧类名被混淆，
   日志里是 `ClassNotFoundException` / `HOOK FAILED`，不影响结果）。
2. `com.milink.crossdeviceservice` 重建本机 DH 元数据时，`MetaDataStore/ResourceManager` 得到
   `DeviceInfo{deviceId='<PAD_ID>', deviceName='Xiaomi Pad 6 Pro', deviceType=1}`（日志可见 `addDeviceInfo ... deviceType=1`）。
3. 电脑端收到 `OnHardwareOnline ... device_type: 1`，创建两个虚拟摄像头（`Xiaomi Pad 6 Pro （前置）` / `（后置）`）。
4. Windows 设备管理器里是 `Virtual Camera`（`XIAOMI\VIRTUALCAMERA\...`）。

### 模块里其它钩子（兜底）

实测 `getDeviceType` 钩子只见过返回值 `1/4/8`，**从来没有返回过 2**，所以 `rewrite` 日志从未出现；
Builder 的 `SET` 日志也从未出现。它们是给不同版本/混淆变化留的保险，当前版本没起作用，但保留无害：

| 类 | 方法 |
|---|---|
| `com.xiaomi.continuity.identity.device.DeviceInfo` | `getDeviceType()`（+ 强制静态字段 `sDeviceType=1`）、`getDeviceName()` |
| `com.xiaomi.continuity.identity.DeviceInfoNative` | `getDeviceType()`、`getDeviceName()` |
| `com.xiaomi.continuity.proxy.DeviceTypeProvide` | `getDeviceType()` |
| `com.xiaomi.continuity.netbus.DeviceInfo` / `DeviceInfoV2` | `getDeviceType()` |
| `com.xiaomi.continuity.networking.TrustedDeviceInfo` | `getDeviceType()` |
| `com.xiaomi.continuity.channel.ChannelInfo` / `ChannelInfoV2` | `getDeviceType()` |
| `com.xiaomi.dist.hardware.data.HardwareInfo` / `DeviceInfo` / `HardwareInfoV2` / `DHDeviceInfo` | `getDeviceType()` |
| `com.xiaomi.dist.hardware.data.HardwareInfo$Builder` / `DeviceInfo$Builder` | `setDeviceType(int)` |
| `com.xiaomi.dist.hardware.proto.HardwareMetaData$HardwareInfo$Builder` | `setDeviceType(int)` |

> `HardwareMetaData$DeviceInfo$Builder` 不存在（日志里 `HOOK FAILED setter ...ClassNotFoundException`），可以忽略。

### 为什么还要“设备名加空格”

电脑端 `ResourceManager::OnDeviceInfoChanged` 的日志：

```
recv OnDeviceInfoChanged, deviceId = <PAD_ID>, deviceName = Xiaomi Pad 6 Pro, changetype = 0
Ignore device change, device[Xiaomi Pad 6 Pro] name is same.
```

**设备名没变就忽略设备信息变更**，导致新的 `device_type=1` 不生效（一直用缓存里的 2）。
模块在 `getDeviceName()` 返回值末尾加一个空格（`'Xiaomi Pad 6 Pro' -> 'Xiaomi Pad 6 Pro '`），
使电脑端处理一次变更。现在电脑端设备名就是带尾随空格的 `Xiaomi Pad 6 Pro `。

---

## 3. 让改动真正生效的三步（都是踩过的坑）

### 3.1 平板自身 DH 元数据缓存

`/data/data/com.milink.service/shared_prefs/distributed_hardware_setting.xml` 里的
`local_hardware_metadata_version` / `local_hardware_metadata_hash` 不变，DH 就认为元数据没变、不会重新上报。
解决：删掉这两个字段，再强停/重启互联服务，它会重建（实测版本号一度自动跳到 99）。
脚本：[`tools/force_metadata_refresh.sh`](tools/force_metadata_refresh.sh)。

### 3.2 电脑端忽略“名字没变”的变更

见上：模块给名字加空格；**必须重启平板/服务让名字带着空格重新上报**。

### 3.3 电脑端残留的并发会话（导致“灰屏”）

`concurrent_session.txt` 里曾有一个 12-22 建立的 `kMiDrop` 会话一直没有结束；12-23 每次打开相机：

```
RequestJoinSession ... type kCameraShare ... can_preempt_other 1
SessionRequestResult: code 2, session id 0, conflict type kMiDrop
[Preempt]Failed to preempt: <PAD_ID>
[Exception]Notify exception, id: 1
```

虚拟摄像头是灰的。**结束 `MiSmartShareHost` 进程**（它会自动拉起）清掉旧会话后：

```
[Preempt]Success to preempt: <PAD_ID>
On video online handle, device_id: <PAD_ID>
```

后续单次会话 `LeaveSession` 后 `current session list:` 清空，恢复正常。
所以排障里“灰屏 + `Failed to preempt` / `conflict type kMiDrop`” → 重启 `MiSmartShareHost`。

---

## 4. 验证 / 成功日志

### 电脑端（`MiDistCameraClient.log`）

```
OnHardwareOnline, device_name: Xiaomi Pad 6 Pro , device_type: 1, dh_owner: com.xiaomi.vtcamera, dh_type: 2
[Preempt]Success to preempt: <PAD_ID>
[lyra_rpc]====== rpc connect ok!
[lyra_rpc]======== querySupportedVersions ok.ret: code0, ret.message:OK, version1
[lyra_rpc]======== open ok. ...
[lyra_rpc]======== configure ok. ... ipAddr=<LAN_IP>, port=8236, videoFormat=-1509954992
[lyra_rpc]======== startPreview ok.
[MiPlayCast]onConnected
[MiPlayCast]onInit, ... width: 1920, height: 1080, fps: 30, format: video/avc
[MiPlayCast]onStart
[DistributedSingleCameraAdpter] receive first data ,data_size..., pts: ...
[DistributedSingleCameraAdpter] send to camera first data pts: -9223372036854775808
```

- `Not phone, ignore` 不再出现。
- 12-23 18:38:46 起，`OnHardwareOnline` 已是 `device_type: 1`、名字带空格。
- 12-26 18:37–18:43 用设置预览（`windows.immersivecontrolpanel`）与腾讯会议（`WeMeetApp.exe`）试过，有 `onReceiveData`、`receive first data`、`send to camera first data`。
- Windows 设备：`Get-PnpDevice -Class Camera` 里多出 `Virtual Camera`，`InstanceId` 以 `XIAOMI\VIRTUALCAMERA\` 开头，状态 OK。

### 平板端（vtcamera.log）

```
VCS_RpcCameraImpl: open from deviceId ... hardwareId=878eraCA00, cameraId=0/1
VCS_RpcCameraImpl: configure / startPreview
VCS_CastServer: onStarted: localPort = 8236
VCS_CastServer: onInfo(MatchVideoWidth:1920) ... (MatchVideoFps:30) ... (MatchBitrate:7000000)
VCS_CastServer: onInfo(AdptiveBitrate:8750000)
VCS_RpcCameraImpl: stopPreview / close
```

---

## 5. 已知“看着像错误、但不影响使用”的日志

- 每次 `startPreview ok` 后会有一条 `[Exception]Notify exception, id: 5`（含义没查清，实测不影响出图）。
- 平板端反复 `error while sending custom callback: jsonrpc error[-32601] : function not found: CameraCallback@...onCustomCallback`（PC 回给平板的 JSON-RPC 回调没有实现），不影响视频。
- 平板端本地小窗渲染最初会连续 `VCS_GLRenderEngine: Dropping frame, EGL context not configured!`，约 1–2 秒后 `onOutSurface` / `attempting to configure egl window surfaces` 后正常，不影响推给电脑的流。
- `com.milink.service` 各进程里大量 `HOOK FAILED` / `sDeviceType force failed`（类名混淆），实际靠 `mi_connect_service` 那边的身份生效。
- `MiPlayCast onReceiveData` 在日志里很稀疏（约几秒一条），但 `receive first data` / `send to camera first data` / 自适应码率（升到 ~8.75 Mbps）说明流是通的；用户端体验“几乎无延迟”。

---

## 6. 排障决策树

1. `MiDistCameraClient.log` 搜 `OnHardwareOnline`：
   - 出现 `device_type: 2` → 模块没生效或元数据没重报：查 logcat 是否有 `CamCoopPad: loaded in com.xiaomi.mi_connect_service`、`forced sDeviceType = 1`；然后清 DH 元数据 hash/version，强停/重启。
   - 出现 `device_type: 1` 但没摄像头 → 看 `concurrent_session` 是否 `Failed to preempt` → 杀 `MiSmartShareHost` 重试。
   - 根本没有 `OnHardwareOnline` → 平板/电脑不在同一 Wi-Fi、互联断开、或 DHCP/发现失败；重启两边的互联。
2. 有摄像头但灰/黑 → 先看 `Failed to preempt` / `conflict type kMiDrop`；再看平板是否亮屏解锁、相机是否被平板自带相机占用、等 2–3 秒。
3. 平板端模块是否被 LSPosed 加载：
   `adb logcat | grep CamCoopPad`、`/data/adb/lspd/log/modules_*.log`（最新文件）。

常用命令：

```bash
# 安装（仅 -r，不要卸载：卸载会清 LSPosed 作用域）
adb -s 85603108 install -r out/PadAsPhone-CamCoop.apk

# 强停（会自动拉起）
adb -s 85603108 shell "su -c 'am force-stop com.milink.service; am force-stop com.xiaomi.mi_connect_service'"

# 看模块日志
adb -s 85603108 shell "logcat -d | grep CamCoopPad | tail -20"

# 清掉 DH 元数据版本（会先备份到 /data/local/tmp）
adb push tools/force_metadata_refresh.sh /data/local/tmp/
adb -s 85603108 shell "su -c 'sh /data/local/tmp/force_metadata_refresh.sh'"
```

强制刷新脚本会先 `cp` 备份原文件，再删版本/hash 两行；然后重启平板或强停服务让它重报。

---

## 7. 风险 / 未决

- **设备名尾随空格**：模块加的，会一直在电脑端显示 `Xiaomi Pad 6 Pro `。禁用模块并重启后恢复原名（电脑端缓存的名字需要重新发现才刷新）。
- **电脑管家升级可能失效**：DLL 行为、类名、设备类型判断都可能变；需要重新抓日志适配。
- **只验证过 Pad 6 Pro / HyperOS 3.0 / 电脑管家 6.0.0.39**。
- **仍带调试日志**：当前 APK 每次调用 `getDeviceType` 都会 `CALL ...` 写 LSPosed 日志（用于定位）。不影响使用，只是日志多；要发布清爽版可以后续加开关/降日志后重新构建并实测。
- **`sDeviceType` 强制字段只在 mi_connect_service 主/idm 进程成功**，属于已知但不阻塞。
- `[Exception] id 5` 等未解释日志不阻塞。

---

## 8. 构建

```powershell
$env:JAVA_HOME="D:\camcoop-tc\jdk"; $env:PATH="D:\camcoop-tc\jdk\bin;$env:PATH"
python tools\build_module.py
# -> out\PadAsPhone-CamCoop.apk（apksigner verify --print-certs 由脚本自动执行）
```

工具链位置 `D:\camcoop-tc`：JDK 17、SDK platform-36、build-tools 36.0.0；调试 keystore `D:\camcoop-tc\debug.jks`（密码 `android`）。
脚本默认 `--tc D:\camcoop-tc`，换目录时改脚本顶部 `TC` 或传 `--tc`。

---

## 9. 文件

- `out/PadAsPhone-CamCoop.apk` —— 当前可用成品（12,755 B，SHA-256 见文首）
- `out/PadAsPhone-CamCoop-src.zip` —— 源码 + 文档打包（66 KB，上传/分享用）
- `module/src/com/camcoop/padphone/Entry.java` —— 模块全部逻辑（~255 行）
- `module/AndroidManifest.xml`、`module/assets/xposed_init`、`module/res/values/arrays.xml`、`module/libs/xposed-api-82.jar`
- `tools/build_module.py` —— 无 Gradle 构建
- `tools/force_metadata_refresh.sh` —— 强制重报 DH 元数据
- `tools/check_camcoop.py` —— 摄像头协同检测脚本（模拟电脑 ↔ 平板交互）
- `tools/*.py` —— 取证工具（`apk_scan.py`、`dex_dump.py`、`loggrep.py`、`bin_scan.py` 等）
- `inbox/` —— 电脑端 DLL 字符串、平板 APK、日志等取证材料
- `backup/r_meta_data.json.bak` —— 电脑端远机元数据缓存备份（12-16 操作前）
- `docs/archive/` —— 旧版 README/HANDOFF（取证阶段、v1.0 初版）

---

## 10. 检测工具（check_camcoop.py，2026-12-26 新增）

- 位置：`tools/check_camcoop.py`（纯标准库 Python 3，PC 侧通过 adb 读取平板信息）。
- 流程：读平板型号/系统/互联组件/`local_device_id` → 读 PC 的 `MiDistCameraClient.log` →
  **结束 `MiSmartShareHost`**（自动拉起，让电脑重新发现平板）→ 抓新的 `[Hardware]OnHardwareOnline` → 判定；
  若等不到，可选强停平板互联服务再重试。
- 判定：`dh_owner=com.xiaomi.vtcamera` 且 `dh_attr` 含 `cameraId` → 支持；
  `device_type=1` 电脑端已接受、`2` 被 `Not phone, ignore` 拦（需模块）；没有摄像头硬件 → 不支持。
- 选项：`--no-trigger`（只看历史）、`--no-pad-restart`、`--adb`、`--serial`、`--pc-log`、`--timeout`、`--report`。
- 检测本身不需要 root；默认触发会重启一次 `MiSmartShareHost`（仅为发现交互，不改配置）。
- 2026-12-26 本机实测（模块已装）：结束旧 PID 14208 → 自动起新 PID 38260 →
  19:04:20.508 收到新 `OnHardwareOnline`：`device_type=1`、`dh_owner=com.xiaomi.vtcamera`、2 个摄像头（back/front），退出码 0。
  假日志分支也验证：`device_type=2` + 摄像头 → “支持但被拦”；无摄像头 → “不支持”。
- 限制：靠电脑端日志里的摄像头硬件通告判断“能力”；完整可用性仍需模块生效并打开一次相机验证。
  目前只验证过 6.0.0.39 的日志字段格式；其它版本字段若不同需微调解析（脚本已兼容不打印 `dh_attr` 的情况）。
