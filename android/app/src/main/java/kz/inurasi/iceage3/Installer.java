package kz.inurasi.iceage3;

import android.content.Context;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;

/**
 * The in-place ISO installer (android/native/install_iso.cpp, libia3install.so).
 *
 * The player picks the game's ISO through SAF; nothing is copied or unpacked
 * by hand. The library reads the ISO through the content fd (the file stays
 * wherever the picker found it), extracts the disc tree into files/game/ and
 * decrypts PS3_GAME/USRDIR/EBOOT.BIN -- a SELF encrypted with the PS3
 * application key, key revision 0x0001 -- into the EBOOT.elf the runtime
 * boots. game.self is decrypted the same way when present.
 *
 * The key file is written to filesDir/keys/self_keys.txt in scetool's format.
 * Its contents are public constants from RPCS3's source (KeyVault::
 * LoadSelfAPPKeys, pinned commit b8ca6d953f734900c23f2cfbe79a36e598171553 --
 * the file's SHA-256 there is a2947ff6b681258c198552ec6344e16685e2df649018206
 * daa3f41a0a1aadbd7, the pin tools/fetch_keys.py checks). The disc's own
 * executables use revision 0x0001; the v1.7 update's game.self 0x0002.
 */
public final class Installer {
    static {
        System.loadLibrary("ia3install");
    }

    /** Progress/UI callbacks; every method is called on the main thread. */
    public interface Listener {
        void onPhase(String message);

        void onProgress(long filesDone, long filesTotal, long mbDone, long mbTotal);

        void onDone(String summary);

        void onError(String message);
    }

    private native long isoOpen(int fd);

    private native void isoClose(long handle);

    private native int isoPhase(long handle);

    private native int[] isoProgress(long handle);

    private native int isoExtract(long handle, String destPath, boolean movies);

    private native int selfDecrypt(long handle, String inIsoPath, String outElfPath, String keysPath);

    private static final String KEY_FILE_TEXT =
            "[appldr]\n"
            + "type=SELF\n"
            + "revision=0001\n"
            + "self_type=APP\n"
            + "erk=79481839C406A632BDB4AC093D73D99AE1587F24CE7E69192C1CD0010274A8AB\n"
            + "riv=6F0F25E1C8C4B7AE70DF968B04521DDA\n"
            + "[appldr]\n"
            + "type=SELF\n"
            + "revision=0002\n"
            + "self_type=APP\n"
            + "erk=4F89BE98DDD43CAD343F5BA6B1A133B0A971566F770484AAC20B5DD1DC9FA06A\n"
            + "riv=90C127A9B43BA9D8E89FE6529E25206F\n";

    /** The native error codes of install_iso.cpp, as launcher-readable text. */
    static String errorText(int rc) {
        switch (rc) {
            case 1: return "файл не распознан как ISO9660 (нет PVD в секторе 16)";
            case 2: return "экстент за пределами образа (образ битый?)";
            case 3: return "ISO обрезан (не докачан?)";
            case 4: return "повреждённая запись каталога ISO9660";
            case 5: return "слишком большая или глубокая структура каталогов";
            case 6: return "ошибка записи (закончилось место?)";
            case 7: return "EBOOT.BIN не SELF (нет магии SCE)";
            case 8: return "не 64-битный PPU SELF";
            case 9: return "SELF-заголовок обрезан";
            case 10: return "metadata info не расшифровался (неверный ключ)";
            case 11: return "битые метаданные SELF";
            case 12: return "в ключах нет записи для этой ревизии/типа";
            case 13: return "расшифрованный ELF не похож на код (неверный ключ?)";
            case 14: return "файл уже расшифрован";
            case 15: return "файл ключей не читается";
            case 16: return "сегмент SELF не распаковался (неверный ключ?)";
            default: return "неизвестная ошибка (" + rc + ")";
        }
    }

