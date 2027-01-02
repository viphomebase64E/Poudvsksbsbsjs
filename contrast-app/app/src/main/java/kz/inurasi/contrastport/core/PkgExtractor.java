package kz.inurasi.contrastport.core;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

import javax.crypto.Cipher;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * PS3 retail (finalized) PKG файлының деректер аймағын ашып, ішіндегі жай
 * файлдарды бумаға шығарады.
 *
 * Тек сыртқы қабат ашылады: AES-128-CTR, кілт — PS3 платформасының PKG кілті,
 * IV — тақырыптағы pkg_data_riv (0x70). NPDRM қорғалған жазбалар
 * (EBOOT.BIN, EDAT) шифрлы күйінде қалады және шығарылмайды.
 */
public final class PkgExtractor {

    public static final int ITEM_SIZE = 0x20;
    public static final int TYPE_NPDRM_SELF = 0x01;
    public static final int TYPE_NPDRM_EDAT = 0x02;
    public static final int TYPE_FILE = 0x03;
    public static final int TYPE_DIR = 0x04;

    private static final byte[] PS3_PKG_KEY = {
            0x2E, 0x7B, 0x71, (byte) 0xD7, (byte) 0xC9, (byte) 0xC9, (byte) 0xA1, 0x4E,
            (byte) 0xA3, 0x22, 0x1F, 0x18, (byte) 0x88, 0x28, (byte) 0xB8, (byte) 0xF8,
    };
    private static final int MAX_ITEMS = 1_000_000;
    private static final int MAX_NAME = 4096;

    /** Әр файл алдында шақырылады. false қайтарса, шығару тоқтайды. */
    public interface Progress {
        boolean onProgress(String name, int filesDone, int filesTotal, long bytesDone, long bytesTotal);
    }

    public static final class Result {
        public final int files;
        public final int skipped;
        public final int dirs;
        public final int encrypted;
        public final long bytes;
        public final boolean cancelled;

        Result(int files, int skipped, int dirs, int encrypted, long bytes, boolean cancelled) {
            this.files = files;
            this.skipped = skipped;
            this.dirs = dirs;
            this.encrypted = encrypted;
            this.bytes = bytes;
            this.cancelled = cancelled;
        }
    }

    private static final class Entry {
        String path;
        int type;
        long offset;
        long size;
    }

    private PkgExtractor() {
    }

    /**
     * PKG ішіндегі жай файлдарды outDir бумасына шығарады. Бар және өлшемі
     * дұрыс файлдар қайта жазылмайды.
     */
    public static Result extract(FileChannel in, PkgHeader header, File outDir, Progress progress)
            throws IOException {
        return extract(in, header, outDir, progress, (byte[][]) null);
    }

    public static Result extract(FileChannel in, PkgHeader header, File outDir, Progress progress, byte[] klicensee)
            throws IOException {
        return extract(in, header, outDir, progress,
                klicensee == null ? (byte[][]) null : new byte[][]{klicensee});
    }

