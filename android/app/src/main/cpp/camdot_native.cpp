#include <jni.h>
#include <string>

extern "C" JNIEXPORT jstring JNICALL
Java_com_camdot_tools_NativeDiag_nativeVersionJni(JNIEnv *env, jclass /*clazz*/) {
    std::string version = "camdot-tools-native/0.1.0";
    return env->NewStringUTF(version.c_str());
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_camdot_tools_NativeDiag_nativeBuildInfoJni(JNIEnv *env, jclass /*clazz*/) {
    std::string info = "CamDot Android Tools (Kotlin + JNI). Desktop pairs via adb + Settings.";
    return env->NewStringUTF(info.c_str());
}