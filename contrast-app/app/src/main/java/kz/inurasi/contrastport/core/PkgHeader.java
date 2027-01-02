package kz.inurasi.contrastport.core;

import java.nio.charset.StandardCharsets;

/**
 * PS3 PKG тақырыбын (header, 0x80 байт, big-endian) оқу.
 *
 * Метадеректер: magic, тип, Content ID, жалпы өлшем, деректер аймағы және
 * retail PKG үшін AES-CTR IV (pkg_data_riv, 0x70). Деректерді ашу
 * PkgExtractor ішінде; RAP/RIF кілттері және EDAT/SELF өңдеу жоқ.
 */
public final class PkgHeader {

    public static final int HEADER_SIZE = 0x80;
    public static final int TYPE_PS3 = 1;

    public final int revision;
    public final int pkgType;
    public final long itemCount;
    /** Тақырыптағы жалпы өлшем (0x18). */
    public final long totalSize;
    /** Деректер аймағының басы (0x20). */
    public final long dataOffset;
    /** Деректер аймағының өлшемі (0x28). */
    public final long dataSize;
    public final String contentId;
    /** AES-128-CTR бастапқы санауышы (0x70, 16 байт). */
    public final byte[] riv;

    private PkgHeader(int revision, int pkgType, long itemCount, long totalSize,
                      long dataOffset, long dataSize, String contentId, byte[] riv) {
        this.revision = revision;
        this.pkgType = pkgType;
        this.itemCount = itemCount;
        this.totalSize = totalSize;
        this.dataOffset = dataOffset;
        this.dataSize = dataSize;
        this.contentId = contentId;
        this.riv = riv;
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
        long dataOff = u64(h, 0x20);
        long dataLen = u64(h, 0x28);
        String cid = cString(h, 0x30, 0x30);
        byte[] riv = new byte[16];
        System.arraycopy(h, 0x70, riv, 0, 16);
        return new PkgHeader(revision, type, items, total, dataOff, dataLen, cid, riv);
    }

    public boolean isPs3() {
        return pkgType == TYPE_PS3;
    }

    /** Retail (finalized) PKG: revision жоғарғы биті 0x8000 қосулы. */
    public boolean isFinalized() {
        return (revision & 0x8000) != 0;
    }

    /** Content ID құрамында титул ID бар ма (мысалы NPUB31364). */
    public boolean hasTitleId(String titleId) {
        return titleId != null && !titleId.isEmpty() && contentId.contains(titleId);
    }

    /**
     * Толық файлдың күтілетін өлшемі: тақырыптағы жалпы өлшем, ол болмаса
     * деректер аймағының соңы. Белгісіз болса -1.
     */
    public long expectedFileSize() {
        if (totalSize > 0) {
            return totalSize;
        }
        if (dataOffset > 0 && dataSize > 0) {
            return dataOffset + dataSize;
        }
        return -1;
    }

    /** Файлдың нақты өлшемі күтілетін өлшемге сәйкес пе. */
    public boolean sizeMatches(long fileLength) {
        long expected = expectedFileSize();
        return fileLength >= 0 && expected > 0 && fileLength == expected;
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