    public static Result extract(FileChannel in, PkgHeader header, File outDir, Progress progress, byte[][] klicensees)
            throws IOException {
        if (in == null || header == null || outDir == null) {
            throw new IOException("PKG деректері жоқ");
        }
        if (!header.isPs3()) {
            throw new IOException("Бұл PS3 PKG емес (тип " + header.pkgType + ")");
        }
        if (!header.isFinalized()) {
            throw new IOException("Тек retail (finalized) PKG қолдауы бар");
        }
        long count = header.itemCount;
        if (count <= 0 || count > MAX_ITEMS) {
            throw new IOException("PKG жазба саны дұрыс емес: " + count);
        }
        long dataOffset = header.dataOffset;
        long dataSize = header.dataSize;
        long fileSize = in.size();
        if (dataOffset < 0 || dataSize <= 0 || dataOffset + dataSize > fileSize) {
            throw new IOException("PKG деректер аймағы файлға сыймайды");
        }
        if (count * ITEM_SIZE > dataSize) {
            throw new IOException("PKG кестесі деректер аймағына сыймайды");
        }
        if (!outDir.exists() && !outDir.mkdirs()) {
            throw new IOException("Бума құру мүмкін болмады: " + outDir);
        }
        String rootCanon = outDir.getCanonicalPath();

        byte[] table = readDecrypted(in, header, 0, (int) (count * ITEM_SIZE));
        List<Entry> entries = new ArrayList<>();
        long totalBytes = 0;
        int totalFiles = 0;
        for (int i = 0; i < count; i++) {
            int off = i * ITEM_SIZE;
            long nameOff = u32(table, off);
            long nameLen = u32(table, off + 4);
            long entryOff = u64(table, off + 8);
            long entrySize = u64(table, off + 16);
            int type = (int) (u32(table, off + 24) & 0xFF);
            if (nameLen <= 0 || nameLen > MAX_NAME || nameOff + nameLen > dataSize) {
                continue;
            }
            if (entryOff < 0 || entrySize < 0 || entryOff + entrySize > dataSize) {
                continue;
            }
            if (type == TYPE_FILE && (entryOff < 0 || entrySize > dataSize)) {
                continue;
            }
            String name = new String(readDecrypted(in, header, nameOff, (int) nameLen),
                    StandardCharsets.UTF_8);
            int nul = name.indexOf('\0');
            if (nul >= 0) {
                name = name.substring(0, nul);
            }
            List<String> parts = safeParts(name);
            if (parts == null || parts.isEmpty()) {
                continue;
            }
            Entry e = new Entry();
            e.path = join(parts);
            e.type = type;
            e.offset = entryOff;
            e.size = entrySize;
            entries.add(e);
            boolean isEdat = (type == TYPE_NPDRM_EDAT) && hasKlicensee(klicensees);
            if (type == TYPE_FILE || isEdat) {
                totalFiles++;
                totalBytes += entrySize;
            }
        }

        int files = 0;
        int skipped = 0;
        int dirs = 0;
        int encrypted = 0;
        long bytes = 0;
        boolean cancelled = false;
        byte[] buffer = new byte[1 << 20];
        long pos = 0;

        for (Entry e : entries) {
            if (cancelled) {
                break;
            }
            File target = new File(outDir, e.path);
            String canon = target.getCanonicalPath();
            if (!canon.startsWith(rootCanon + File.separator)) {
                continue;
            }
            if (e.type == TYPE_DIR) {
                if (!target.exists() && !target.mkdirs()) {
                    throw new IOException("Бума құру мүмкін болмады: " + target);
                }
                dirs++;
                continue;
            }
            if (e.type == TYPE_NPDRM_EDAT && hasKlicensee(klicensees)) {
                // EDAT жазбасын дешифрлап, жай файл ретінде жазамыз.
                File parent = target.getParentFile();
                if (parent != null && !parent.exists() && !parent.mkdirs()) {
                    throw new IOException("Бума құру мүмкін болмады: " + parent);
                }
                if (target.isFile() && target.length() > 0) {
                    // Қайта шығармау: бар файлды өткіземіз.
                    skipped++;
                    files++;
                    bytes += target.length();
                    pos += target.length();
                    if (progress != null) {
                        progress.onProgress(e.path, files, totalFiles, bytes, totalBytes);
                    }
                    continue;
                }
                File tmp = new File(parent, target.getName() + ".part");
                File outerTmp = new File(parent, target.getName() + ".outer");
                boolean keep = false;
                try {
                    try {
                        decryptOuterEntryToFile(in, header, e, outerTmp);
                        EdatDecryptor.decryptToFile(outerTmp, tmp, klicensees);
                        outerTmp.delete();
                        if (cancelled) {
                            break;
                        }
                        if (!tmp.renameTo(target)) {
                            throw new IOException("Файлды сақтау мүмкін болмады: " + target);
                        }
                        keep = true;
                        files++;
                        long plainLen = target.length();
                        bytes += plainLen;
                        pos += plainLen;
                        if (progress != null) {
                            progress.onProgress(e.path, files, totalFiles, bytes, totalBytes);
                        }
                    } catch (IOException ex) {
                        // EDAT дешифрлау сәтсіз: жазбаны өткіземіз (қорғалған күйде қалады).
                        encrypted++;
                    }
                } finally {
                    if (!keep) {
                        //noinspection ResultOfMethodCallIgnored
                        tmp.delete();
                    }
                    //noinspection ResultOfMethodCallIgnored
                    outerTmp.delete();
                }
                continue;
            }
            if (e.type != TYPE_FILE) {
                // NPDRM SELF және басқа қорғалған жазбалар: шифрлы күйінде қалады.
                encrypted++;
                continue;
            }
            File parent = target.getParentFile();
            if (parent != null && !parent.exists() && !parent.mkdirs()) {
                throw new IOException("Бума құру мүмкін болмады: " + parent);
            }
            if (target.isFile() && target.length() == e.size) {
                skipped++;
                files++;
                bytes += e.size;
                pos += e.size;
                if (progress != null) {
                    progress.onProgress(e.path, files, totalFiles, bytes, totalBytes);
                }
                continue;
            }
            File tmp = new File(parent, target.getName() + ".part");
            boolean keep = false;
            try {
                try (OutputStream out = new FileOutputStream(tmp)) {
                    long aligned = e.offset & ~15L;
                    int skip = (int) (e.offset - aligned);
                    Cipher cipher = newCtrCipher(header, aligned / 16);
                    if (skip > 0) {
                        cipher.update(new byte[skip]);
                    }
                    long readPos = dataOffset + e.offset;
                    long remaining = e.size;
                    while (remaining > 0) {
                        int want = (int) Math.min(buffer.length, remaining);
                        ByteBuffer bb = ByteBuffer.wrap(buffer, 0, want);
                        readFully(in, bb, readPos);
                        readPos += want;
                        byte[] plain = cipher.update(buffer, 0, want);
                        if (plain != null) {
                            out.write(plain, 0, plain.length);
                        }
                        remaining -= want;
                        bytes += want;
                        pos += want;
                        if (progress != null
                                && !progress.onProgress(e.path, files, totalFiles, bytes, totalBytes)) {
                            cancelled = true;
                            break;
                        }
                    }
                }
                if (cancelled) {
                    break;
                }
                if (!tmp.renameTo(target)) {
                    throw new IOException("Файлды сақтау мүмкін болмады: " + target);
                }
                keep = true;
                files++;
            } finally {
                if (!keep) {
                    //noinspection ResultOfMethodCallIgnored
                    tmp.delete();
                }
            }
        }
        return new Result(files, skipped, dirs, encrypted, bytes, cancelled);
    }

