package com.camcoop.padphone;

import android.util.Log;

import java.util.concurrent.atomic.AtomicInteger;

import de.robv.android.xposed.IXposedHookLoadPackage;
import de.robv.android.xposed.XC_MethodHook;
import de.robv.android.xposed.XposedBridge;
import de.robv.android.xposed.XposedHelpers;
import de.robv.android.xposed.callbacks.XC_LoadPackage;

/**
 * 让小米平板在「连续互联 / 分布式硬件」设备身份里自报为 PHONE 而不是 PAD。
 *
 * 门禁（电脑端 MiDistributedCamera.dll）：
 *   [Hardware]OnHardwareOnline ... device_type: 2 (PAD) -> "[Hardware]Not phone, ignore"
 * 枚举：PHONE=1, PAD=2 (com.xiaomi.continuity.netbus.DeviceTypeV2)。
 *
 * v1.1：加「全量调用日志」——每个被 hook 的 getter 每次被调用都记录返回值，
 *      并对前几次打印调用栈，用来确认设备通告到底走哪一个方法。
 *      同时把改写面扩大到 netbus.DeviceInfo / DeviceInfoV2 / TrustedDeviceInfo
 *      （这些是本机会被序列化出去的身份对象）。
 */
public class Entry implements IXposedHookLoadPackage {

    static final String TAG = "CamCoopPad";
    static final int DEVICE_TYPE_PHONE = 1;
    static final int DEVICE_TYPE_PAD = 2;

    static final String[] TARGET_PACKAGES = {
            "com.xiaomi.mi_connect_service",
            "com.milink.service"
    };

    private static final AtomicInteger stackBudget = new AtomicInteger(6);

