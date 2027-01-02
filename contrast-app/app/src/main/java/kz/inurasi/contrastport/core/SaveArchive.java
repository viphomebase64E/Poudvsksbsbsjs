package kz.inurasi.contrastport.core;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipOutputStream;

/**
 * Сақтау деректерін ZIP мұрағатына жинап, кері ашады.
 * Ашу кезінде жолдан шығатын («..» немесе абсолютті) жазбалар қабылданбайды.
 */
public final class SaveArchive {

    public static final String PREFIX = "contrast-save/";

    private SaveArchive() {
    }

    /** Каталогты ZIP-ке жазады. Бос каталог болса да жарамды мұрағат құрылады. */
    public static int zip(File dir, OutputStream out) throws IOException {
        if (dir == null || !dir.isDirectory()) {
            throw new IOException("сақтау бумасы жоқ");
        }
        File[] files = dir.listFiles();
        List<File> list = new ArrayList<>();
        collect(dir, list);
        int count = 0;
        try (ZipOutputStream zip = new ZipOutputStream(out)) {
            zip.putNextEntry(new ZipEntry(PREFIX + "manifest.txt"));
            zip.write(("contrast-save 1\nfiles=" + list.size() + "\n").getBytes(StandardCharsets.UTF_8));
            zip.closeEntry();
            byte[] buf = new byte[1 << 16];
            for (File f : list) {
                String rel = dir.toURI().relativize(f.toURI()).getPath();
                zip.putNextEntry(new ZipEntry(PREFIX + rel));
                try (InputStream in = new FileInputStream(f)) {
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        zip.write(buf, 0, n);
                    }
                }
                zip.closeEntry();
                count++;
            }
        }
        return count + 1;
    }

    /** ZIP-ті каталогқа қауіпсіз ашады. Қайтаратыны: жазылған файлдар саны. */
    public static int unzip(InputStream in, File dir) throws IOException {
        if (dir == null) {
            throw new IOException("бума жоқ");
        }
        if (!dir.isDirectory() && !dir.mkdirs()) {
            throw new IOException("буманы құру мүмкін болмады");
        }
        String base = dir.getCanonicalPath();
        int count = 0;
        byte[] buf = new byte[1 << 16];
        try (ZipInputStream zip = new ZipInputStream(in)) {
            ZipEntry e;
            while ((e = zip.getNextEntry()) != null) {
                String name = e.getName().replace('\\', '/');
                if (name.startsWith(PREFIX)) {
                    name = name.substring(PREFIX.length());
                }
                if (e.isDirectory() || name.isEmpty() || name.equals("manifest.txt")) {
                    zip.closeEntry();
                    continue;
                }
                if (name.startsWith("/") || name.contains("../") || name.equals("..") || name.contains(":")) {
                    throw new IOException("қауіпті жол: " + e.getName());
                }
                File out = new File(dir, name);
                String canon = out.getCanonicalPath();
                if (!canon.startsWith(base + File.separator)) {
                    throw new IOException("қауіпті жол: " + e.getName());
                }
                File parent = out.getParentFile();
                if (parent != null && !parent.isDirectory() && !parent.mkdirs()) {
                    throw new IOException("буманы құру мүмкін болмады");
                }
                try (OutputStream os = new FileOutputStream(out)) {
                    int n;
                    while ((n = zip.read(buf)) > 0) {
                        os.write(buf, 0, n);
                    }
                }
                count++;
                zip.closeEntry();
            }
        }
        return count;
    }

    private static void collect(File dir, List<File> out) {
        File[] files = dir.listFiles();
        if (files == null) {
            return;
        }
        for (File f : files) {
            if (f.isDirectory()) {
                collect(f, out);
            } else if (f.isFile()) {
                out.add(f);
            }
        }
    }
}
