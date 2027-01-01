package com.bilyon.nativemodules.touch

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothGattServer
import android.bluetooth.BluetoothGattServerCallback
import android.bluetooth.BluetoothGattService
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.ParcelUuid
import java.io.IOException
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/*
 * Bluetooth Low Energy, for phones that can't do this over NFC (iPhones may not act as a card in Ethiopia). The phone
 * being paid advertises one fixed service; its radio address is random and changes by itself. The payer only connects
 * when the signal says the phones are practically touching, and everything said over the link is encrypted and signed by
 * the app, so Bluetooth itself is trusted with nothing.
 */
internal val SERVICE: UUID = UUID.fromString("42494c59-4f4e-4001-8000-746f75636821")
private val TO_PAYEE: UUID = UUID.fromString("42494c59-4f4e-4002-8000-746f75636821")
private val TO_PAYER: UUID = UUID.fromString("42494c59-4f4e-4003-8000-746f75636821")
private val NOTIFY_SWITCH: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
private const val MAX_FRAME = 512

/** The phone being paid. */
@SuppressLint("MissingPermission")
internal class BleAnswer(private val ctx: Context, private val adapter: BluetoothAdapter, private val app: Answerer) {
    private var server: BluetoothGattServer? = null
    private val sizes = ConcurrentHashMap<String, Int>()
    private val out = BluetoothGattCharacteristic(TO_PAYER, BluetoothGattCharacteristic.PROPERTY_NOTIFY, 0).apply {
        addDescriptor(BluetoothGattDescriptor(NOTIFY_SWITCH,
            BluetoothGattDescriptor.PERMISSION_READ or BluetoothGattDescriptor.PERMISSION_WRITE))
    }
    private val advertising = object : AdvertiseCallback() {}

    private fun id(d: BluetoothDevice) = "ble-${d.address}"

    private val callback = object : BluetoothGattServerCallback() {
        override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                sizes.remove(device.address)
                app.onContact(id(device), false)
            }
        }

        override fun onMtuChanged(device: BluetoothDevice, mtu: Int) {
            sizes[device.address] = mtu
        }

        override fun onDescriptorWriteRequest(device: BluetoothDevice, requestId: Int, descriptor: BluetoothGattDescriptor,
                                              preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray?) {
            if (responseNeeded) server?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, 0, null)
            app.onContact(id(device), true)
        }

        override fun onCharacteristicWriteRequest(device: BluetoothDevice, requestId: Int,
                                                  characteristic: BluetoothGattCharacteristic, preparedWrite: Boolean,
                                                  responseNeeded: Boolean, offset: Int, value: ByteArray?) {
            val fine = characteristic.uuid == TO_PAYEE && !preparedWrite && offset == 0 && value != null
            if (responseNeeded) {
                server?.sendResponse(device, requestId, if (fine) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_FAILURE,
                    0, null)
            }
            if (!fine || value == null) return
            val room = minOf((sizes[device.address] ?: 23) - 3, MAX_FRAME)
            app.onFrame(id(device), value, room) { packet ->
                if (packet.isEmpty()) server?.cancelConnection(device) else send(device, packet)
            }
        }
    }

    private fun send(device: BluetoothDevice, packet: ByteArray) {
        val s = server ?: return
        if (Build.VERSION.SDK_INT >= 33) {
            s.notifyCharacteristicChanged(device, out, false, packet)
        } else @Suppress("DEPRECATION") {
            out.value = packet
            s.notifyCharacteristicChanged(device, out, false)
        }
    }

    fun start() {
        val manager = ctx.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
        val s = manager.openGattServer(ctx, callback) ?: return
        server = s
        s.addService(BluetoothGattService(SERVICE, BluetoothGattService.SERVICE_TYPE_PRIMARY).apply {
            addCharacteristic(BluetoothGattCharacteristic(TO_PAYEE, BluetoothGattCharacteristic.PROPERTY_WRITE,
                BluetoothGattCharacteristic.PERMISSION_WRITE))
            addCharacteristic(out)
        })
        adapter.bluetoothLeAdvertiser?.startAdvertising(
            AdvertiseSettings.Builder().setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_LATENCY)
                .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_LOW).setConnectable(true).build(),
            AdvertiseData.Builder().addServiceUuid(ParcelUuid(SERVICE)).setIncludeTxPowerLevel(true).build(), advertising)
    }

    fun stop() {
        runCatching { adapter.bluetoothLeAdvertiser?.stopAdvertising(advertising) }
        runCatching { server?.close() }
        server = null
    }
}

