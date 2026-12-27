# PadAsPhone-CamCoop

把小米平板变成 Windows 电脑的**外接摄像头**（小米电脑管家「摄像头协同」）。

一个 LSPosed 模块：让平板在小米互联里把「本机设备类型」从 **PAD(2)** 上报成 **PHONE(1)**，  
电脑端的小米电脑管家就会接受平板的前后摄像头，为它创建两个虚拟摄像头。

- **APK**：[`PadAsPhone-CamCoop.apk`](out/PadAsPhone-CamCoop.apk)（12,755 字节，debug 签名）
- **SHA-256**：`CF1F09DCC9A5E0972B3FFFE56BEFCC51B294B9BDC3991289468C392B2B2D83CB`
- **模块信息**：包名 `com.camcoop.padphone`，LSPosed 里显示为 `Pad as Phone (CamCoop)`，无桌面图标
- **作用域**：`com.xiaomi.mi_connect_service`、`com.milink.service`
- **已验证可用的环境**：
  - 平板：Xiaomi Pad 6 Pro（liuqin / 23046RP50C），HyperOS 3.0（Android 16）
  - Root：SukiSU + LSPosed 2.2.2
  - 电脑：Windows + 小米电脑管家 **6.0.0.39**
  - 平板与电脑在同一 Wi-Fi、已登录同一小米账号并完成互联配对

> 只在上面这套组合上实测过。其它机型 / HyperOS 版本 / 电脑管家版本可能类名不同或行为有变化，自测为准（理论上只要平板本身支持摄像头协同就能用，可用第 5 节的检测脚本确认）；电脑管家升级后失效也很正常。
>
> 当前 APK 是带调试日志的构建：logcat / LSPosed 日志里能看到 `CamCoopPad: CALL ...` 之类的输出，属正常，不影响使用。

---

## 1. 效果

- Windows 相机列表里多出 **`Xiaomi Pad 6 Pro（前置）`**、**`Xiaomi Pad 6 Pro（后置）`** 两个虚拟摄像头（系统设备里显示为 `Virtual Camera`）。
- 腾讯会议、Windows 相机、设置里的摄像头预览等都能选到它；**1920×1080@30fps**，实测体感**几乎无延迟**（实际体验取决于 Wi-Fi）。
- 平板前后摄都能用，电脑端不用改任何文件。

---

## 2. 原理（一图流）

```
平板（com.xiaomi.mi_connect_service / com.milink.service）
    本机设备类型 PHONE=1  ──► DH 元数据（protobuf）──► Wi-Fi ──►
电脑（小米电脑管家 DistributedService ──► MiDistributedCamera.dll）
    OnHardwareOnline: device_type: 1 ──► 创建虚拟摄像头 ──► 微信/腾讯会议/相机
```

- 电脑端 `MiDistributedCamera.dll` 只接受手机：收到平板的硬件通告时打  
  `[Hardware]OnHardwareOnline ... device_type: 2` 然后 `[Hardware]Not phone, ignore`，虚拟摄像头就不会创建。
- 平板侧这个 `device_type` 来自互联/分布式硬件（DH）的本机设备信息。模块挂载的钩子：
  1. 把 `com.xiaomi.continuity.identity.device.DeviceInfo` 的静态缓存 `sDeviceType` 置 1（实测真正生效的点）；
  2. 对身份层 / netbus / channel / DH 数据类（`dist.hardware.data.HardwareInfo`、`DeviceInfo` 等）的 `getDeviceType()` 做 2→1 兜底改写；
  3. 对 DH 的 `Builder.setDeviceType()`、以及 protobuf `HardwareMetaData$HardwareInfo$Builder.setDeviceType()` 做写入口兜底；
  4. **把设备名末尾加一个空格**（`Xiaomi Pad 6 Pro `）：电脑端 `ResourceManager::OnDeviceInfoChanged` 在「设备名没变」时会直接忽略设备信息变更（日志 `Ignore device change, device[Xiaomi Pad 6 Pro] name is same.`），改名一次才能让电脑端处理新的 device_type。
- 另外有两处**缓存**会让改动看起来“不生效”，安装步骤里会处理：
  - 平板自身的 DH 元数据带 `local_hardware_metadata_version / hash`，值没变就认为元数据没变、不重新上报；
  - 电脑端的并发会话管理（`concurrent_session`）如果残留了一个旧会话（例如 `kMiDrop` 互传），摄像头共享会报 `[Preempt]Failed to preempt` / `conflict type kMiDrop`，虚拟摄像头是灰的。重启 `MiSmartShareHost` 进程即可清掉。

---

## 3. 安装步骤

1. **安装 APK**（或直接 `adb install -r PadAsPhone-CamCoop.apk`）。装完没有图标，正常。
2. 打开 **LSPosed 管理器 → 模块 → Pad as Phone (CamCoop)**，启用；点开作用域，勾选：
   - ✅ `com.xiaomi.mi_connect_service`（小米互联通信服务）
   - ✅ `com.milink.service`（小米互联服务）
