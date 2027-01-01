package com.bilyon.nativemodules

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Small secrets (session token, offline money) encrypted with AES-256-GCM under a Keystore key. The entry's own name is
 * authenticated with it, so values can't be swapped around in the file. Something that no longer decrypts (restored
 * from another phone, or edited) reads as missing.
 */
class VaultModule(ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx) {
    override fun getName() = "BilyonVault"

    private val file = ctx.getSharedPreferences("bilyon.vault", 0)

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return ks.getKey(NAME, null) as? SecretKey
            ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
                init(KeyGenParameterSpec.Builder(NAME, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256).build())
                generateKey()
            }
    }

    @Synchronized
    private fun seal(name: String, value: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(Cipher.ENCRYPT_MODE, key())
            updateAAD(name.toByteArray())
        }
        val body = c.doFinal(value.toByteArray())
        return b64u(byteArrayOf(c.iv.size.toByte()) + c.iv + body)
    }

    @Synchronized
    private fun open(name: String, sealed: String): String {
        val raw = fromB64u(sealed)
        val n = raw[0].toInt()
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 1, n))
            updateAAD(name.toByteArray())
        }
        return String(c.doFinal(raw, 1 + n, raw.size - 1 - n))
    }

    @ReactMethod
    fun getItem(name: String, promise: Promise) {
        val sealed = file.getString(name, null) ?: return promise.resolve(null)
        try {
            promise.resolve(open(name, sealed))
        } catch (e: Exception) {
            file.edit().remove(name).apply()
            promise.resolve(null)
        }
    }

    /** `commit`, not `apply`: money that has been signed away must be on disk before the other phone sees it. */
    @ReactMethod
    fun setItem(name: String, value: String, promise: Promise) {
        try {
            if (file.edit().putString(name, seal(name, value)).commit()) promise.resolve(true)
            else promise.reject("VAULT_ERROR", "The phone's storage is full")
        } catch (e: Exception) {
            promise.reject("VAULT_ERROR", e)
        }
    }

    @ReactMethod
    fun removeItem(name: String, promise: Promise) {
        promise.resolve(file.edit().remove(name).commit())
    }

    private companion object {
        const val NAME = "app.bilyon.vault.v1"
    }
}
