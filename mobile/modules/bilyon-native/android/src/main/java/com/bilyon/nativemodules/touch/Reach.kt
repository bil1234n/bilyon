package com.bilyon.nativemodules.touch

import android.nfc.Tag
import android.nfc.tech.IsoDep
import java.io.IOException

/** The payer's end of a link: send one packet, get one back. Blocks, so never call it on the main thread. */
internal interface Reach {
    val medium: String
    val frameSize: Int

    @Throws(IOException::class)
    fun transceive(frame: ByteArray): ByteArray

    fun close()
}

/** Reads the other phone as if it were a contactless card. */
internal class NfcReach private constructor(private val iso: IsoDep) : Reach {
    override val medium = "nfc"
    override val frameSize = TouchCardService.FRAME

    override fun transceive(frame: ByteArray): ByteArray = command(
        byteArrayOf(TouchCardService.CLA, TouchCardService.INS, 0, 0, frame.size.toByte()) + frame + byteArrayOf(0))

    private fun command(apdu: ByteArray): ByteArray {
        val r = iso.transceive(apdu)
        if (r.size < 2 || !r.copyOfRange(r.size - 2, r.size).contentEquals(TouchCardService.OK)) {
            throw IOException("The other phone refused")
        }
        return r.copyOf(r.size - 2)
    }

    override fun close() {
        runCatching { iso.close() }
    }

    companion object {
        /** Null when this isn't a phone asking to be paid with Bilyon (a bank card, a door key, somebody's passport). */
        fun open(tag: Tag): NfcReach? {
            val iso = IsoDep.get(tag) ?: return null
            return try {
                iso.connect()
                iso.timeout = 2_500 // the other phone signs before it answers
                val r = NfcReach(iso)
                val hello = r.command(TouchCardService.SELECT + byteArrayOf(0))
                if (hello.firstOrNull() == TouchCardService.VERSION) r else r.close().let { null }
            } catch (e: IOException) {
                runCatching { iso.close() }
                null
            }
        }
    }
}
