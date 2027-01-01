package com.bilyon.nativemodules

import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.UiThreadUtil
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.KeyGenerator
import javax.crypto.Mac
import javax.crypto.SecretKey

/**
 * P-256 keys that are made in the phone's security hardware and can't be copied out of it.
 *
 * Two kinds. A plain key only proves "this is the same phone" and signs silently. A user key (userAuth) is tied to a
 * BiometricPrompt CryptoObject, so the hardware itself refuses to sign without a fresh fingerprint or face match, and
 * enrolling a new finger destroys it. On a phone with no fingerprint or face set up a user key can't exist; it is made
 * as a plain key, remembered as "soft", and the app has to check the Bilyon PIN first.
 *
 * Error codes the app knows: USER_VERIFICATION_FAILED (cancelled or not recognised), BIO_INVALID (fingerprints on the
 * phone changed), NO_BIOMETRICS (nothing enrolled).
 */
class SecureKeyModule(private val ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx) {
    override fun getName() = "BilyonSecureKey"

    private class Armed(val signature: Signature, val until: Long)

    private val armed = ConcurrentHashMap<String, Armed>()
    private val main = Handler(Looper.getMainLooper())
    private val notes by lazy { ctx.getSharedPreferences("bilyon.keys", 0) }

    private fun full(alias: String) = "app.bilyon.key.$alias"
    private fun keystore() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private fun biometricsReady() =
        BiometricManager.from(ctx).canAuthenticate(BIOMETRIC_STRONG) == BiometricManager.BIOMETRIC_SUCCESS

    private fun point(pub: ECPublicKey): String =
        b64u(byteArrayOf(0x04) + CurveModule.fixed(pub.w.affineX) + CurveModule.fixed(pub.w.affineY))

    private fun publicKey(name: String): String? =
        (keystore().getCertificate(name)?.publicKey as? ECPublicKey)?.let(::point)