3. **重启平板**（让所有互联进程都带上模块）。只强停的话有时也能起效，但建议重启一次。
4. 电脑上**重启互联宿主**：任务管理器结束 `MiSmartShareHost`（或退出并重开小米电脑管家），等它自动拉起。
5. 让平板**亮屏解锁**，电脑和平板在同一 Wi-Fi；打开电脑相机/腾讯会议，摄像头里选 `Xiaomi Pad 6 Pro（前置/后置）`。
   - 第一次连接时，平板可能弹出「允许电脑使用摄像头」之类的提示，点允许。
   - 刚连上有几秒钟黑/灰是正常的，等 1–3 秒。

### 如果电脑端还是旧的（日志里仍有 `[Hardware]Not phone, ignore`）

说明还差一次「强制重新上报」。按顺序做：

1. **清掉平板上的 DH 元数据版本/缓存**（root），强制它重建元数据：
   ```bash
   adb shell su -c 'sed -i "/local_hardware_metadata_version/d; /local_hardware_metadata_hash/d" /data/data/com.milink.service/shared_prefs/distributed_hardware_setting.xml'
   ```
   也可以用脚本：[`force_metadata_refresh.sh`](tools/force_metadata_refresh.sh)
   ```bash
   adb push tools/force_metadata_refresh.sh /data/local/tmp/
   adb shell su -c 'sh /data/local/tmp/force_metadata_refresh.sh'
   ```
2. 重启平板，或强停两个互联包（会自动拉起）：
   ```bash
   adb shell su -c 'am force-stop com.xiaomi.mi_connect_service; am force-stop com.milink.service'
   ```
3. 电脑上再次结束 `MiSmartShareHost`；10–20 秒后它重新上线。
4. 验证日志（`C:\ProgramData\MI\AIoT\Log\MiDistCameraClient.log`）：
   - 应看到 `[Hardware]OnHardwareOnline, ... device_name: Xiaomi Pad 6 Pro , device_type: 1, ...`
   - 不再出现 `[Hardware]Not phone, ignore`
   - 打开相机后会出现 `[Preempt]Success to preempt`、`[lyra_rpc] ... open ok / configure ok / startPreview ok`、`[MiPlayCast]onStart`。

### 平板端模块是否加载成功

`adb logcat | grep CamCoopPad` 应能看到：

- `loaded in com.xiaomi.mi_connect_service`
- `forced sDeviceType = 1`
- `hooked-name ... getDeviceName() ... -> 'Xiaomi Pad 6 Pro '`（设备名末尾多一个空格）

在 `com.milink.service` 的进程里有些类因混淆挂钩失败（日志 `HOOK FAILED`）不影响最终效果。

---

## 4. 常见问题（FAQ）

**Q：电脑上平板的名字为什么多了一个空格？**  
A：有意而为之。电脑端在设备名不变时会忽略设备信息变更（见原理第 4 条），加个空格逼它处理一次。名字看起来就是 `Xiaomi Pad 6 Pro `（末尾有一个空格）。不想改名字的话，就得手动处理电脑端的设备信息缓存。

**Q：摄像头出来了但是灰的/黑的？**  
A：依次排查：① 看电脑日志里有没有 `Failed to preempt` / `conflict type kMiDrop`——有就结束 `MiSmartShareHost` 重启一次；② 平板是否亮屏解锁、是否和电脑在同一 Wi-Fi；③ 平板那端的互联/相机协同是否被别的应用占用相机（平板自带相机 App 占用也会失败）；④ 刚连上等几秒；⑤ 换一个应用试（Windows 相机 → 腾讯会议）。

**Q：提示“摄像头被占用”？**  
A：平板上的相机正被别的 App（含自带相机）使用；关掉它，或重启平板。

**Q：模块会改系统里的机型显示吗？**  
A：不会。模块只改「互联身份/分布式硬件」里的设备类型字段，不改 `ro.product.*` 等系统属性、不改设置里显示的机型名，也不改电脑端的任何文件。

**Q：重启平板后要重新设置吗？**  
A：不用。模块和 LSPosed 作用域都在，重启后自动加载。电脑端如果缓存没更新，按上面「强制重新上报」做一次。

**Q：会耗电/发热吗？**  
A：摄像头协同时平板要编码 1080p30 视频流，会明显比待机耗电；不用时关掉电脑端相机即可。

**Q：有副作用吗？**  
A：平板在互联/分布式硬件体系里会以 PHONE 身份出现，可能影响互联界面里的图标/叫法，或某些按设备类型过滤的功能。模块不改 `ro.product.*` 等系统属性、不改平板系统文件、不改电脑端文件。风险自担，别用于安全敏感场景。

**Q：其他机型能用吗？**  
A：未测试。原理上只要电脑端同样是「只认手机」的判断、且平板侧类名一致就可能可用。平板 6 Pro / HyperOS 3.0 已验证。

