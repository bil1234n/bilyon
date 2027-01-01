package com.bilyon.nativemodules.touch

import android.Manifest
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import android.nfc.NfcAdapter
import android.nfc.cardemulation.CardEmulation
import android.os.Build
import android.os.Bundle
import androidx.core.content.ContextCompat
import com.bilyon.nativemodules.b64u
import com.bilyon.nativemodules.emit
import com.bilyon.nativemodules.fromB64u
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.LifecycleEventListener
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.UiThreadUtil
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/**
 * Touch to pay, as far as the hardware goes: carries packets between two phones and nothing more. Who is paid, how
 * much, and every signature are decided in src/touch, so this file never sees an amount.
 */
class TouchModule(private val ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx), LifecycleEventListener,
    Answerer {
    override fun getName() = "BilyonTouch"

    private val nfc: NfcAdapter? by lazy { NfcAdapter.getDefaultAdapter(ctx) }
    private val bluetooth: BluetoothAdapter?
        get() = (ctx.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager)?.adapter

    private val io = Executors.newCachedThreadPool()
    private val count = AtomicInteger()
    private val links = ConcurrentHashMap<String, Reach>()
    private val waiting = ConcurrentHashMap<String, (ByteArray) -> Unit>()
    private var listening = false
    private var seeking = false
    private var peripheral: BleAnswer? = null
    private var seeker: BleSeeker? = null

    init {
        ctx.addLifecycleEventListener(this)
    }

    @ReactMethod fun addListener(eventName: String) = Unit
    @ReactMethod fun removeListeners(n: Double) = Unit

    private fun may(vararg permissions: String) = permissions.all {
        ContextCompat.checkSelfPermission(ctx, it) == PackageManager.PERMISSION_GRANTED
    }

    private fun mayAdvertise() = Build.VERSION.SDK_INT < 31 ||
        may(Manifest.permission.BLUETOOTH_ADVERTISE, Manifest.permission.BLUETOOTH_CONNECT)

    /** Before Android 12, looking for Bluetooth phones counts as asking where you are. */
    private fun mayScan() = if (Build.VERSION.SDK_INT < 31) may(Manifest.permission.ACCESS_FINE_LOCATION)
        else may(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)

    @ReactMethod
    fun availability(promise: Promise) {
        val nfcOn = nfc?.isEnabled == true
        val card = ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_NFC_HOST_CARD_EMULATION)
        val radio = bluetooth != null
        val radioOn = bluetooth?.isEnabled == true
        promise.resolve(Arguments.createMap().apply {
            putBoolean("nfcAnswer", nfcOn && card)
            putBoolean("nfcRead", nfcOn)
            putBoolean("bluetooth", radioOn && mayAdvertise() && mayScan())
            putString("problem", when {
                nfc != null && !nfcOn -> "nfc_off"
                nfc != null -> null
                radio && !radioOn -> "bluetooth_off"
                radio && Build.VERSION.SDK_INT >= 31 && !(mayAdvertise() && mayScan()) -> "permission"
                else -> null
            })
        })
    }

    // ------------------------------------------------------------------ being paid

    override fun onFrame(link: String, frame: ByteArray, frameSize: Int, reply: (ByteArray) -> Unit) {
        val exchange = "x${count.incrementAndGet()}"
        waiting[exchange] = reply
        ctx.emit("BilyonTouchFrame") {
            putString("link", link)
            putString("exchange", exchange)
            putString("data", b64u(frame))
            putInt("frameSize", frameSize)
        }
    }

    override fun onContact(link: String, touching: Boolean) = ctx.emit("BilyonTouchContact") {
        putString("link", link)
        putBoolean("touching", touching)
    }

    @ReactMethod
    fun reply(exchange: String, data: String) {
        waiting.remove(exchange)?.invoke(if (data.isEmpty()) ByteArray(0) else fromB64u(data))
    }

    /** While this screen is open, a reader that asks for a Bilyon phone reaches this app and no other. */
    private fun preferCard(on: Boolean) {
        val adapter = nfc ?: return
        val activity = ctx.currentActivity ?: return
        UiThreadUtil.runOnUiThread {
            runCatching {
                val cards = CardEmulation.getInstance(adapter)
                if (on) cards.setPreferredService(activity, ComponentName(ctx, TouchCardService::class.java))
                else cards.unsetPreferredService(activity)
            }
        }
    }

    @ReactMethod
    fun startListening(promise: Promise) {
        listening = true
        TouchHub.answerer = this
        preferCard(true)
        openPeripheral()
        promise.resolve(true)
    }

    private fun openPeripheral() {
        val radio = bluetooth?.takeIf { it.isEnabled && mayAdvertise() } ?: return
        if (peripheral == null && radio.bluetoothLeAdvertiser != null) {
            peripheral = BleAnswer(ctx, radio, this).also { b -> runCatching { b.start() }.onFailure { b.stop() } }
        }
    }

    private fun quiet() {
        TouchHub.answerer = null
        preferCard(false)
        peripheral?.stop()
        peripheral = null
        waiting.clear()
    }

    @ReactMethod
    fun stopListening(promise: Promise) {
        listening = false
        quiet()
        promise.resolve(true)
    }

    // ------------------------------------------------------------------ paying

    private fun found(r: Reach) {
        val id = "${r.medium}-${count.incrementAndGet()}"
        links[id] = r
        ctx.emit("BilyonTouchLink") {
            putString("link", id)
            putString("medium", r.medium)
            putInt("frameSize", r.frameSize)
        }
    }

    private fun gone(r: Reach) {
        val id = links.entries.firstOrNull { it.value === r }?.key ?: return
        links.remove(id)
        ctx.emit("BilyonTouchGone") { putString("link", id) }
    }

    private fun readCards(on: Boolean) {
        val adapter = nfc ?: return
        val activity = ctx.currentActivity ?: return
        UiThreadUtil.runOnUiThread {
            runCatching {
                if (!on) return@runCatching adapter.disableReaderMode(activity)
                val flags = NfcAdapter.FLAG_READER_NFC_A or NfcAdapter.FLAG_READER_NFC_B or
                    NfcAdapter.FLAG_READER_SKIP_NDEF_CHECK or NfcAdapter.FLAG_READER_NO_PLATFORM_SOUNDS
                adapter.enableReaderMode(activity, { tag -> io.execute { NfcReach.open(tag)?.let(::found) } }, flags,
                    Bundle().apply { putInt(NfcAdapter.EXTRA_READER_PRESENCE_CHECK_DELAY, 1_000) })
            }
        }
    }

    private fun openSeeker() {
        val radio = bluetooth?.takeIf { it.isEnabled && mayScan() } ?: return
        if (seeker == null) {
            seeker = BleSeeker(ctx, radio, ::found, ::gone).also { b -> runCatching { b.start() }.onFailure { b.stop() } }
        }
    }

    private fun rest() {
        readCards(false)
        seeker?.stop()
        seeker = null
        links.values.forEach { runCatching { it.close() } }
        links.clear()
    }

    @ReactMethod
    fun startSeeking(promise: Promise) {
        seeking = true
        readCards(true)
        openSeeker()
        promise.resolve(true)
    }

    @ReactMethod
    fun stopSeeking(promise: Promise) {
        seeking = false
        rest()
        promise.resolve(true)
    }

    @ReactMethod
    fun transceive(link: String, data: String, promise: Promise) {
        val r = links[link] ?: return promise.reject("PARTED", "The phones moved apart")
        io.execute {
            try {
                promise.resolve(b64u(r.transceive(fromB64u(data))))
            } catch (e: Exception) { // TagLostException, IOException: the phones parted
                gone(r)
                runCatching { r.close() }
                promise.reject("PARTED", e)
            }
        }
    }

    @ReactMethod
    fun closeLink(link: String) {
        links.remove(link)?.let { r -> io.execute { runCatching { r.close() } } }
    }

    // ------------------------------------------------------------------ the app comes and goes

    override fun onHostResume() {
        if (listening) {
            TouchHub.answerer = this
            preferCard(true)
            openPeripheral()
        }
        if (seeking) {
            readCards(true)
            openSeeker()
        }
    }

    /** Never pay, or be paid, from the background. */
    override fun onHostPause() {
        if (listening) quiet()
        if (seeking) rest()
    }

    override fun onHostDestroy() = Unit

    override fun invalidate() {
        listening = false
        seeking = false
        quiet()
        rest()
        ctx.removeLifecycleEventListener(this)
        io.shutdown()
    }
}
