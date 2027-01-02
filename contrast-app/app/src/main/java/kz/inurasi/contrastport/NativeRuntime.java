package kz.inurasi.contrastport;

import android.view.Surface;

import kz.inurasi.contrastport.core.GameRuntime;

/**
 * Рекомпиляцияланған ойын ядросына JNI көпірі (libcontrastcore.so).
 * Кітапхана APK ішінде болады және пайдаланушының өз EBOOT.ELF файлынан
 * құрастырылған lifted кодты қамтиды (репозиторийде сақталмайды).
 */
public final class NativeRuntime implements GameRuntime {

    static native void nativeSetFsRoot(String path);
    static native int nativePrepare(String elfPath, String nidsPath);
    static native int nativeSetSurface(Surface surface, int width, int height);
    static native int nativeStart();
    static native void nativeSetPad(int buttons);
    static native String nativeStatus();
    static native int nativeRunResult();
    static native int nativeFlips();
    static native int nativeFunctionCount();
    static native void nativeSetGraphics(int fpsLimit, int renderScalePercent, boolean vsync);
    static native float nativeFps();
    static native String nativeLog();

    private boolean loaded;
    private boolean prepared;
    private String status = "native кітапхана жүктелмеді";

    private boolean ensureLoaded() {
        if (loaded) {
            return true;
        }
        try {
            System.loadLibrary("contrastcore");
            loaded = true;
            return true;
        } catch (UnsatisfiedLinkError e) {
            status = "native кітапхана жоқ: бұл APK ойын кодынсыз құрастырылған";
            return false;
        }
    }

    /** Ойын деректері (PS3_GAME/USRDIR) бар буманы native файл жүйесіне береді. */
    public void setFsRoot(String path) {
        if (ensureLoaded() && path != null && !path.isEmpty()) {
            nativeSetFsRoot(path);
        }
    }

    /** ELF файлын дайындайды (файл құрылғыда қалады). */
    public boolean prepare(String elfPath, String nidsPath) {
        if (!ensureLoaded()) {
            return false;
        }
        int rc = nativePrepare(elfPath, nidsPath == null ? "" : nidsPath);
        status = nativeStatus();
        prepared = rc == 0;
        return prepared;
    }

    public boolean setSurface(Surface surface, int width, int height) {
        if (!prepared) {
            return false;
        }
        int rc = nativeSetSurface(surface, width, height);
        status = nativeStatus();
        return rc == 0;
    }

    public boolean start() {
        if (!prepared) {
            return false;
        }
        return nativeStart() == 0;
    }

    public void setPad(int buttons) {
        if (loaded) {
            nativeSetPad(buttons);
        }
    }

    public void refreshStatus() {
        if (loaded) {
            status = nativeStatus();
        }
    }

    public int runResult() {
        return loaded ? nativeRunResult() : -1;
    }

    public int flips() {
        return loaded ? nativeFlips() : 0;
    }

    public int functionCount() {
        return loaded ? nativeFunctionCount() : 0;
    }

    /** Графика баптауларын native жаққа жібереді (FPS шектеуі, масштаб, VSync). */
    public void setGraphics(int fpsLimit, int renderScalePercent, boolean vsync) {
        if (ensureLoaded()) {
            nativeSetGraphics(fpsLimit, renderScalePercent, vsync);
        }
    }

    /** Соңғы секундтағы нақты көрсетілген кадрлар саны (native рендерер). */
    public float fps() {
        return loaded ? nativeFps() : 0f;
    }

    /** Native жадындағы лог жолдары. */
    public String nativeLogText() {
        if (!loaded) {
            return "";
        }
        String s = nativeLog();
        return s == null ? "" : s;
    }

    @Override
    public boolean isReady() {
        return prepared;
    }

    @Override
    public String statusText() {
        return status;
    }
}
