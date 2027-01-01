package com.bilyon.nativemodules

import android.accessibilityservice.AccessibilityServiceInfo
import android.app.KeyguardManager
import android.content.Context
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.os.Build
import android.os.Debug
import android.view.WindowManager
import android.view.accessibility.AccessibilityManager
import androidx.biometric.BiometricManager
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.UiThreadUtil
import java.io.File

/**
 * What we can tell about the phone, and a curtain over the screen. These are hints: somebody determined can hide a
 * rooted phone from any app. They only ever switch things off (offline money); nothing relies on them being honest.
 */
class GuardModule(private val ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx) {
    override fun getName() = "BilyonGuard"

    private fun rooted(): Boolean {
        if (Build.TAGS?.contains("test-keys") == true) return true
        val path = System.getenv("PATH").orEmpty().split(':') + listOf("/sbin", "/system/bin", "/system/xbin",
            "/system/sbin", "/vendor/bin", "/su/bin", "/data/local/bin", "/data/local/xbin", "/data/local")
        if (path.any { File(it, "su").exists() }) return true
        if (listOf("/sbin/.magisk", "/data/adb/magisk", "/data/adb/ksu", "/data/adb/ap", "/system/app/Superuser.apk")
                .any { File(it).exists() }) return true
        return runCatching {
            File("/proc/self/mounts").useLines { lines -> lines.any { "magisk" in it || "KSU" in it } }
        }.getOrDefault(false)
    }

    private fun emulator() = Build.FINGERPRINT.startsWith("generic") || Build.FINGERPRINT.contains("emulator") ||
        Build.HARDWARE in setOf("goldfish", "ranchu", "vbox86") || Build.PRODUCT.startsWith("sdk_") ||
        Build.MANUFACTURER.contains("Genymotion")

    private fun debugger() = Debug.isDebuggerConnected() || Debug.waitingForDebugger() || runCatching {
        File("/proc/self/status").useLines { l -> l.first { it.startsWith("TracerPid") } }.substringAfter(':').trim() != "0"
    }.getOrDefault(false)

    /** Tools that rewrite a running app leave their libraries in its memory map. */
    private fun injected() = runCatching {
        File("/proc/self/maps").useLines { lines ->
            lines.any { l -> HOOKS.any { l.contains(it, ignoreCase = true) } }
        }
    }.getOrDefault(false)

    /** Banking malware drives phones through the accessibility service. Screen readers that came with the phone or are
     *  signed by its maker are fine; a sideloaded app that can read and tap every screen is not. */
    private fun remoteControlled(): Boolean {
        val am = ctx.getSystemService(Context.ACCESSIBILITY_SERVICE) as AccessibilityManager
        return am.getEnabledAccessibilityServiceList(AccessibilityServiceInfo.FEEDBACK_ALL_MASK).any { s ->
            val app = s.resolveInfo?.serviceInfo?.applicationInfo ?: return@any false
            val shipped = app.flags and (ApplicationInfo.FLAG_SYSTEM or ApplicationInfo.FLAG_UPDATED_SYSTEM_APP) != 0
            !shipped && installer(app.packageName) !in STORES
        }
    }

    private fun installer(pkg: String): String? = runCatching {
        if (Build.VERSION.SDK_INT >= 30) ctx.packageManager.getInstallSourceInfo(pkg).installingPackageName
        else @Suppress("DEPRECATION") ctx.packageManager.getInstallerPackageName(pkg)
    }.getOrNull()

    private fun biometrics(): String {
        val ok = BiometricManager.from(ctx).canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG) ==
            BiometricManager.BIOMETRIC_SUCCESS
        val pm = ctx.packageManager
        return when {
            !ok -> "none"
            pm.hasSystemFeature(PackageManager.FEATURE_FINGERPRINT) -> "fingerprint"
            Build.VERSION.SDK_INT >= 29 && pm.hasSystemFeature(PackageManager.FEATURE_FACE) -> "face"
            else -> "fingerprint"
        }
    }

    @ReactMethod
    fun signals(promise: Promise) {
        val keyguard = ctx.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
        promise.resolve(Arguments.createMap().apply {
            putBoolean("rooted", rooted())
            putBoolean("emulator", emulator())
            putBoolean("debugger", debugger())
            putBoolean("hooked", injected() || remoteControlled())
            putBoolean("screen_lock", keyguard.isDeviceSecure)
            putString("biometrics", biometrics())
        })
    }

    /** No screenshots, no screen recording, no picture in the app switcher, and no other app may draw on top. */
    @ReactMethod
    fun protectScreen(on: Boolean) {
        val activity = ctx.currentActivity ?: return
        UiThreadUtil.runOnUiThread {
            if (on) activity.window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            else activity.window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
            if (Build.VERSION.SDK_INT >= 31) activity.window.setHideOverlayWindows(on)
        }
    }

    private companion object {
        val HOOKS = listOf("frida", "gum-js", "xposed", "lsposed", "substrate", "libriru", "zygisk")
        val STORES = setOf("com.android.vending", "com.huawei.appmarket", "com.sec.android.app.samsungapps",
            "com.xiaomi.mipicks", "com.transsnet.store")
    }
}
