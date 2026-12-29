package kz.inurasi.contrastport.core;

import java.nio.charset.StandardCharsets;

/**
 * PS3 PKG тақырыбын (header, 0x80 байт, big-endian) оқу.
 *
 * Тек метадеректер: magic, тип, Content ID, жалпы өлшем. Деректер аймағына
 * шифр ашу, RAP/RIF кілттері және EDAT/SELF өңдеу бұл модульде жоқ.
 */
public final class PkgHeader {

    public static final int HEADER_SIZE = 0x80;
    public static final int TYPE_PS3 = 1;

    public final int revision;
    public final int pkgType;
    public final long itemCount;
    public final long totalSize;
    public final String contentId;

    private PkgHeader(int revision, int pkgType, long itemCount, long totalSize, String contentId) {
        this.revision = revision;
        this.pkgType = pkgType;
        this.itemCount = itemCount;
        this.totalSize = totalSize;
        this.contentId = contentId;
    }

    /** Бірінші 0x80 байтты талдайды. Қате болса IllegalArgumentException. */
    public static PkgHeader parse(byte[] h) {
        if (h == null || h.length < HEADER_SIZE) {
            throw new IllegalArgumentException("Файл тым қысқа: PKG тақырыбы кемінде 0x80 байт болуы керек");
        }
        if ((h[0] & 0xFF) != 0x7F || h[1] != 'P' || h[2] != 'K' || h[3] != 'G') {
            throw new IllegalArgumentException("Бұл PKG файлы емес (magic 7F 'PKG' табылмады)");
        }
        int revision = u16(h, 0x04);
        int type = u16(h, 0x06);
        long items = u32(h, 0x14);
        long total = u64(h, 0x18);
        String cid = cString(h, 0x30, 0x30);
        return new PkgHeader(revision, type, items, total, cid);
    }

    public boolean isPs3() {
        return pkgType == TYPE_PS3;
    }

    /** Content ID құрамында титул ID бар ма (мысалы NPUB31364). */
    public boolean hasTitleId(String titleId) {
        return titleId != null && !titleId.isEmpty() && contentId.contains(titleId);
    }

    /** Файлдың нақты өлшемі тақырыптағы жалпы өлшемге сәйкес пе. */
    public boolean sizeMatches(long fileLength) {
        return fileLength >= 0 && fileLength == totalSize;
    }

    static int u16(byte[] b, int o) {
        return ((b[o] & 0xFF) << 8) | (b[o + 1] & 0xFF);
    }

    static long u32(byte[] b, int o) {
        long v = 0;
        for (int i = 0; i < 4; i++) {
            v = (v << 8) | (b[o + i] & 0xFF);
        }
        return v;
    }

    static long u64(byte[] b, int o) {
        long v = 0;
        for (int i = 0; i < 8; i++) {
            v = (v << 8) | (b[o + i] & 0xFF);
        }
        return v;
    }

    static String cString(byte[] b, int o, int max) {
        int end = o;
        while (end < o + max && b[end] != 0) {
            end++;
        }
        return new String(b, o, end - o, StandardCharsets.US_ASCII);
    }
}
