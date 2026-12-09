package com.camdot.tools

/**
 * Thin JNI bridge for native helpers (future: log buffers, crypto hooks).
 * Loaded from [app/src/main/cpp](cpp).
 */
object NativeDiag {
    private val loaded: Boolean = runCatching {
        System.loadLibrary("camdot_tools_native")
        true
    }.getOrDefault(false)

    fun nativeVersion(): String {
        if (!loaded) return "camdot-tools-kotlin/0.1.0 (JNI not loaded — install NDK to build .so)"
        return runCatching { nativeVersionJni() }
            .getOrElse { "camdot-tools-kotlin/0.1.0 (JNI call failed: ${it.message})" }
    }

    fun nativeBuildInfo(): String {
        if (!loaded) return "Kotlin-only build"
        return runCatching { nativeBuildInfoJni() }.getOrElse { "Kotlin-only build" }
    }

    private external fun nativeVersionJni(): String

    private external fun nativeBuildInfoJni(): String
}