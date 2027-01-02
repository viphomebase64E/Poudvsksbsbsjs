package kz.inurasi.contrastport;

import android.content.Context;

import java.io.File;

import kz.inurasi.contrastport.core.GraphicsSettings;
import kz.inurasi.contrastport.core.LogBuffer;
import kz.inurasi.contrastport.core.PadConfig;

/** Қолданбаның ортақ сақтауы: баптаулар, раскладка, лог, сақтау бумасы. */
public final class PortPrefs {

    public static final String PREFS = "contrast_port";
    public static final String KEY_LAYOUT = "pad_layout";
    public static final String KEY_GFX = "gfx_settings";
    public static final String KEY_LICENSE = "license_key";
    public static final String TAG = "ContrastPort";

    /** Қолданба логы (соңғы 800 жол). */
    public static final LogBuffer LOG = new LogBuffer(800);

    private PortPrefs() {
    }

    public static PadConfig loadPad(Context c) {
        return PadConfig.parse(c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY_LAYOUT, ""));
    }

    public static void savePad(Context c, PadConfig cfg) {
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_LAYOUT, cfg.serialize()).apply();
    }

    public static GraphicsSettings loadGfx(Context c) {
        return GraphicsSettings.parse(c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY_GFX, ""));
    }

    public static void saveGfx(Context c, GraphicsSettings g) {
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_GFX, g.serialize()).apply();
    }

    /** 16 байттық лицензия кілтінің hex жолы (NPDRM үшін). Бос болса — кілт жоқ. */
    public static String loadLicense(Context c) {
        String s = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY_LICENSE, "");
        return s == null ? "" : s.trim();
    }

    public static void saveLicense(Context c, String hex) {
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_LICENSE, hex == null ? "" : hex.trim()).apply();
    }

    /** Ойын сақтаулары сақталатын бума (құрылғыда, қолданбаның жеке бумасында). */
    public static File saveDir(Context c) {
        File dir = new File(c.getFilesDir(), "saves");
        if (!dir.isDirectory()) {
            // noinspection ResultOfMethodCallIgnored
            dir.mkdirs();
        }
        return dir;
    }

    public static int countFiles(File dir) {
        int n = 0;
        File[] files = dir.listFiles();
        if (files == null) {
            return 0;
        }
        for (File f : files) {
            n += f.isDirectory() ? countFiles(f) : 1;
        }
        return n;
    }
}
