# React Native, Reanimated and the camera bring their own rules. These keep what is reached by name.
-keep class com.bilyon.nativemodules.** { *; }
-keep class com.facebook.react.turbomodule.** { *; }
-keepattributes *Annotation*

# No log lines in the shipped app.
-assumenosideeffects class android.util.Log {
    public static int v(...);
    public static int d(...);
    public static int i(...);
}