/** The payer: waits for a phone so close that it must be touching, then connects to it. */
@SuppressLint("MissingPermission")
internal class BleSeeker(private val ctx: Context, private val adapter: BluetoothAdapter,
                         private val onLink: (Reach) -> Unit, private val onGone: (Reach) -> Unit) {
    private val thread = HandlerThread("bilyon-ble").apply { start() }
    private val handler = Handler(thread.looper)
    private val close = HashMap<String, Int>()
    private var link: BleReach? = null
    private var stopped = false

    private val scan = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, r: ScanResult) {
            handler.post {
                if (link != null || stopped) return@post
                // How much signal got lost on the way says how far away it is, whatever power it was sent with.
                val sent = if (Build.VERSION.SDK_INT >= 26 && r.txPower != ScanResult.TX_POWER_NOT_PRESENT) r.txPower
                           else r.scanRecord?.txPowerLevel?.takeIf { it != Int.MIN_VALUE } ?: ASSUMED_TX
                val near = sent - r.rssi <= TOUCHING_DB
                val hits = if (near) (close[r.device.address] ?: 0) + 1 else 0
                close[r.device.address] = hits
                if (hits >= 3) connect(r.device)
            }
        }
    }

    private fun connect(device: BluetoothDevice) {
        pause()
        link = BleReach(ctx, device, handler, onReady = { onLink(it) }, onGone = {
            onGone(it)
            handler.post {
                link = null
                close.clear()
                if (!stopped) start()
            }
        }).also { it.open() }
    }

    fun start() {
        adapter.bluetoothLeScanner?.startScan(listOf(ScanFilter.Builder().setServiceUuid(ParcelUuid(SERVICE)).build()),
            ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), scan)
    }

    private fun pause() {
        runCatching { adapter.bluetoothLeScanner?.stopScan(scan) }
    }

    fun stop() {
        stopped = true
        pause()
        handler.post {
            link?.close()
            thread.quitSafely()
        }
    }

    private companion object {
        /** Lost on the way at about 10 to 15 cm. Across a table it is above 55. */
        const val TOUCHING_DB = 46
        /** iPhones don't say how strongly they send. */
        const val ASSUMED_TX = 4
    }
}

@SuppressLint("MissingPermission")
internal class BleReach(private val ctx: Context, private val device: BluetoothDevice, private val handler: Handler,
                        private val onReady: (BleReach) -> Unit, private val onGone: (BleReach) -> Unit) : Reach {
    override val medium = "ble"
    override var frameSize = 20
        private set

    private var gatt: BluetoothGatt? = null
    private val answers = LinkedBlockingQueue<ByteArray>()

    @Volatile
    private var over = false

    private fun end() {
        if (over) return
        over = true
        answers.offer(GONE)
        runCatching { gatt?.close() }
        onGone(this)
    }

    private val callback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
                g.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH)
                if (!g.requestMtu(517)) g.discoverServices()
            } else {
                end()
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, status: Int) {
            if (status == BluetoothGatt.GATT_SUCCESS) frameSize = minOf(mtu - 3, MAX_FRAME)
            g.discoverServices()
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            val answer = g.getService(SERVICE)?.getCharacteristic(TO_PAYER)
            val switch = answer?.getDescriptor(NOTIFY_SWITCH)
            if (answer == null || switch == null || !g.setCharacteristicNotification(answer, true)) return end()
            if (Build.VERSION.SDK_INT >= 33) {
                g.writeDescriptor(switch, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
            } else @Suppress("DEPRECATION") {
                switch.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                g.writeDescriptor(switch)
            }
        }

        override fun onDescriptorWrite(g: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
            if (status == BluetoothGatt.GATT_SUCCESS) onReady(this@BleReach) else end()
        }

        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray) {
            answers.offer(value)
        }

        @Deprecated("Called by Android 12 and older")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) {
            if (Build.VERSION.SDK_INT < 33) @Suppress("DEPRECATION") answers.offer(c.value)
        }
    }

    fun open() {
        gatt = device.connectGatt(ctx, false, callback, BluetoothDevice.TRANSPORT_LE, BluetoothDevice.PHY_LE_1M_MASK, handler)
        handler.postDelayed({ if (frameSize == 20 && !over && answers.isEmpty() && !connected()) close() }, 4_000)
    }

    private fun connected(): Boolean = gatt?.getService(SERVICE) != null

    override fun transceive(frame: ByteArray): ByteArray {
        val g = gatt
        val into = g?.getService(SERVICE)?.getCharacteristic(TO_PAYEE)
        if (g == null || into == null || over) throw IOException("The phones moved apart")
        answers.clear()
        val sent = if (Build.VERSION.SDK_INT >= 33) {
            g.writeCharacteristic(into, frame, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) == BluetoothStatusCodes.SUCCESS
        } else @Suppress("DEPRECATION") {
            into.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            into.value = frame
            g.writeCharacteristic(into)
        }
        if (!sent) throw IOException("Bluetooth is busy")
        val r = answers.poll(4, TimeUnit.SECONDS) ?: throw IOException("The other phone took too long")
        if (r === GONE) throw IOException("The phones moved apart")
        return r
    }

    override fun close() {
        runCatching { gatt?.disconnect() }
        handler.postDelayed({ end() }, 250) // some phones never report the disconnect
    }

    private companion object {
        val GONE = ByteArray(0)
    }
}
