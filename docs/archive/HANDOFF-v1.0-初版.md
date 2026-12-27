# PadAsPhone-CamCoop — 让小米平板 6 Pro 当小米笔记本外接摄像头

**产物**：[`out/PadAsPhone-CamCoop.apk`](../out/PadAsPhone-CamCoop.apk)（12,755 字节，v3 签名已校验通过，可直接安装）

---

## 1. 结论：障碍在哪（有实证）

拆了电脑端 `XiaomiPCManager 6.0.0.39` 和你的平板抓包后，结论很干脆：

**平板端一切正常。平板已经正确地把前后两颗摄像头（含 1080p/30fps、拍照/录像能力集）作为「分布式硬件」上报给电脑了，电脑也收到了、解析了，然后按设备类型把它扔了。**

证据（`C:\ProgramData\MI\AIoT\Log\MiDistCameraClient.log`）：

```
[Hardware]OnHardwareOnline, device_id: D5638878, device_name: Xiaomi Pad 6 Pro,
    device_type: 2, dh_owner: com.xiaomi.vtcamera, dh_type: 2
    dh_attr: {"attr":[{"cameraId":0,"facing":"back",...},{"cameraId":1,"facing":"front",...}]}
[Hardware]Not phone, ignore
```

- `device_type: 2` = **PAD**（枚举：`NONE=0, PHONE=1, PAD=2, PC=4`，来自 `com.xiaomi.continuity.netbus.DeviceTypeV2`）
- 电脑端 `MiDistributedCamera.dll` 里就一句 `Not phone, ignore` —— **只接受手机，平板一律丢弃**，所以虚拟摄像头永远不会创建。
- 顺带排除了另外两种可能：
  - 电脑端**没有**机型白名单（整个安装目录里搜不到 `liuqin` / `23046RP50C`）。
  - 平板端 `rpcCamera.*` 这套被调用的 RPC（`open/configure/startPreview/...`）不在 `mi_connect_service` 里，而在 `com.milink.service`；但那条路根本还没走到 —— 硬件通告阶段就被否了。

**所以：把平板在本机身份上从 PAD 改成 PHONE，就够了。** 一行 hook 的事。

---

## 2. 模块做了什么

hook 目标（平板端，进程作用域内）：

| 类 | 方法 | 说明 |
|---|---|---|
| `com.xiaomi.continuity.identity.device.DeviceInfo` | `getDeviceType()` / `getDeviceType(Context)` | **主目标**：本机设备类型的 Java 缓存入口（静态字段 `sDeviceType`） |
| `com.xiaomi.continuity.identity.DeviceInfoNative` | `getDeviceType()` | native 网关 `jmi_get_device_type_` |
| `com.xiaomi.continuity.proxy.DeviceTypeProvide` | `getDeviceType()` | 老版本路径兜底 |

行为：**仅当返回值等于 2 (PAD) 时改为 1 (PHONE)**；其它值原样放过，不改任何对端设备的 `getDeviceType()`（那是 `netbus.DeviceInfo` 里的，动了会把"别人"也改了）。

启动时还会强制把静态缓存 `sDeviceType = 1`，并把每次改写连同调用栈写进日志，方便定位。

---

## 3. 安装步骤

1. 把 `PadAsPhone-CamCoop.apk` 传到平板安装（root 机，允许"未知来源"）。
2. 打开 **LSPosed 管理器 → 模块 → PadAsPhone-CamCoop**，**启用**。
3. 点开作用域，**勾选**：
   - ✅ `com.xiaomi.mi_connect_service`（小米互联通信服务）
   - ✅ `com.milink.service`（如列表里有）
4. 重启平板（或至少强停这两个包：`am force-stop com.xiaomi.mi_connect_service`）。
5. 让平板和电脑连上同一 Wi-Fi、用小米互联配对，然后**打开电脑相机 App**（微信/腾讯会议/Windows 相机都可以）。

> 说明：这是 debug 签名，LSPosed 只认模块本身，不校验签名；后续如需换签名重装，先卸载旧版。

## 4. 怎么算成功（验收标准）

**平板侧**，`adb logcat -s CamCoopPad:I XposedBridge:*` 里应看到：

```
CamCoopPad: loaded in com.xiaomi.mi_connect_service ...
CamCoopPad: hooked com.xiaomi.continuity.identity.device.DeviceInfo.getDeviceType x2
CamCoopPad: rewrite ...DeviceInfo.getDeviceType() 2 -> 1
CamCoopPad: caller stack: ...
```

**电脑侧**，`C:\ProgramData\MI\AIoT\Log\MiDistCameraClient.log` 里应**不再出现** `[Hardware]Not phone, ignore`，而出现类似：

```
[Hardware]OnHardwareOnline, device_name: Xiaomi Pad 6 Pro, device_type: 1, ...
```
并且 Windows 相机列表里**多出两个摄像头**（平板前摄 + 后摄）。

## 5. 如果不生效（按顺序排查）

| 现象 | 原因 / 下一步 |
|---|---|
| logcat 没有 `CamCoopPad:` 任何输出 | 模块没被 LSPosed 加载 —— 检查模块启用 + 作用域勾选 + 是否重启 |
| 有 `hooked` 但没有 `rewrite` | hook 生效但没被调用：说明电脑端那段 `device_type` 不走这些 Java 方法（可能来自另一条 native 路径）。此时把 logcat 给我，我按调用栈换目标 |
| 有 `rewrite 2 -> 1` 但电脑端仍 `Not phone` | 该值在另一处被重新覆盖；同样给我日志，我加到 `netbus.DeviceInfo.getDeviceType` 或 DH 通告构造处 |
| 电脑端变成 `device_type: 1` 但没出现摄像头 | 门开了一半，后面还有一层（很可能是 `rpcCamera` 那套 JSON-RPC 没起来）—— 需要平板端 `com.milink.service` 的日志，我继续 |

**回滚**：LSPosed 里禁用模块 → 重启即可。模块不改任何系统文件，没有副作用残留。

## 6. 副作用与风险（诚实说）

- 平板在互联体系里会被当成"手机"。可能影响：互联界面里的设备图标/叫法、部分按设备类型过滤的服务（例如只有手机能投屏的某些能力）。功能基本是加法，不是减法，但不保证零影响。
- 只对本机身份生效，不改 `ro.product.*` 等系统属性，所以**不影响**相机算法、云服务、保修判定。
- 本模块没碰电脑端任何文件（那需要改 `MiDistributedCamera.dll` 并过签名，风险大得多）。如果最后发现电脑端还有一层硬校验，我会明确告知，届时再讨论是否动电脑端。

## 7. 复现构建

```powershell
# 工具链（已装好在 D:\camcoop-tc）：JDK 17 + Android SDK platform-36 + build-tools 36.0.0
$env:JAVA_HOME="D:\camcoop-tc\jdk"; $env:PATH="D:\camcoop-tc\jdk\bin;$env:PATH"
C:\Users\华为电脑\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe tools\build_module.py
# -> out\PadAsPhone-CamCoop.apk
```

- 源码：[`module/src/com/camcoop/padphone/Entry.java`](module/src/com/camcoop/padphone/Entry.java)
- 清单：[`module/AndroidManifest.xml`](module/AndroidManifest.xml)
- 构建脚本：[`tools/build_module.py`](tools/build_module.py)（纯 javac+d8+aapt2+apksigner，不依赖 Gradle）
- 依赖：`module/libs/xposed-api-82.jar`