    @Override
    public void handleLoadPackage(XC_LoadPackage.LoadPackageParam lpparam) {
        if (!isTarget(lpparam.packageName)) {
            return;
        }
        log("loaded in " + lpparam.packageName + " process=" + lpparam.processName);
        log("model=" + android.os.Build.MODEL + " device=" + android.os.Build.DEVICE
                + " characteristics=" + sysProp("ro.build.characteristics"));

        // 1) 本机身份路径
        hookDeviceType(lpparam, "com.xiaomi.continuity.identity.device.DeviceInfo", "getDeviceType", true);
        hookDeviceType(lpparam, "com.xiaomi.continuity.identity.DeviceInfoNative", "getDeviceType", true);
        hookDeviceType(lpparam, "com.xiaomi.continuity.proxy.DeviceTypeProvide", "getDeviceType", true);

        // 2) 会被序列化到对端的设备对象（本机也会走这里）
        hookDeviceType(lpparam, "com.xiaomi.continuity.netbus.DeviceInfo", "getDeviceType", true);
        hookDeviceType(lpparam, "com.xiaomi.continuity.netbus.DeviceInfoV2", "getDeviceType", true);
        hookDeviceType(lpparam, "com.xiaomi.continuity.networking.TrustedDeviceInfo", "getDeviceType", true);
        hookDeviceType(lpparam, "com.xiaomi.continuity.channel.ChannelInfo", "getDeviceType", true);
        hookDeviceType(lpparam, "com.xiaomi.continuity.channel.ChannelInfoV2", "getDeviceType", true);

        // 3) ★ 真正的 DH 通告对象：电脑端日志里那个 HardwareInfo
        //    (deviceId/deviceName/deviceType/dhAttr/dhId/dhOwner/dhProperty/dhType)
        //    getDeviceType() 返回的就是电脑端看到的 device_type。
        hookDeviceType(lpparam, "com.xiaomi.dist.hardware.data.HardwareInfo", "getDeviceType", true);
        // ★ 本机 DeviceInfo（MetaDataStore / DeviceInfoExt 用的那个，deviceType=2 就出自这里）
        hookDeviceType(lpparam, "com.xiaomi.dist.hardware.data.DeviceInfo", "getDeviceType", true);
        // 老版本可能叫这个名字
        hookDeviceType(lpparam, "com.xiaomi.dist.hardware.data.HardwareInfoV2", "getDeviceType", true);
        hookDeviceType(lpparam, "com.xiaomi.dist.hardware.data.DHDeviceInfo", "getDeviceType", true);

        // 4) ★★ 写入口：getter 不被调用（字段直接序列化），所以必须拦 Builder 的 setter。
        hookDeviceTypeSetter(lpparam, "com.xiaomi.dist.hardware.data.HardwareInfo$Builder");
        // 同族的 DeviceInfo（DH 层也有一份设备信息）
        hookDeviceTypeSetter(lpparam, "com.xiaomi.dist.hardware.data.DeviceInfo$Builder");

        // 5) ★★★ 真正上线的路径：DH 元数据是 protobuf，Java Bean 的 setter/getter 都不走。
        //    com.xiaomi.dist.hardware.proto.HardwareMetaData$HardwareInfo$Builder
        //      .setDeviceType(int) -> setDeviceType(int) 写进 proto，再序列化发给电脑端。
        hookDeviceTypeSetter(lpparam,
                "com.xiaomi.dist.hardware.proto.HardwareMetaData$HardwareInfo$Builder");
        hookDeviceTypeSetter(lpparam,
                "com.xiaomi.dist.hardware.proto.HardwareMetaData$DeviceInfo$Builder");

        // 3) 兜底：静态缓存
        try {
            Class<?> c = XposedHelpers.findClass("com.xiaomi.continuity.identity.device.DeviceInfo",
                    lpparam.classLoader);
            XposedHelpers.setStaticIntField(c, "sDeviceType", DEVICE_TYPE_PHONE);
            log("forced sDeviceType = " + DEVICE_TYPE_PHONE);
        } catch (Throwable t) {
            log("sDeviceType force failed (ignore): " + t);
        }

        // 4) 让"设备名"变化一次：电脑端 ResourceManager::OnDeviceInfoChanged 只在
        //    设备名不同时才处理设备信息变更（"Ignore device change, name is same"）。
        //    我们在名字后面加一个空格，逼电脑端重新处理一次设备信息 —— 那时
        //    device_type 已经是 1，摄像头才会被接受。
        //    注意：这会让设备名多一个空格（直到卸载模块）。
        hookDeviceName(lpparam, "com.xiaomi.continuity.identity.device.DeviceInfo");
        hookDeviceName(lpparam, "com.xiaomi.continuity.identity.DeviceInfoNative");
    }

    private static boolean isTarget(String pkg) {
        for (String t : TARGET_PACKAGES) {
            if (t.equals(pkg)) {
                return true;
            }
        }
        return false;
    }

