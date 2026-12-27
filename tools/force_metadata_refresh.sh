#!/system/bin/sh
# 强制小米平板重新构建并上报分布式硬件（DH）元数据。
#
# 什么时候用：
#   模块（PadAsPhone-CamCoop）已启用、平板已重启，但电脑端日志里仍是
#   [Hardware]OnHardwareOnline ... device_type: 2，或仍然出现 [Hardware]Not phone, ignore。
#   说明平板 DH 元数据缓存没有重建，或者电脑端没有收到新元数据。
#
# 做了什么：
#   1) 备份 /data/data/com.milink.service/shared_prefs/distributed_hardware_setting.xml
#      到 /data/local/tmp；
#   2) 删掉 local_hardware_metadata_version 和 local_hardware_metadata_hash 两行；
#   3) 强停两个互联包（它们会自己拉起，随后重建并重新上报元数据）。
#
# 用法（设备已 root，adb shell 里执行）：
#   adb push tools/force_metadata_refresh.sh /data/local/tmp/
#   adb shell su -c 'sh /data/local/tmp/force_metadata_refresh.sh'
# 然后重启平板（更稳），或等互联服务自动拉起。
set -e

PKG=com.milink.service
PREFS=/data/data/$PKG/shared_prefs/distributed_hardware_setting.xml
TS=$(date +%Y%m%d%H%M%S)
BAK=/data/local/tmp/distributed_hardware_setting.xml.bak.$TS

if [ ! -f "$PREFS" ]; then
    echo "找不到 $PREFS（平板可能没装/没启动小米互联服务）"
    exit 1
fi

cp "$PREFS" "$BAK"
echo "已备份原文件 -> $BAK"

am force-stop com.xiaomi.mi_connect_service 2>/dev/null || true
am force-stop "$PKG" 2>/dev/null || true
sleep 1

sed -i '/local_hardware_metadata_version/d' "$PREFS"
sed -i '/local_hardware_metadata_hash/d' "$PREFS"

echo "--- 当前 $PREFS ---"
cat "$PREFS"
echo "已清除 local_hardware_metadata_version / local_hardware_metadata_hash"
echo "现在重启平板，或等待互联服务自动拉起，让平板重建并重新上报元数据。"
echo "随后在电脑上结束 MiSmartShareHost 进程（会自动拉起），再打开相机即可。"