    /** PKG сыртқы қабатынан жазбаның шифрсыз байттарын оқиды. */
    private static byte[] decryptOuterEntry(FileChannel in, PkgHeader header, Entry e) throws IOException {
        long dataOffset = header.dataOffset;
        long aligned = e.offset & ~15L;
        int skip = (int) (e.offset - aligned);
        Cipher cipher = newCtrCipher(header, aligned / 16);
        if (skip > 0) {
            cipher.update(new byte[skip]);
        }
        java.io.ByteArrayOutputStream baos = new java.io.ByteArrayOutputStream((int) e.size);
        byte[] buffer = new byte[1 << 16];
        long readPos = dataOffset + e.offset;
        long remaining = e.size;
        while (remaining > 0) {
            int want = (int) Math.min(buffer.length, remaining);
            ByteBuffer bb = ByteBuffer.wrap(buffer, 0, want);
            readFully(in, bb, readPos);
            readPos += want;
            byte[] plain = cipher.update(buffer, 0, want);
            if (plain != null) {
                baos.write(plain, 0, plain.length);
            }
            remaining -= want;
        }
        return baos.toByteArray();
    }

    private static void decryptOuterEntryToFile(FileChannel in, PkgHeader header, Entry e, File out) throws IOException {
        long dataOffset = header.dataOffset;
        long aligned = e.offset & ~15L;
        int skip = (int) (e.offset - aligned);
        Cipher cipher = newCtrCipher(header, aligned / 16);
        if (skip > 0) {
            cipher.update(new byte[skip]);
        }
        try (FileOutputStream fos = new FileOutputStream(out)) {
            byte[] buffer = new byte[1 << 16];
            long readPos = dataOffset + e.offset;
            long remaining = e.size;
            while (remaining > 0) {
                int want = (int) Math.min(buffer.length, remaining);
                ByteBuffer bb = ByteBuffer.wrap(buffer, 0, want);
                readFully(in, bb, readPos);
                readPos += want;
                byte[] plain = cipher.update(buffer, 0, want);
                if (plain != null) {
                    fos.write(plain, 0, plain.length);
                }
                remaining -= want;
            }
            byte[] fin = cipher.doFinal();
            if (fin != null) {
                fos.write(fin);
            }
        } catch (Exception ex) {
            throw new IOException("PKG outer дешифрлау қатесі: " + ex.getMessage(), ex);
        }
    }

