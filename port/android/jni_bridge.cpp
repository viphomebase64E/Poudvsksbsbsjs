// JNI bridge between the Android app (kz.inurasi.contrastport) and the native
// recompiled runtime. The lifted game code (lifted.cpp) is compiled into this
// library by the builder script / CI from the user's own EBOOT.ELF; it is
// never committed to the repository.
#include <jni.h>
#include <android/log.h>
#include <android/native_window_jni.h>

#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>

#include "lifted.h"
#include "VulkanRenderer.h"
#include "runtime/Runtime.h"

#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "contrastcore", __VA_ARGS__)
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "contrastcore", __VA_ARGS__)

namespace {

struct PortState {
    port::Runtime rt;
    port::NullRenderer nullRenderer;
    port::VulkanRenderer vk;
    std::string status = "дайын емес";
    std::string elfPath;
    bool prepared = false;
    bool started = false;
    bool vulkanOk = false;
    int runResult = -1;
};

PortState& state() {
    static PortState s;
    return s;
}

std::string jstr(JNIEnv* env, jstring s) {
    if (s == nullptr) return std::string();
    const char* c = env->GetStringUTFChars(s, nullptr);
    std::string out = c ? c : "";
    if (c) env->ReleaseStringUTFChars(s, c);
    return out;
}

}  // namespace

extern "C" {

JNIEXPORT void JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeSetFsRoot(JNIEnv* env, jclass, jstring path) {
    // PS3_GAME/USRDIR деректері бар буманы HLE файл жүйесіне береді.
    const std::string p = jstr(env, path);
    if (p.empty()) return;
    setenv("PS3PORT_FS_ROOT", p.c_str(), 1);
    LOGI("PS3PORT_FS_ROOT=%s", p.c_str());
}

JNIEXPORT jint JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativePrepare(JNIEnv* env, jclass, jstring elfPath,
                                                              jstring nidsPath) {
    PortState& st = state();
    st.status = "жүктелуде…";
    st.prepared = false;
    st.started = false;
    st.runResult = -1;
    st.elfPath = jstr(env, elfPath);
    std::string err;
    if (!st.rt.loadElf(st.elfPath, err)) {
        st.status = "ELF қатесі: " + err;
        LOGE("loadElf: %s", err.c_str());
        return 1;
    }
    const std::string nids = jstr(env, nidsPath);
    if (!nids.empty()) {
        int mapped = 0, skipped = 0;
        if (st.rt.loadNidTable(nids, mapped, skipped, err)) {
            char b[128];
            std::snprintf(b, sizeof b, "NID: %d сәйкестенді, %d өткізілді", mapped, skipped);
            LOGI("%s", b);
        } else {
            LOGE("nids: %s", err.c_str());
        }
    }
    port_lifted::registerFunctions(st.rt);
    st.rt.setEntry(port_lifted::kEntry);
    st.rt.setRenderer(&st.nullRenderer);
    if (!st.rt.hasEntryFunction()) {
        char b[96];
        std::snprintf(b, sizeof b, "кіру нүктесінде %llu функция жоқ",
                      static_cast<unsigned long long>(port_lifted::kEntry));
        st.status = b;
        return 2;
    }
    char b[160];
    std::snprintf(b, sizeof b, "дайын: %zu лифт функциясы, кіру 0x%llX", st.rt.functionCount(),
                  static_cast<unsigned long long>(port_lifted::kEntry));
    st.status = b;
    st.prepared = true;
    return 0;
}

JNIEXPORT jint JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeSetSurface(JNIEnv* env, jclass, jobject surface, jint width,
                                                                 jint height) {
    PortState& st = state();
    if (!st.prepared) return 1;
    if (surface == nullptr) return 2;
    ANativeWindow* window = ANativeWindow_fromSurface(env, surface);
    if (window == nullptr) {
        st.status = "терезе алынбады";
        return 3;
    }
    if (st.vk.init(window, static_cast<uint32_t>(width), static_cast<uint32_t>(height))) {
        st.vulkanOk = true;
        st.rt.setRenderer(&st.vk);
        st.status += " · Vulkan рендерер қосулы";
        ANativeWindow_release(window);
        return 0;
    }
    st.vulkanOk = false;
    st.rt.setRenderer(&st.nullRenderer);
    st.status += " · Vulkan жоқ: " + st.vk.error();
    LOGE("vulkan init: %s", st.vk.error().c_str());
    ANativeWindow_release(window);
    return 4;
}

JNIEXPORT jint JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeStart(JNIEnv*, jclass) {
    PortState& st = state();
    if (!st.prepared) return 1;
    if (st.started) return 2;
    st.started = true;
    std::thread([] {
        PortState& s = state();
        s.runResult = s.rt.run();
        char b[96];
        std::snprintf(b, sizeof b, " аяқталды (halt=%d)", s.runResult);
        s.status += b;
    }).detach();
    return 0;
}

JNIEXPORT void JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeSetPad(JNIEnv*, jclass, jint buttons) {
    state().rt.setPadButtons(static_cast<uint32_t>(buttons));
}

JNIEXPORT jstring JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeStatus(JNIEnv* env, jclass) {
    PortState& st = state();
    std::string s = st.status;
    if (st.rt.rsx().stats().packets > 0) {
        s += "\n" + st.rt.rsx().report();
    }
    return env->NewStringUTF(s.c_str());
}

JNIEXPORT jint JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeRunResult(JNIEnv*, jclass) {
    return state().runResult;
}

JNIEXPORT jint JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeFlips(JNIEnv*, jclass) {
    return state().rt.rsx().stats().flips;
}

JNIEXPORT jint JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeFunctionCount(JNIEnv*, jclass) {
    return static_cast<jint>(state().rt.functionCount());
}

JNIEXPORT void JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeSetGraphics(JNIEnv*, jclass, jint fpsLimit,
                                                              jint renderScalePercent, jboolean vsync) {
    PortState& st = state();
    st.vk.setFpsLimit(static_cast<int>(fpsLimit));
    st.vk.setScalePercent(static_cast<int>(renderScalePercent));
    st.vk.setVsync(vsync != JNI_FALSE);
    LOGI("graphics: fpsLimit=%d scale=%d%% vsync=%d", static_cast<int>(fpsLimit),
         static_cast<int>(renderScalePercent), vsync != JNI_FALSE ? 1 : 0);
}

JNIEXPORT jfloat JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeFps(JNIEnv*, jclass) {
    return static_cast<jfloat>(state().vk.fps());
}

JNIEXPORT jstring JNICALL
Java_kz_inurasi_contrastport_NativeRuntime_nativeLog(JNIEnv* env, jclass) {
    PortState& st = state();
    std::string text = st.rt.logText();
    if (text.empty()) text = st.status;
    return env->NewStringUTF(text.c_str());
}

}  // extern "C"
