package com.bilyon.nativemodules

import com.bilyon.nativemodules.touch.TouchModule
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.uimanager.ViewManager

class BilyonNativePackage : ReactPackage {
    override fun createNativeModules(ctx: ReactApplicationContext): List<NativeModule> = listOf(SecureKeyModule(ctx),
        CurveModule(ctx), VaultModule(ctx), GuardModule(ctx), TouchModule(ctx), MotionModule(ctx), VoiceModule(ctx),
        PlaceModule(ctx))

    override fun createViewManagers(ctx: ReactApplicationContext): List<ViewManager<*, *>> = emptyList()
}
