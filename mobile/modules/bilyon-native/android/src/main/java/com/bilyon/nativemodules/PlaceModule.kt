package com.bilyon.nativemodules

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import androidx.core.content.ContextCompat
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod

/** One position, asked for when people shake their phones together to split a bill. Nothing runs in the background. */
class PlaceModule(private val ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx) {
    override fun getName() = "BilyonPlace"

    @SuppressLint("MissingPermission")
    @ReactMethod
    fun current(promise: Promise) {
        val allowed = ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED
        val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val sources = listOf(LocationManager.NETWORK_PROVIDER, LocationManager.GPS_PROVIDER)
            .filter { runCatching { lm.isProviderEnabled(it) }.getOrDefault(false) }
        if (!allowed || sources.isEmpty()) return promise.resolve(null)

        var answered = false
        fun answer(l: Location?) {
            if (answered) return
            answered = true
            promise.resolve(l?.let {
                Arguments.createMap().apply { putDouble("lat", it.latitude); putDouble("lon", it.longitude) }
            })
        }
        val recent = sources.mapNotNull { lm.getLastKnownLocation(it) }.maxByOrNull { it.time }
        if (recent != null && System.currentTimeMillis() - recent.time < 120_000 && recent.accuracy < 100) {
            return answer(recent)
        }
        val main = Handler(Looper.getMainLooper())
        if (Build.VERSION.SDK_INT >= 30) {
            val stop = CancellationSignal()
            main.postDelayed({ stop.cancel(); answer(recent) }, 6_000)
            lm.getCurrentLocation(sources.first(), stop, ContextCompat.getMainExecutor(ctx)) { answer(it ?: recent) }
        } else {
            val once = object : LocationListener {
                override fun onLocationChanged(l: Location) = answer(l)

                @Deprecated("Called by Android 9 and older")
                override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) = Unit
                override fun onProviderEnabled(provider: String) = Unit
                override fun onProviderDisabled(provider: String) = Unit
            }
            main.postDelayed({ lm.removeUpdates(once); answer(recent) }, 6_000)
            @Suppress("DEPRECATION") lm.requestSingleUpdate(sources.first(), once, Looper.getMainLooper())
        }
    }
}
