package com.bilyon.nativemodules

import android.util.Base64
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.WritableMap
import com.facebook.react.modules.core.DeviceEventManagerModule

private const val B64 = Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING

internal fun b64u(b: ByteArray): String = Base64.encodeToString(b, B64)
internal fun fromB64u(s: String): ByteArray = Base64.decode(s, B64)

/** Sends an event to NativeEventEmitter listeners. Dropped quietly while the JavaScript side is restarting. */
internal fun ReactApplicationContext.emit(name: String, fill: WritableMap.() -> Unit) {
    if (!hasActiveReactInstance()) return
    getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java).emit(name, Arguments.createMap().apply(fill))
}