    private void hookDeviceType(XC_LoadPackage.LoadPackageParam lpparam, final String cls,
                                final String method, final boolean rewrite) {
        try {
            Class<?> c = XposedHelpers.findClass(cls, lpparam.classLoader);
            int n = 0;
            for (java.lang.reflect.Method m : c.getDeclaredMethods()) {
                if (!m.getName().equals(method)) {
                    continue;
                }
                if (m.getReturnType() != int.class) {
                    continue;
                }
                XposedBridge.hookMethod(m, new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        Object r = param.getResult();
                        if (!(r instanceof Integer)) {
                            return;
                        }
                        int v = (Integer) r;
                        boolean pad = (v == DEVICE_TYPE_PAD);
                        // 全量记录：值是多少、是谁调的
                        log("CALL " + cls + "." + method + "() = " + v
                                + (pad ? " [PAD]" : "")
                                + (param.thisObject == null ? " (static)" : ""));
                        if (pad && stackBudget.getAndDecrement() > 0) {
                            log("stack:\n" + Log.getStackTraceString(new Throwable("caller")));
                        }
                        if (rewrite && pad) {
                            param.setResult(DEVICE_TYPE_PHONE);
                            log("rewrite " + cls + "." + method + "() " + v + " -> " + DEVICE_TYPE_PHONE);
                        }
                    }
                });
                n++;
            }
            log(n > 0 ? ("hooked " + cls + "." + method + " x" + n)
                      : ("MISS " + cls + "." + method + " (no int-returning overload)"));
        } catch (Throwable t) {
            log("HOOK FAILED " + cls + "." + method + "(): " + t);
        }
    }

    /**
     * 拦截 setDeviceType(int)：把写入的 PAD(2) 改成 PHONE(1)。
     * 这是 DH 通告里 device_type 的唯一写入口（getter 从未被调用，字段是 final 直接序列化）。
     */
    private void hookDeviceTypeSetter(XC_LoadPackage.LoadPackageParam lpparam, final String cls) {
        try {
            Class<?> c = XposedHelpers.findClass(cls, lpparam.classLoader);
            int n = 0;
            for (java.lang.reflect.Method m : c.getDeclaredMethods()) {
                if (!m.getName().equals("setDeviceType")) {
                    continue;
                }
                if (m.getParameterTypes().length != 1
                        || m.getParameterTypes()[0] != int.class) {
                    continue;
                }
                XposedBridge.hookMethod(m, new XC_MethodHook() {
                    @Override
                    protected void beforeHookedMethod(MethodHookParam param) {
                        Object a = param.args[0];
                        if (!(a instanceof Integer)) {
                            return;
                        }
                        int v = (Integer) a;
                        if (v != DEVICE_TYPE_PAD) {
                            return;
                        }
                        param.args[0] = DEVICE_TYPE_PHONE;
                        log("SET " + cls + ".setDeviceType(" + v + ") -> " + DEVICE_TYPE_PHONE);
                        if (stackBudget.getAndDecrement() > 0) {
                            log("setter stack:\n" + Log.getStackTraceString(new Throwable("caller")));
                        }
                    }
                });
                n++;
            }
            log(n > 0 ? ("hooked-setter " + cls + " x" + n)
                      : ("MISS-setter " + cls));
        } catch (Throwable t) {
            log("HOOK FAILED setter " + cls + ": " + t);
        }
    }

    /**
     * 让设备名带上一个后缀（只加一次，避免反复拼接）。
     * 目的：电脑端 ResourceManager::OnDeviceInfoChanged 判断
     *   "Ignore device change, device[X] name is same."
     * —— 设备名不变就跳过本次设备信息变更处理，导致 device_type 的新值永远不生效。
     * 改一次名字即可逼电脑端重新处理。
     */
    private void hookDeviceName(XC_LoadPackage.LoadPackageParam lpparam, final String cls) {
        final String SUFFIX = " ";
        try {
            Class<?> c = XposedHelpers.findClass(cls, lpparam.classLoader);
            int n = 0;
            for (java.lang.reflect.Method m : c.getDeclaredMethods()) {
                if (!m.getName().equals("getDeviceName")) {
                    continue;
                }
                if (m.getReturnType() != String.class) {
                    continue;
                }
                XposedBridge.hookMethod(m, new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        Object r = param.getResult();
                        if (!(r instanceof String)) {
                            return;
                        }
                        String s = (String) r;
                        if (s.endsWith(SUFFIX)) {
                            return;
                        }
                        param.setResult(s + SUFFIX);
                        log("NAME " + cls + ".getDeviceName() = '" + s + "' -> '" + s + SUFFIX + "'");
                    }
                });
                n++;
            }
            log(n > 0 ? ("hooked-name " + cls + " x" + n) : ("MISS-name " + cls));
        } catch (Throwable t) {
            log("HOOK FAILED name " + cls + ": " + t);
        }
    }

    private static String sysProp(String key) {
        try {
            Class<?> sp = Class.forName("android.os.SystemProperties");
            Object v = sp.getMethod("get", String.class).invoke(null, key);
            return String.valueOf(v);
        } catch (Throwable t) {
            return "(err:" + t.getClass().getSimpleName() + ")";
        }
    }

    private static void log(String msg) {
        XposedBridge.log(TAG + ": " + msg);
        try {
            Log.i(TAG, msg);
        } catch (Throwable ignored) {
        }
    }
}
