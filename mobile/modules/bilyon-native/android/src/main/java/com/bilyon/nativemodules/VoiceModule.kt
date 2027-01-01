package com.bilyon.nativemodules

import android.speech.tts.TextToSpeech
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import java.util.Locale

/** "Payment received, one hundred and twenty birr." Uses whatever speech engine the phone has, so nothing is sent
 *  anywhere and it works with no internet. Resolves false when the engine can't speak the language. */
class VoiceModule(private val ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx) {
    override fun getName() = "BilyonVoice"

    private var engine: TextToSpeech? = null
    private var ready = false

    private fun say(text: String, language: String): Boolean {
        val t = engine ?: return false
        val fits = t.setLanguage(if (language == "am") Locale("am", "ET") else Locale.ENGLISH)
        if (fits == TextToSpeech.LANG_MISSING_DATA || fits == TextToSpeech.LANG_NOT_SUPPORTED) return false
        t.setSpeechRate(0.95f)
        return t.speak(text, TextToSpeech.QUEUE_ADD, null, "bilyon-${System.nanoTime()}") == TextToSpeech.SUCCESS
    }

    @ReactMethod
    fun speak(text: String, language: String, promise: Promise) {
        if (ready) return promise.resolve(say(text, language))
        engine?.shutdown()
        engine = TextToSpeech(ctx) { status ->
            ready = status == TextToSpeech.SUCCESS
            promise.resolve(ready && say(text, language))
        }
    }

    override fun invalidate() {
        engine?.shutdown()
        engine = null
        ready = false
    }
}