    private static Cipher newCtrCipher(PkgHeader header, long blockIndex) throws IOException {
        try {
            byte[] iv = new byte[16];
            System.arraycopy(header.riv, 0, iv, 0, 16);
            long add = blockIndex;
            for (int i = 15; i >= 0 && add != 0; i--) {
                long v = (iv[i] & 0xFFL) + (add & 0xFFL);
                iv[i] = (byte) v;
                add = (add >>> 8) + (v >>> 8);
            }
            Cipher c = Cipher.getInstance("AES/CTR/NoPadding");
            c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(PS3_PKG_KEY, "AES"), new IvParameterSpec(iv));
            return c;
        } catch (Exception e) {
            throw new IOException("AES-CTR ашылмады: " + e.getMessage(), e);
        }
    }

    /** Деректер аймағындағы [pos, pos+len) бөлігін шифрдан шығарып оқиды. */
    private static byte[] readDecrypted(FileChannel in, PkgHeader header, long pos, int len)
            throws IOException {
        long aligned = pos & ~15L;
        int skip = (int) (pos - aligned);
        byte[] enc = new byte[len];
        ByteBuffer bb = ByteBuffer.wrap(enc);
        readFully(in, bb, header.dataOffset + pos);
        Cipher cipher = newCtrCipher(header, aligned / 16);
        if (skip > 0) {
            cipher.update(new byte[skip]);
        }
        return cipher.update(enc, 0, len);
    }

    public static boolean hasEdatEntries(FileChannel in, PkgHeader header) {
        try {
            if (in == null || header == null) {
                return false;
            }
            long count = header.itemCount;
            if (count <= 0 || count > MAX_ITEMS) {
                return false;
            }
            if (header.dataSize <= 0) {
                return false;
            }
            byte[] table = readDecrypted(in, header, 0, (int) (count * ITEM_SIZE));
            for (int i = 0; i < count; i++) {
                int off = i * ITEM_SIZE;
                int type = (int) (u32(table, off + 24) & 0xFF);
                if (type == TYPE_NPDRM_EDAT) {
                    return true;
                }
            }
            return false;
        } catch (Exception e) {
            return false;
        }
    }

    private static boolean hasKlicensee(byte[][] kls) {
        if (kls == null) {
            return false;
        }
        for (byte[] k : kls) {
            if (k != null && k.length == 16) {
                return true;
            }
        }
        return false;
    }

    private static void readFully(FileChannel in, ByteBuffer bb, long position) throws IOException {
        long pos = position;
        while (bb.hasRemaining()) {
            int n = in.read(bb, pos);
            if (n < 0) {
                throw new IOException("PKG файлы күтпеген жерде аяқталды");
            }
            pos += n;
        }
    }

    private static List<String> safeParts(String name) {
        String n = name.replace('\\', '/');
        while (n.startsWith("/")) {
            n = n.substring(1);
        }
        List<String> parts = new ArrayList<>();
        for (String p : n.split("/")) {
            if (p.isEmpty() || p.equals(".")) {
                continue;
            }
            if (p.equals("..") || p.indexOf(':') >= 0) {
                return null;
            }
            parts.add(p);
        }
        return parts;
    }

    private static String join(List<String> parts) {
        StringBuilder sb = new StringBuilder();
        for (String p : parts) {
            if (sb.length() > 0) {
                sb.append('/');
            }
            sb.append(p);
        }
        return sb.toString();
    }

    private static long u32(byte[] b, int o) {
        return ((long) (b[o] & 0xFF) << 24) | ((b[o + 1] & 0xFF) << 16)
                | ((b[o + 2] & 0xFF) << 8) | (b[o + 3] & 0xFF);
    }

    private static long u64(byte[] b, int o) {
        long v = 0;
        for (int i = 0; i < 8; i++) {
            v = (v << 8) | (b[o + i] & 0xFF);
        }
        return v;
    }
}