    /** The fingerprint key goes into the separate security chip when there is one. The others stay in the trusted zone
     *  of the main processor, which is just as uncopyable and several times faster: two of them have to sign while the
     *  phones are touching. */
    private fun wantsStrongBox(alias: String) = alias.startsWith("bio.") && Build.VERSION.SDK_INT >= 28 &&
        ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_STRONGBOX_KEYSTORE)

    private fun generate(name: String, perUse: Boolean, strongBox: Boolean) {
        fun spec(chip: Boolean) = KeyGenParameterSpec.Builder(name, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .apply {
                if (perUse) {
                    setUserAuthenticationRequired(true)
                    setInvalidatedByBiometricEnrollment(true)
                    if (Build.VERSION.SDK_INT >= 30) {
                        setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
                    }
                }
                if (chip && Build.VERSION.SDK_INT >= 28) setIsStrongBoxBacked(true)
            }.build()

        fun make(chip: Boolean) {
            KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore").run {
                initialize(spec(chip))
                generateKeyPair()
            }
        }
        try {
            make(strongBox)
        } catch (e: Exception) {
            if (!strongBox) throw e
            make(false) // some chips announce themselves and then refuse; the trusted zone always works
        }
    }

    private fun info(name: String): KeyInfo? {
        val key = keystore().getKey(name, null) as? PrivateKey ?: return null
        return KeyFactory.getInstance(key.algorithm, "AndroidKeyStore").getKeySpec(key, KeyInfo::class.java)
    }

    private fun level(name: String): String {
        val i = info(name) ?: return "software"
        if (Build.VERSION.SDK_INT >= 31) {
            return when (i.securityLevel) {
                KeyProperties.SECURITY_LEVEL_STRONGBOX -> "strongbox"
                KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT, KeyProperties.SECURITY_LEVEL_UNKNOWN_SECURE -> "tee"
                else -> "software"
            }
        }
        @Suppress("DEPRECATION")
        return if (i.isInsideSecureHardware) "tee" else "software"
    }

    @ReactMethod
    fun isHardwareBacked(promise: Promise) {
        try {
            val probe = full("__probe")
            if (!keystore().containsAlias(probe)) generate(probe, perUse = false, strongBox = false)
            promise.resolve(level(probe) != "software")
        } catch (e: Exception) {
            promise.reject("KEY_ERROR", e)
        }
    }

    @ReactMethod
    fun keyLevel(alias: String, promise: Promise) {
        try {
            promise.resolve(level(full(alias)))
        } catch (e: Exception) {
            promise.reject("KEY_ERROR", e)
        }
    }

    @ReactMethod
    fun generateKey(alias: String, userAuth: Boolean, promise: Promise) {
        try {
            val name = full(alias)
            if (!keystore().containsAlias(name)) {
                val perUse = userAuth && biometricsReady()
                generate(name, perUse, wantsStrongBox(alias))
                notes.edit().putBoolean("soft.$alias", userAuth && !perUse).apply()
            }
            promise.resolve(publicKey(name))
        } catch (e: Exception) {
            promise.reject("KEY_ERROR", e)
        }
    }

    @ReactMethod
    fun getPublicKey(alias: String, promise: Promise) {
        try {
            promise.resolve(publicKey(full(alias)))
        } catch (e: Exception) {
            promise.reject("KEY_ERROR", e)
        }
    }

    /** A signature that is ready to go, or null after telling the caller why not. */
    private fun begin(alias: String, promise: Promise): Signature? = try {
        val key = keystore().getKey(full(alias), null) as? PrivateKey
        if (key == null) {
            promise.reject("KEY_ERROR", "This phone has no such key")
            null
        } else {
            Signature.getInstance("SHA256withECDSA").apply { initSign(key) }
        }
    } catch (e: KeyPermanentlyInvalidatedException) {
        keystore().deleteEntry(full(alias))
        promise.reject("BIO_INVALID", "The fingerprints or face on this phone changed")
        null
    } catch (e: Exception) {
        promise.reject("KEY_ERROR", e)
        null
    }

    private fun finish(s: Signature, messageB64u: String, promise: Promise) {
        try {
            s.update(fromB64u(messageB64u))
            promise.resolve(b64u(s.sign()))
        } catch (e: Exception) {
            promise.reject("KEY_ERROR", e)
        }
    }

    private fun prompt(reason: String, bound: Signature?, promise: Promise, then: (Signature?) -> Unit) {
        val activity = ctx.currentActivity as? FragmentActivity
            ?: return promise.reject("KEY_ERROR", "Open Bilyon first")
        UiThreadUtil.runOnUiThread {
            val done = object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    then(result.cryptoObject?.signature)
                }

                override fun onAuthenticationError(code: Int, message: CharSequence) {
                    promise.reject("USER_VERIFICATION_FAILED", message.toString())
                }
            }
            val sheet = BiometricPrompt.PromptInfo.Builder().setTitle(reason).setNegativeButtonText("Cancel")
                .setAllowedAuthenticators(BIOMETRIC_STRONG).setConfirmationRequired(false).build()
            val p = BiometricPrompt(activity, ContextCompat.getMainExecutor(ctx), done)
            if (bound != null) p.authenticate(sheet, BiometricPrompt.CryptoObject(bound)) else p.authenticate(sheet)
        }
    }

    private fun isSoft(alias: String) = notes.getBoolean("soft.$alias", false)
    private fun isPerUse(alias: String) = info(full(alias))?.isUserAuthenticationRequired == true

    /** ECDSA-SHA256, DER. Asks for a match when the key needs one. A "soft" user key signs silently on a phone that
     *  still has no biometrics; the app has checked the PIN by then. */
    @ReactMethod
    fun sign(alias: String, messageB64u: String, reason: String, promise: Promise) {
        val s = begin(alias, promise) ?: return
        when {
            isPerUse(alias) -> prompt(reason, s, promise) { finish(it ?: s, messageB64u, promise) }
            isSoft(alias) && biometricsReady() -> prompt(reason, null, promise) { finish(s, messageB64u, promise) }
            else -> finish(s, messageB64u, promise)
        }
    }

    /** Ask now, sign later: the match unlocks exactly one signature, and only for a minute. */
    @ReactMethod
    fun authorize(alias: String, reason: String, promise: Promise) {
        val perUse = isPerUse(alias)
        if (!perUse && !biometricsReady()) {
            return promise.reject("NO_BIOMETRICS", "No fingerprint or face is set up on this phone")
        }
        val s = begin(alias, promise) ?: return
        prompt(reason, if (perUse) s else null, promise) { unlocked ->
            val handle = UUID.randomUUID().toString()
            armed[handle] = Armed(unlocked ?: s, SystemClock.elapsedRealtime() + ARMED_MS)
            main.postDelayed({ armed.remove(handle) }, ARMED_MS)
            promise.resolve(handle)
        }
    }

    @ReactMethod
    fun signAuthorized(handle: String, messageB64u: String, promise: Promise) {
        val a = armed.remove(handle)
        if (a == null || SystemClock.elapsedRealtime() > a.until) {
            return promise.reject("USER_VERIFICATION_FAILED", "Confirm again")
        }
        finish(a.signature, messageB64u, promise)
    }

    @ReactMethod
    fun discardAuthorized(handle: String, promise: Promise) {
        promise.resolve(armed.remove(handle) != null)
    }

    /** HMAC-SHA256 with a key that never leaves the hardware: what makes an offline PIN check impossible to run
     *  anywhere but on this phone. */
    @ReactMethod
    fun mac(alias: String, messageB64u: String, promise: Promise) {
        try {
            val name = full("mac.$alias")
            val key = keystore().getKey(name, null) as? SecretKey
                ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_HMAC_SHA256, "AndroidKeyStore").run {
                    init(KeyGenParameterSpec.Builder(name, KeyProperties.PURPOSE_SIGN).build())
                    generateKey()
                }
            promise.resolve(b64u(Mac.getInstance("HmacSHA256").apply { init(key) }.doFinal(fromB64u(messageB64u))))
        } catch (e: Exception) {
            promise.reject("KEY_ERROR", e)
        }
    }

    @ReactMethod
    fun deleteKey(alias: String, promise: Promise) {
        try {
            keystore().run {
                deleteEntry(full(alias))
                deleteEntry(full("mac.$alias"))
            }
            notes.edit().remove("soft.$alias").apply()
            promise.resolve(true)
        } catch (e: Exception) {
            promise.resolve(false)
        }
    }

    private companion object {
        const val ARMED_MS = 60_000L
    }
}
