package com.bilyon.nativemodules.touch

import android.nfc.cardemulation.HostApduService
import android.os.Bundle

/** What the radios hand over to the app, and what they need back. */
internal interface Answerer {
    /** A packet arrived; call [reply] with the packet to send back (empty: something went wrong). */
    fun onFrame(link: String, frame: ByteArray, frameSize: Int, reply: (ByteArray) -> Unit)

    fun onContact(link: String, touching: Boolean)
}

/** Android starts the card service, not the app, so they meet here. Null unless the "get paid" screen is open. */
internal object TouchHub {
    @Volatile
    var answerer: Answerer? = null
}

/**
 * The phone being paid answers like a contactless card. It has its own card number (AID), which no shop terminal asks
 * for, and it only answers while the person is on the "get paid" screen with the phone unlocked.
 *
 *   SELECT F0 "BILYON1"         -> version, packet size, 90 00
 *   80 10 00 00 <n> <packet>    -> packet, 90 00
 */
class TouchCardService : HostApduService() {
    private var link: String? = null

    override fun processCommandApdu(apdu: ByteArray, extras: Bundle?): ByteArray? {
        val app = TouchHub.answerer ?: return NOT_FOUND
        if (apdu.size >= SELECT.size && apdu.copyOf(SELECT.size).contentEquals(SELECT)) {
            link?.let { app.onContact(it, false) }
            val id = "nfc-${System.nanoTime()}"
            link = id
            app.onContact(id, true)
            return byteArrayOf(VERSION, FRAME.toByte()) + OK
        }
        val id = link ?: return NOT_FOUND
        if (apdu.size < 6 || apdu[0] != CLA || apdu[1] != INS) return NOT_UNDERSTOOD
        val size = apdu[4].toInt() and 0xff
        if (apdu.size < HEADER + size) return NOT_UNDERSTOOD
        // The signature takes a few tens of milliseconds, so the answer is sent from the app's own thread.
        app.onFrame(id, apdu.copyOfRange(HEADER, HEADER + size), FRAME) { packet ->
            sendResponseApdu(if (packet.isEmpty()) FAILED else packet + OK)
        }
        return null
    }

    override fun onDeactivated(reason: Int) {
        link?.let { TouchHub.answerer?.onContact(it, false) }
        link = null
    }

    internal companion object {
        /** Every phone can carry this in one short command, header included. */
        const val FRAME = 240
        const val HEADER = 5
        const val VERSION: Byte = 1
        const val CLA = 0x80.toByte()
        const val INS: Byte = 0x10
        val OK = byteArrayOf(0x90.toByte(), 0x00)
        val SELECT = byteArrayOf(0x00, 0xA4.toByte(), 0x04, 0x00, 0x08, 0xF0.toByte()) + "BILYON1".toByteArray()
        private val NOT_FOUND = byteArrayOf(0x6A, 0x82.toByte())
        private val NOT_UNDERSTOOD = byteArrayOf(0x6D, 0x00)
        private val FAILED = byteArrayOf(0x6F, 0x00)
    }
}