**Q：电脑管家更新后失效？**  
A：可能。需要重新适配（重新抓日志、找新的类名/字段）。

**Q：模块安全吗？签名是什么？**  
A：本地 debug 签名，代码只有这一个 `Entry.java`（源码在 [`module/`](module/)，约 250 行），全部是 LSPosed hook 和日志，没有联网、没有第三方依赖。

---

## 5. 检测工具：这台平板支不支持摄像头协同？

[`check_camcoop.py`](tools/check_camcoop.py) 是一个 PC 侧检测脚本（Python 3 + adb）：  
它用「结束 `MiSmartShareHost` → 让电脑重新发现平板 → 读取硬件通告」的方式模拟一次电脑 ↔ 平板交互，  
**不用装模块就能判断一台小米平板有没有摄像头协同能力**。

在装有小米电脑管家、adb 能看到平板的 Windows 电脑上运行：

```powershell
python tools\check_camcoop.py                # 自动触发一次交互再判断（默认）
python tools\check_camcoop.py --no-trigger   # 只读现有日志，不重启任何进程
python tools\check_camcoop.py --report check.txt
```

判断逻辑：

- 电脑端收到 `[Hardware]OnHardwareOnline`，且 `dh_owner: com.xiaomi.vtcamera`、`dh_attr` 里有 `cameraId` → **支持**；
  - `device_type=1 (PHONE)`：电脑端已接受；
  - `device_type=2 (PAD)`：被 `[Hardware]Not phone, ignore` 拦下，装本模块把类型改成 PHONE 即可；
- 通告里没有摄像头硬件 → **不支持**（模块只改设备类型，不能给平板增加摄像头能力）；
- 没有任何通告 → 无法判断，检查互联配对 / 同一 Wi-Fi / 电脑管家是否在运行。

> 注意：默认模式会结束一次 `MiSmartShareHost`（会自动拉起）；正在用平板摄像头开会时请加 `--no-trigger`。  
> 检测本身不需要 root（adb shell 就能读取平板信息）；只在 Pad 6 Pro / HyperOS 3.0 / 电脑管家 6.0.0.39 上验证过。

---

## 6. 文件清单

| 文件 / 目录 | 说明 |
| --- | --- |
| [`PadAsPhone-CamCoop.apk`](out/PadAsPhone-CamCoop.apk)（[139 网盘](https://yun.139.com/shareweb/#/w/i/2zZhpV5rwhgw3)） | 成品模块 APK（当前构建，已验证可用） |
| [`PadAsPhone-CamCoop-src.zip`](out/PadAsPhone-CamCoop-src.zip)（[139 网盘](https://yun.139.com/shareweb/#/w/i/2zZhqn7sRTAip)） | 源码 + 文档打包 |
| [`module/`](module/) | 模块源码：`Entry.java`、清单、`xposed_init`、LSPosed 作用域 |
| [`tools/`](tools/) | 构建与检测工具（`build_module.py`、`check_camcoop.py`、`force_metadata_refresh.sh` 等） |
| [`docs/archive/`](docs/archive/) | 早期阶段文档存档 |
| [`README.md`](README.md) | 本说明 |
| [`HANDOFF.md`](HANDOFF.md) | 技术交接：根因、证据、排障细节 |
| [`酷安发帖文案.md`](酷安发帖文案.md)、[`酷安正文.txt`](酷安正文.txt) | 酷安发帖资料与纯文本正文 |

> 考虑近期网盘事件，APK 与打包源码另提供了中国移动网盘（139）分享链接。`inbox/`（约 418 MB 取证材料）、`backup/` 等本地排查文件未上传。

---

## 7. 复现构建

工具链：JDK 17 + Android SDK platform-36 + build-tools 36.0.0。

```powershell
$env:JAVA_HOME="<你的 JDK 17 目录>"; $env:PATH="$env:JAVA_HOME\bin;$env:PATH"
python tools\build_module.py --tc "<工具链根目录>"
# -> out\PadAsPhone-CamCoop.apk
```

- `--tc` 目录约定的结构：`<tc>\jdk`、`<tc>\sdk\platforms\android-36`、`<tc>\sdk\build-tools\36.0.0`；  
  调试 keystore 在 `<tc>\debug.jks`（不存在会自动生成，密码 `android`）。  
  我本机是 `python tools\build_module.py` 直接跑（默认 `--tc D:\camcoop-tc`）。
- 依赖：`module/libs/xposed-api-82.jar`
- 构建脚本输出 `apksigner verify --print-certs` 会打印自签名证书信息，属正常。

---

## 8. 致谢与声明

- 感谢 LSPosed / Xposed 生态。
- 本项目是基于本人设备实测的逆向折腾结果，与小米官方无关；不提供任何 root/刷机教学，也不保证其它设备完全可用。
- 使用即视为了解风险：改系统服务的行为可能导致互联功能异常、更新后失效等，后果自负。
