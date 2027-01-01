package com.bilyon.nativemodules

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.modules.core.DeviceEventManagerModule

/** Streams linear acceleration (gravity removed, m/s^2) fused with the latest gyroscope reading (rad/s). */
class MotionModule(private val ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx), SensorEventListener {
    override fun getName() = "BilyonMotion"

    private val sm by lazy { ctx.getSystemService(Context.SENSOR_SERVICE) as SensorManager }
    private val gyro = FloatArray(3)

    @ReactMethod
    fun start(hz: Double, promise: Promise) {
        val lin = sm.getDefaultSensor(Sensor.TYPE_LINEAR_ACCELERATION)
            ?: return promise.reject("E_UNAVAILABLE", "Linear acceleration sensor unavailable")
        val periodUs = (1_000_000.0 / hz.coerceIn(10.0, 200.0)).toInt()
        sm.registerListener(this, lin, periodUs)
        sm.getDefaultSensor(Sensor.TYPE_GYROSCOPE)?.let { sm.registerListener(this, it, periodUs) }
        promise.resolve(true)
    }

    @ReactMethod
    fun stop(promise: Promise) { sm.unregisterListener(this); promise.resolve(true) }

    @ReactMethod fun addListener(eventName: String) {}
    @ReactMethod fun removeListeners(count: Double) {}

    override fun onSensorChanged(e: SensorEvent) {
        when (e.sensor.type) {
            Sensor.TYPE_GYROSCOPE -> System.arraycopy(e.values, 0, gyro, 0, 3)
            Sensor.TYPE_LINEAR_ACCELERATION -> {
                val m = Arguments.createMap().apply {
                    putDouble("t", e.timestamp / 1_000_000.0)
                    putDouble("ax", e.values[0].toDouble()); putDouble("ay", e.values[1].toDouble())
                    putDouble("az", e.values[2].toDouble())
                    putDouble("gx", gyro[0].toDouble()); putDouble("gy", gyro[1].toDouble())
                    putDouble("gz", gyro[2].toDouble())
                }
                ctx.getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
                    .emit("BilyonMotionSample", m)
            }
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
}
