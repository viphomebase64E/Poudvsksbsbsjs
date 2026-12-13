package kz.inurasi.iceage3;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * Stage 7: backup / restore of the player's saves.
 *
 * The runtime keeps them under PS3_GAMEDATA_ROOT (cellSaveData.c:
 * {root}/dev_hdd0/home/00000001/savedata/{dirName}) and under PS3_HDD0_ROOT
 * for cellFs files; android_main.cpp points both into the app's external
 * files dir. A backup is a plain directory copy of everything worth keeping
 * into backups/&lt;timestamp&gt;/ -- no archive formats, no dependencies; the
 * hdd1 cache is skipped (the game run wipes it itself every launch).
 */
public final class Saves {
    private Saves() { }

    /** The dirs a backup keeps, relative to the external files dir. */
    private static final String[] KEEP = { "gamedata", "hdd0/home" };

    public static File backupsDir(File ext) { return new File(ext, "backups"); }

    /** Existing backup names, oldest last. */
    public static List<String> list(File ext) {
        List<String> out = new ArrayList<>();
        File[] dirs = backupsDir(ext).listFiles();
        if (dirs != null) {
            Arrays.sort(dirs);
            for (File d : dirs) if (new File(d, "gamedata").isDirectory() || new File(d, "home").isDirectory()) out.add(d.getName());
        }
        return out;
    }

    public static String last(File ext) {
        List<String> all = list(ext);
        return all.isEmpty() ? "" : all.get(all.size() - 1);
    }

    /** Copy one backup and return its name, or "" when there was nothing to keep. */
    public static String backupNow(File ext) {
        String name = new SimpleDateFormat("yyyy-MM-dd_HH-mm-ss", Locale.US).format(new Date());
        File dst = new File(backupsDir(ext), name);
        boolean any = false;
        for (String src : KEEP) {
            File from = new File(ext, src);
            // gamedata keeps its name; hdd0/home lands under home/ (already is)
            if (copyTree(from, new File(dst, src))) any = true;
        }
        if (!any) { dst.delete(); return ""; }
        prune(ext);
        return name;
    }

    /** Restore one backup (the game must not be running): target dirs are
     *  wiped first, so the restore is exact, not a merge. */
    public static boolean restore(File ext, String name) {
        if (!name.matches("[0-9_-]+")) return false;   // names are ours only
        File src = new File(backupsDir(ext), name);
        if (!src.isDirectory()) return false;
        for (String dst : KEEP) {
            File from = new File(src, dst);
            File to = new File(ext, dst);
            deleteTree(to);
            copyTree(from, to);
        }
        return true;
    }

    public static boolean deleteBackup(File ext, String name) {
        if (!name.matches("[0-9_-]+")) return false;
        return deleteTree(new File(backupsDir(ext), name));
    }

    /** Keep the ten newest backups; the player also deletes by hand. */
    private static void prune(File ext) {
        List<String> all = list(ext);
        while (all.size() > 10) deleteBackup(ext, all.get(0));
    }

    private static boolean copyTree(File from, File to) {
        if (!from.exists()) return false;
        try {
            File[] entries = from.listFiles();
            if (entries == null) return false;            // a file, not a dir
            if (!to.isDirectory() && !to.mkdirs()) return false;
            boolean any = false;
            for (File e : entries) {
                File t = new File(to, e.getName());
                if (e.isDirectory()) any |= copyTree(e, t);
                else { copyFile(e, t); any = true; }
            }
            return any;
        } catch (IOException | SecurityException ignored) {
            return false;
        }
    }

    private static void copyFile(File from, File to) throws IOException {
        try (FileInputStream in = new FileInputStream(from);
             FileOutputStream out = new FileOutputStream(to)) {
            byte[] buf = new byte[65536];
            for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
        }
        //noinspection ResultOfMethodCallIgnored
        to.setLastModified(from.lastModified());
    }

    private static boolean deleteTree(File dir) {
        File[] entries = dir.listFiles();
        if (entries != null)
            for (File e : entries) {
                if (e.isDirectory()) deleteTree(e);
                //noinspection ResultOfMethodCallIgnored
                e.delete();
            }
        return dir.delete();
    }
}
