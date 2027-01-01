package com.bilyon.nativemodules

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.WritableArray
import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.X509EncodedKeySpec
import javax.crypto.KeyAgreement

/**
 * P-256 and random numbers from the phone's own crypto library. The calls are synchronous on purpose: each takes well
 * under a millisecond, against a few hundred in JavaScript on a cheap phone, and two phones held together can't wait.
 * Nothing here touches the user's keys; those stay in SecureKeyModule.
 */
class CurveModule(ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx) {
    override fun getName() = "BilyonCurve"

    private val random = SecureRandom()

    /** Throwaway private keys, one per touch. The oldest go when the other phone never answered. */
    private val open = object : LinkedHashMap<String, PrivateKey>() {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, PrivateKey>?) = size > 16
    }
    private var count = 0

    @ReactMethod(isBlockingSynchronousMethod = true)
    fun verify(publicKey: String, message: String, signature: String): Boolean = try {
        Signature.getInstance("SHA256withECDSA").run {
            initVerify(point(fromB64u(publicKey)))
            update(fromB64u(message))
            verify(der(fromB64u(signature)))
        }
    } catch (e: Exception) {
        false
    }

    @ReactMethod(isBlockingSynchronousMethod = true)
    fun openExchange(): String = synchronized(open) {
        val pair = KeyPairGenerator.getInstance("EC").run {
            initialize(ECGenParameterSpec("secp256r1"), random)
            generateKeyPair()
        }
        val id = (++count).toString()
        open[id] = pair.private
        val w = (pair.public as ECPublicKey).w
        "$id.${b64u(byteArrayOf(4) + fixed(w.affineX) + fixed(w.affineY))}"
    }

    @ReactMethod(isBlockingSynchronousMethod = true)
    fun agree(id: String, theirs: String): String? = try {
        val mine = synchronized(open) { open.remove(id) }
        KeyAgreement.getInstance("ECDH").run {
            init(mine)
            doPhase(point(fromB64u(theirs)), true) // refuses a point that isn't on the curve
            b64u(generateSecret())
        }
    } catch (e: Exception) {
        null
    }

    @ReactMethod(isBlockingSynchronousMethod = true)
    fun random(n: Double): WritableArray {
        val bytes = ByteArray(n.toInt()).also(random::nextBytes)
        return Arguments.createArray().apply { bytes.forEach { pushInt(it.toInt() and 0xff) } }
    }

    internal companion object {
        /** What comes before the 65 bytes of a P-256 point in the standard key format (SubjectPublicKeyInfo). */
        private val PREFIX = fromHex("3059301306072a8648ce3d020106082a8648ce3d030107034200")

        private fun fromHex(s: String) = ByteArray(s.length / 2) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }

        fun point(raw: ByteArray): PublicKey {
            require(raw.size == 65 && raw[0].toInt() == 4) { "Not a P-256 point" }
            return KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(PREFIX + raw))
        }

        fun fixed(i: BigInteger): ByteArray {
            val b = i.toByteArray()
            return if (b.size >= 32) b.copyOfRange(b.size - 32, b.size) else ByteArray(32 - b.size) + b
        }

        /** r||s, as it travels, to the DER form Java wants. */
        fun der(raw: ByteArray): ByteArray {
            require(raw.size == 64) { "Not a signature" }
            fun int(b: ByteArray) = BigInteger(1, b).toByteArray().let { byteArrayOf(2, it.size.toByte()) + it }
            val body = int(raw.copyOfRange(0, 32)) + int(raw.copyOfRange(32, 64))
            return byteArrayOf(0x30, body.size.toByte()) + body
        }
    }
}