    /**
     * Runs the whole install on a background thread; callbacks on the main
     * thread. Safe to call from any thread. The ISO is opened through SAF and
     * read in place -- the picked file is never copied or moved first.
     */
    public static void installFromIso(Context ctx, Uri iso, Listener listener) {
        Handler main = new Handler(Looper.getMainLooper());
        Thread worker = new Thread(() -> {
            String err = null;
            String summary = null;
            ParcelFileDescriptor pfd = null;
            long handle = 0;
            Thread poller = null;
            final boolean[] finished = {false};
            try {
                pfd = ctx.getContentResolver().openFileDescriptor(iso, "r");
                if (pfd == null) throw new IllegalStateException("SAF не дал дескриптор файла");
                Installer inst = new Installer();
                handle = inst.isoOpen(pfd.getFd());
                int phase = handle == 0 ? -1 : inst.isoPhase(handle);
                if (handle == 0 || phase < 0) {
                    err = "выбранный файл не похож на ISO9660-образ"
                            + (phase < 0 ? ": " + errorText(-phase) : "");
                    return;
                }
                final long h = handle;
                final Installer inst2 = inst;
                File keys = writeKeyFile(ctx);
                File ext = ctx.getExternalFilesDir(null);
                if (ext == null) {
                    err = "внешнее хранилище недоступно";
                    return;
                }
                File dest = new File(ext, "game");

                poller = new Thread(() -> {
                    Handler m = new Handler(Looper.getMainLooper());
                    while (!finished[0]) {
                        int[] p = inst2.isoProgress(h);
                        int ph = inst2.isoPhase(h);
                        m.post(() -> {
                            if (ph == 1) listener.onPhase("Сканирую ISO…");
                            else if (ph == 2) listener.onPhase("Извлекаю файлы…");
                            listener.onProgress(p[0] & 0xffffffffL, p[1] & 0xffffffffL,
                                    p[2] & 0xffffffffL, p[3] & 0xffffffffL);
                        });
                        try {
                            Thread.sleep(250);
                        } catch (InterruptedException ie) {
                            return;
                        }
                    }
                }, "ia3-install-progress");
                poller.start();

                main.post(() -> listener.onPhase("Сканирую ISO…"));
                int rc = inst2.isoExtract(h, dest.getAbsolutePath(), false);
                if (rc != 0) {
                    err = "извлечение не удалось: " + errorText(rc);
                    return;
                }
                main.post(() -> listener.onPhase("Расшифровываю EBOOT.BIN…"));
                String usrdir = dest.getAbsolutePath() + "/PS3_GAME/USRDIR";
                rc = inst2.selfDecrypt(h, "PS3_GAME/USRDIR/EBOOT.BIN",
                        usrdir + "/EBOOT.elf", keys.getAbsolutePath());
                if (rc != 0) {
                    err = "EBOOT.BIN -> EBOOT.elf: " + errorText(rc);
                    return;
                }
                // game.self -> game.elf: the same key revision; the runtime
                // reads the decrypted ELF. Optional -- not every build has it.
                int rc2 = inst2.selfDecrypt(h, "PS3_GAME/USRDIR/game.self",
                        usrdir + "/game.elf", keys.getAbsolutePath());
                summary = "Готово: game/PS3_GAME/ извлечена, EBOOT.elf расшифрован"
                        + (rc2 == 0 ? ", game.elf расшифрован" : " (game.self: "
                        + (rc2 == 2 || rc2 == 14 ? "нет в этом образе" : errorText(rc2)) + ")");
            } catch (Throwable t) {
                err = t.getMessage() == null ? t.toString() : t.getMessage();
            } finally {
                // stop the poller BEFORE freeing the native handle: it reads
                // the same Iso struct the extract/decrypt writes
                finished[0] = true;
                if (poller != null) {
                    try {
                        poller.join(1000);
                    } catch (InterruptedException ignored) {
                    }
                }
                if (handle != 0) new Installer().isoClose(handle);
                try {
                    if (pfd != null) pfd.close();
                } catch (Exception ignored) {
                }
            }
            final String e = err;
            final String s = summary;
            main.post(() -> {
                if (e != null) listener.onError(e);
                else listener.onDone(s);
            });
        }, "ia3-install");
        worker.start();
    }

    /** The scetool-format key file the native decryptor reads (mode 600). */
    private static File writeKeyFile(Context ctx) throws Exception {
        File dir = new File(ctx.getFilesDir(), "keys");
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IllegalStateException("нет filesDir/keys");
        File f = new File(dir, "self_keys.txt");
        byte[] want = KEY_FILE_TEXT.getBytes(StandardCharsets.US_ASCII);
        byte[] have = new byte[want.length + 1];
        int n = -1;
        try (FileInputStream in = new FileInputStream(f)) {
            n = in.read(have);
        } catch (Exception ignored) {
        }
        if (n != want.length || !java.util.Arrays.equals(java.util.Arrays.copyOf(have, n), want)) {
            try (FileOutputStream out = new FileOutputStream(f)) {
                out.write(want);
            }
            try {
                android.system.Os.chmod(f.getAbsolutePath(), 0600);
            } catch (Exception ignored) {
            }
        }
        return f;
    }
}
