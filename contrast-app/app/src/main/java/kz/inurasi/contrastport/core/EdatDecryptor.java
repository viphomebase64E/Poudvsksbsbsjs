package kz.inurasi.contrastport.core;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Arrays;

import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * PS3 NPDRM EDAT файлдарын дешифрлау және RAP → klicensee түрлендіру.
 *
 * Кілттер репозиторийге немесе логқа жазылмайды: шақырушы жадында ғана ұсталады.
 */
public final class EdatDecryptor {

    private static final byte[] RAP_INITIAL_KEY = {
            (byte) 0x86, (byte) 0x9F, (byte) 0x77, (byte) 0x45, (byte) 0xC1, (byte) 0x3F, (byte) 0xD8, (byte) 0x90,
            (byte) 0xCC, (byte) 0xF2, (byte) 0x91, (byte) 0x88, (byte) 0xE3, (byte) 0xCC, (byte) 0x3E, (byte) 0xDF,
    };
    private static final byte[] RAP_PBOX = {
            0x0C, 0x03, 0x06, 0x04, 0x01, 0x0B, 0x0F, 0x08,
            0x02, 0x07, 0x00, 0x05, 0x0A, 0x0E, 0x0D, 0x09,
    };
    private static final byte[] RAP_E1 = {
            (byte) 0xA9, 0x3E, 0x1F, (byte) 0xD6, 0x7C, 0x55, (byte) 0xA3, 0x29,
            (byte) 0xB7, 0x5F, (byte) 0xDD, (byte) 0xA6, 0x2A, (byte) 0x95, (byte) 0xC7, (byte) 0xA5,
    };
    private static final byte[] RAP_E2 = {
            0x67, (byte) 0xD4, 0x5D, (byte) 0xA3, 0x29, 0x6D, 0x00, 0x6A,
            0x4E, 0x7C, 0x53, 0x7B, (byte) 0xF5, 0x53, (byte) 0x8C, 0x74,
    };

    private static final byte[] SDAT_KEY = {
            0x0D, 0x65, 0x5E, (byte) 0xF8, (byte) 0xE6, 0x74, (byte) 0xA9, (byte) 0x8A,
            (byte) 0xB8, 0x50, 0x5C, (byte) 0xFA, 0x7D, 0x01, 0x29, 0x33,
    };
    private static final byte[] NP_OMAC_KEY_2 = {
            0x6B, (byte) 0xA5, 0x29, 0x76, (byte) 0xEF, (byte) 0xDA, 0x16, (byte) 0xEF,
            0x3C, 0x33, (byte) 0x9F, (byte) 0xB2, (byte) 0x97, 0x1E, 0x25, 0x6B,
    };
    private static final byte[] EDAT_KEY_0 = {
            (byte) 0xBE, (byte) 0x95, (byte) 0x9C, (byte) 0xA8, 0x30, (byte) 0x8D, (byte) 0xEF, (byte) 0xA2,
            (byte) 0xE5, (byte) 0xE1, (byte) 0x80, (byte) 0xC6, 0x37, 0x12, (byte) 0xA9, (byte) 0xAE,
    };
    private static final byte[] EDAT_KEY_1 = {
            0x4C, (byte) 0xA9, (byte) 0xC1, 0x4B, 0x01, (byte) 0xC9, 0x53, 0x09,
            (byte) 0x96, (byte) 0x9B, (byte) 0xEC, 0x68, (byte) 0xAA, 0x0B, (byte) 0xC0, (byte) 0x81,
    };
    private static final byte[] KLFREE = {
            0x72, (byte) 0xF9, (byte) 0x90, 0x78, (byte) 0x8F, (byte) 0x9C, (byte) 0xFF, 0x74,
            0x57, 0x25, (byte) 0xF0, (byte) 0x8E, 0x4C, 0x12, (byte) 0x83, (byte) 0x87,
    };
    private static final byte[][] KLIC_CANDIDATES = {
            {(byte) 0x52, (byte) 0xC0, (byte) 0xB5, (byte) 0xCA, 0x76, (byte) 0xD6, 0x13, 0x4B,
                    (byte) 0xB4, 0x5F, (byte) 0xC6, 0x6C, (byte) 0xA6, 0x37, (byte) 0xF2, (byte) 0xC1}, // PSX
            KLFREE,
            {(byte) 0x2A, 0x6A, (byte) 0xFB, (byte) 0xCF, 0x43, (byte) 0xD1, 0x57, (byte) 0x9F,
                    0x7D, 0x73, (byte) 0x87, 0x41, (byte) 0xA1, 0x3B, (byte) 0xD4, 0x2E}, // PSP1
            {0x0D, (byte) 0xB8, 0x57, 0x32, 0x36, 0x6C, (byte) 0xD7, 0x34,
                    (byte) 0xFC, (byte) 0x87, (byte) 0x9E, 0x74, 0x33, 0x43, (byte) 0xBB, 0x4F}, // PSP2
    };

    private static final int SDAT_FLAG = 0x01000000;
    private static final int EDAT_COMPRESSED = 0x00000001;
    private static final int EDAT_ENCRYPTED_KEY = 0x00000008;
    private static final int EDAT_FLAG_0x10 = 0x00000010;
    private static final int EDAT_FLAG_0x20 = 0x00000020;
    private static final int EDAT_DEBUG = 0x80000000;

    private EdatDecryptor() {
    }

    /** 32 hex таңбадан klicensee (16 байт) алады. Қате болса null. */
    public static byte[] rapToKlicensee(String hex) {
        if (hex == null) {
            return null;
        }
        String h = hex.trim().replace(" ", "").replace("\n", "");
        if (h.length() != 32 || !h.matches("[0-9A-Fa-f]{32}")) {
            return null;
        }
        byte[] rap = new byte[16];
        for (int i = 0; i < 16; i++) {
            rap[i] = (byte) Integer.parseInt(h.substring(i * 2, i * 2 + 2), 16);
        }
        // AES-ECB decrypt rap with RAP_INITIAL_KEY
        byte[] key = aesEcb(RAP_INITIAL_KEY, rap, false);
        // 5 rounds
        for (int round = 0; round < 5; round++) {
            for (int i = 0; i < 16; i++) {
                int p = RAP_PBOX[i] & 0xFF;
                key[p] = (byte) (key[p] ^ RAP_E1[p]);
            }
            for (int i = 15; i >= 1; i--) {
                int p = RAP_PBOX[i] & 0xFF;
                int pp = RAP_PBOX[i - 1] & 0xFF;
                key[p] = (byte) (key[p] ^ key[pp]);
            }
            int o = 0;
            for (int i = 0; i < 16; i++) {
                int p = RAP_PBOX[i] & 0xFF;
                int kc = key[p] & 0xFF;
                kc = (kc - o) & 0xFF;
                int ec2 = RAP_E2[p] & 0xFF;
                if (o != 1 || kc != 0xFF) {
                    o = (kc < ec2) ? 1 : 0;
                    key[p] = (byte) ((kc - ec2) & 0xFF);
                } else if (kc == 0xFF) {
                    key[p] = (byte) ((kc - ec2) & 0xFF);
                } else {
                    key[p] = (byte) (kc & 0xFF);
                }
            }
        }
        return key;
    }

    /** 32 hex таңбадан klicensee (16 байт) алады (тікелей). Қате болса null. */
    public static byte[] parseKlicensee(String hex) {
        if (hex == null) {
            return null;
        }
        String h = hex.trim().replace(" ", "").replace("\n", "");
        if (h.length() != 32 || !h.matches("[0-9A-Fa-f]{32}")) {
            return null;
        }
        byte[] out = new byte[16];
        for (int i = 0; i < 16; i++) {
            out[i] = (byte) Integer.parseInt(h.substring(i * 2, i * 2 + 2), 16);
        }
        return out;
    }

    /** Енгізілген кілттен барлық мүмкін klicensee кандидаттарын қайтарады (тікелей + RAP). */
    public static byte[][] klicenseeCandidates(String hex) {
        java.util.ArrayList<byte[]> list = new java.util.ArrayList<>();
        byte[] direct = parseKlicensee(hex);
        if (direct != null) {
            list.add(direct);
        }
        byte[] rap = rapToKlicensee(hex);
        if (rap != null) {
            boolean dup = false;
            for (byte[] b : list) {
                if (java.util.Arrays.equals(b, rap)) {
                    dup = true;
                    break;
                }
            }
            if (!dup) {
                list.add(rap);
            }
        }
        return list.toArray(new byte[0][]);
    }
    public static byte[] decrypt(byte[] data, byte[] klicensee) throws IOException {
        return decrypt(data, klicensee == null ? null : new byte[][]{klicensee});
    }

    /** EDAT файлын дешифрлайды (бірнеше klicensee кандидатын қолдайды). Қате болса IOException. */
    public static byte[] decrypt(byte[] data, byte[][] klicensees) throws IOException {
        if (data == null || data.length < 0x100) {
            throw new IOException("EDAT файл тым қысқа");
        }
        int license = be32(data, 0x08);
        int flags = be32(data, 0x80);
        boolean sdat = (flags & SDAT_FLAG) != 0;

        java.util.List<byte[]> keysToTry = new java.util.ArrayList<>();
        if (sdat) {
            keysToTry.add(null); // tryDecrypt derives from devHash
        } else {
            if (klicensees != null) {
                for (byte[] kl : klicensees) {
                    if (kl != null && kl.length == 16) {
                        if ((license & 3) != 3 || cmacMatches(kl, data)) {
                            keysToTry.add(kl.clone());
                        }
                    }
                }
            }
            if (keysToTry.isEmpty() && (license & 3) == 3) {
                for (byte[] cand : KLIC_CANDIDATES) {
                    if (cmacMatches(cand, data)) {
                        keysToTry.add(cand.clone());
                    }
                }
            }
        }
        if (keysToTry.isEmpty()) {
            throw new IOException("EDAT үшін жарамды klicensee табылмады");
        }

        IOException last = null;
        for (byte[] k : keysToTry) {
            try {
                return tryDecrypt(data, k);
            } catch (IOException e) {
                last = e;
            }
        }
        throw last != null ? last : new IOException("EDAT үшін жарамды klicensee табылмады");
    }

    private static byte[] tryDecrypt(byte[] data, byte[] key) throws IOException {
        if (data == null || data.length < 0x100) {
            throw new IOException("EDAT файл тым қысқа");
        }
        if (data[0] != 'N' || data[1] != 'P' || data[2] != 'D') {
            throw new IOException("Бұл EDAT/NPD файл емес");
        }
        int version = be32(data, 0x04);
        int license = be32(data, 0x08);
        byte[] digest = Arrays.copyOfRange(data, 0x40, 0x50);
        byte[] devHash = Arrays.copyOfRange(data, 0x60, 0x70);
        int flags = be32(data, 0x80);
        int blockSize = be32(data, 0x84);
        long fileSize = be64(data, 0x88);

        if ((flags & EDAT_COMPRESSED) != 0) {
            throw new IOException("Сығылған EDAT қолдауы жоқ");
        }
        if ((flags & EDAT_DEBUG) != 0) {
            throw new IOException("Debug EDAT қолдауы жоқ");
        }
        if (blockSize <= 0 || blockSize > (16 << 20)) {
            throw new IOException("EDAT блок өлшемі дұрыс емес");
        }
        if (fileSize < 0) {
            throw new IOException("EDAT файл өлшемі дұрыс емес");
        }

        boolean sdat = (flags & SDAT_FLAG) != 0;
        if (sdat) {
            key = new byte[16];
            for (int i = 0; i < 16; i++) {
                key[i] = (byte) (devHash[i] ^ SDAT_KEY[i]);
            }
        }
        if (key == null) {
            throw new IOException("EDAT үшін жарамды klicensee табылмады");
        }

        long totalBlocks = (fileSize + blockSize - 1) / blockSize;
        if (totalBlocks == 0) {
            totalBlocks = 1;
        }
        int metaSize = ((flags & (EDAT_COMPRESSED | EDAT_FLAG_0x20)) != 0) ? 0x20 : 0x10;
        boolean metaLeads = (flags & EDAT_FLAG_0x20) != 0;
        long dataBase = 0x100L + totalBlocks * metaSize;

        boolean encKey = (flags & EDAT_ENCRYPTED_KEY) != 0;
        int hashAlg;
        if ((flags & EDAT_FLAG_0x10) == 0) {
            hashAlg = 2;
        } else if ((flags & EDAT_FLAG_0x20) == 0) {
            hashAlg = 4;
        } else {
            hashAlg = 1;
        }
        byte[] erk = (version == 4) ? EDAT_KEY_1 : EDAT_KEY_0;

        byte[] zeroIv = new byte[16];
        byte[] rkFile = key; // AES key schedule not needed; use Cipher

        java.io.ByteArrayOutputStream baos = new java.io.ByteArrayOutputStream((int) Math.min(fileSize, Integer.MAX_VALUE));

        for (long b = 0; b < totalBlocks; b++) {
            long metaOff = metaLeads
                    ? 0x100L + b * (metaSize + blockSize)
                    : 0x100L + b * metaSize;
            long dataOff = metaLeads
                    ? metaOff + metaSize
                    : dataBase + b * blockSize;

            if (metaOff + metaSize > data.length || dataOff + blockSize > data.length) {
                // last block may be shorter; check at least header
                if (metaOff + metaSize > data.length) {
                    throw new IOException("EDAT метадеректері файлдан шығып кетті");
                }
            }

            byte[] meta = new byte[metaSize];
            System.arraycopy(data, (int) metaOff, meta, 0, metaSize);

            byte[] blockHash = new byte[16];
            if (metaSize == 0x20) {
                for (int k = 0; k < 16; k++) {
                    blockHash[k] = (byte) (meta[k] ^ meta[k + 16]);
                }
            } else {
                System.arraycopy(meta, 0, blockHash, 0, 16);
            }

            long len = blockSize;
            if (b == totalBlocks - 1 && (fileSize % blockSize) != 0) {
                len = fileSize % blockSize;
            }
            long padded = (len + 15) & ~15L;
            if (dataOff + padded > data.length) {
                throw new IOException("EDAT блок деректері файлдан шығып кетті");
            }
            byte[] enc = new byte[(int) padded];
            System.arraycopy(data, (int) dataOff, enc, 0, (int) padded);

            // block key
            byte[] bk = new byte[16];
            if (version > 1) {
                System.arraycopy(devHash, 0, bk, 0, 12);
            }
            bk[12] = (byte) (b >> 24);
            bk[13] = (byte) (b >> 16);
            bk[14] = (byte) (b >> 8);
            bk[15] = (byte) (b);

            byte[] kres = aesEcb(rkFile, bk, true); // encrypt
            byte[] hseed = new byte[16];
            if ((flags & EDAT_FLAG_0x10) != 0) {
                hseed = aesEcb(rkFile, kres, true);
            } else {
                System.arraycopy(kres, 0, hseed, 0, 16);
            }

            byte[] ckey = new byte[16];
            byte[] hkey = new byte[20];
            if (encKey) {
                byte[] cDec = aesCbc(erk, zeroIv, kres, false);
                System.arraycopy(cDec, 0, ckey, 0, 16);
                byte[] hDec = aesCbc(erk, zeroIv, hseed, false);
                System.arraycopy(hDec, 0, hkey, 0, 16);
            } else {
                System.arraycopy(kres, 0, ckey, 0, 16);
                System.arraycopy(hseed, 0, hkey, 0, 16);
            }

            // compute mac
            byte[] mac;
            if (hashAlg == 2) {
                mac = aesCmac(hkey, enc);
            } else {
                int hkeyLen = (hashAlg == 1) ? 20 : 16;
                mac = hmacSha1(Arrays.copyOf(hkey, hkeyLen), enc);
            }
            // compare first 16
            for (int i = 0; i < 16; i++) {
                if (mac[i] != blockHash[i]) {
                    throw new IOException("EDAT блок " + b + " хэші сәйкес емес (қате кілт немесе бүлінген файл)");
                }
            }

            // decrypt block
            byte[] iv = (version <= 1) ? zeroIv : digest;
            byte[] dec = aesCbc(ckey, iv, enc, false);
            baos.write(dec, 0, (int) len);
        }

        byte[] result = baos.toByteArray();
        if (result.length != fileSize) {
            // trim
            if (result.length > fileSize) {
                result = Arrays.copyOf(result, (int) fileSize);
            }
        }
        return result;
    }

    public static void decryptToFile(java.io.File inputFile, java.io.File outputFile, byte[][] klicensees) throws java.io.IOException {
        byte[] headerBytes = new byte[0x100];
        try (java.io.RandomAccessFile raf = new java.io.RandomAccessFile(inputFile, "r")) {
            raf.readFully(headerBytes);
        }
        int version = be32(headerBytes, 0x04);
        int license = be32(headerBytes, 0x08);
        byte[] digest = java.util.Arrays.copyOfRange(headerBytes, 0x40, 0x50);
        byte[] devHash = java.util.Arrays.copyOfRange(headerBytes, 0x60, 0x70);
        int flags = be32(headerBytes, 0x80);
        int blockSize = be32(headerBytes, 0x84);
        long fileSize = be64(headerBytes, 0x88);

        if ((flags & EDAT_COMPRESSED) != 0) throw new java.io.IOException("Сығылған EDAT қолдауы жоқ");
        if ((flags & EDAT_DEBUG) != 0) throw new java.io.IOException("Debug EDAT қолдауы жоқ");
        if (blockSize <= 0 || blockSize > (16 << 20)) throw new java.io.IOException("EDAT блок өлшемі дұрыс емес");
        if (fileSize < 0) throw new java.io.IOException("EDAT файл өлшемі дұрыс емес");

        boolean sdat = (flags & SDAT_FLAG) != 0;
        java.util.List<byte[]> keysToTry = new java.util.ArrayList<>();
        if (sdat) {
            keysToTry.add(null);
        } else {
            if (klicensees != null) {
                for (byte[] kl : klicensees) {
                    if (kl != null && kl.length == 16) {
                        if ((license & 3) != 3 || cmacMatches(kl, headerBytes)) {
                            keysToTry.add(kl.clone());
                        }
                    }
                }
            }
            if (keysToTry.isEmpty() && (license & 3) == 3) {
                for (byte[] cand : KLIC_CANDIDATES) {
                    if (cmacMatches(cand, headerBytes)) {
                        keysToTry.add(cand.clone());
                    }
                }
            }
        }
        if (keysToTry.isEmpty()) {
            throw new java.io.IOException("EDAT үшін жарамды klicensee табылмады");
        }

        java.io.IOException last = null;
        for (byte[] k : keysToTry) {
            try {
                tryDecryptFile(inputFile, outputFile, k, version, license, flags, blockSize, fileSize, digest, devHash);
                return;
            } catch (java.io.IOException e) {
                last = e;
                // clean partial output
                if (outputFile.exists()) outputFile.delete();
            }
        }
        throw last != null ? last : new java.io.IOException("EDAT үшін жарамды klicensee табылмады");
    }

    private static void tryDecryptFile(java.io.File inputFile, java.io.File outputFile, byte[] key,
            int version, int license, int flags, int blockSize, long fileSize,
            byte[] digest, byte[] devHash) throws java.io.IOException {
        boolean sdat = (flags & SDAT_FLAG) != 0;
        byte[] rkFile = key;
        if (sdat) {
            rkFile = new byte[16];
            for (int i = 0; i < 16; i++) {
                rkFile[i] = (byte) (devHash[i] ^ SDAT_KEY[i]);
            }
        }
        if (rkFile == null) {
            throw new java.io.IOException("EDAT үшін жарамды klicensee табылмады");
        }

        long totalBlocks = (fileSize + blockSize - 1) / blockSize;
        if (totalBlocks == 0) totalBlocks = 1;
        int metaSize = ((flags & (EDAT_COMPRESSED | EDAT_FLAG_0x20)) != 0) ? 0x20 : 0x10;
        boolean metaLeads = (flags & EDAT_FLAG_0x20) != 0;
        long dataBase = 0x100L + totalBlocks * metaSize;
        boolean encKey = (flags & EDAT_ENCRYPTED_KEY) != 0;
        int hashAlg;
        if ((flags & EDAT_FLAG_0x10) == 0) hashAlg = 2;
        else if ((flags & EDAT_FLAG_0x20) == 0) hashAlg = 4;
        else hashAlg = 1;
        byte[] erk = (version == 4) ? EDAT_KEY_1 : EDAT_KEY_0;
        byte[] zeroIv = new byte[16];

        java.io.FileInputStream fis = new java.io.FileInputStream(inputFile);
        java.nio.channels.FileChannel in = fis.getChannel();
        java.io.FileOutputStream fos = new java.io.FileOutputStream(outputFile);
        try {
            for (long b = 0; b < totalBlocks; b++) {
                long metaOff = metaLeads ? 0x100L + b * (metaSize + blockSize) : 0x100L + b * metaSize;
                long dataOff = metaLeads ? metaOff + metaSize : dataBase + b * blockSize;

                byte[] meta = new byte[metaSize];
                readFullyChannel(in, meta, 0, metaSize, metaOff);
                byte[] blockHash = new byte[16];
                if (metaSize == 0x20) {
                    for (int k = 0; k < 16; k++) blockHash[k] = (byte) (meta[k] ^ meta[k + 16]);
                } else {
                    System.arraycopy(meta, 0, blockHash, 0, 16);
                }

                long len = blockSize;
                if (b == totalBlocks - 1 && (fileSize % blockSize) != 0) len = fileSize % blockSize;
                long padded = (len + 15) & ~15L;

                byte[] enc = new byte[(int) padded];
                readFullyChannel(in, enc, 0, (int) padded, dataOff);

                byte[] bk = new byte[16];
                if (version > 1) System.arraycopy(devHash, 0, bk, 0, 12);
                bk[12] = (byte) (b >> 24);
                bk[13] = (byte) (b >> 16);
                bk[14] = (byte) (b >> 8);
                bk[15] = (byte) (b);

                byte[] kres = aesEcb(rkFile, bk, true);
                byte[] hseed = new byte[16];
                if ((flags & EDAT_FLAG_0x10) != 0) {
                    hseed = aesEcb(rkFile, kres, true);
                } else {
                    System.arraycopy(kres, 0, hseed, 0, 16);
                }
                byte[] ckey = new byte[16];
                byte[] hkey = new byte[20];
                if (encKey) {
                    byte[] cDec = aesCbc(erk, zeroIv, kres, false);
                    System.arraycopy(cDec, 0, ckey, 0, 16);
                    byte[] hDec = aesCbc(erk, zeroIv, hseed, false);
                    System.arraycopy(hDec, 0, hkey, 0, 16);
                } else {
                    System.arraycopy(kres, 0, ckey, 0, 16);
                    System.arraycopy(hseed, 0, hkey, 0, 16);
                }

                byte[] mac;
                if (hashAlg == 2) {
                    mac = aesCmac(hkey, enc);
                } else {
                    int hkeyLen = (hashAlg == 1) ? 20 : 16;
                    mac = hmacSha1(java.util.Arrays.copyOf(hkey, hkeyLen), enc);
                }
                for (int i = 0; i < 16; i++) {
                    if (mac[i] != blockHash[i]) {
                        throw new java.io.IOException("EDAT блок " + b + " хэші сәйкес емес (қате кілт немесе бүлінген файл)");
                    }
                }

                byte[] iv = (version <= 1) ? zeroIv : digest;
                byte[] dec = aesCbc(ckey, iv, enc, false);
                fos.write(dec, 0, (int) len);
            }
        } finally {
            try { fos.close(); } catch (Exception ignore) {}
            try { in.close(); } catch (Exception ignore) {}
            try { fis.close(); } catch (Exception ignore) {}
        }
    }

    private static void readFullyChannel(java.nio.channels.FileChannel in, byte[] buf, int off, int len, long position) throws java.io.IOException {
        java.nio.ByteBuffer bb = java.nio.ByteBuffer.wrap(buf, off, len);
        long pos = position;
        while (bb.hasRemaining()) {
            int n = in.read(bb, pos);
            if (n < 0) throw new java.io.IOException("unexpected EOF");
            pos += n;
        }
    }

    private static boolean cmacMatches(byte[] klicensee, byte[] data) {
        try {
            byte[] key = new byte[16];
            for (int i = 0; i < 16; i++) {
                key[i] = (byte) (klicensee[i] ^ NP_OMAC_KEY_2[i]);
            }
            byte[] mac = aesCmac(key, Arrays.copyOf(data, 0x60));
            for (int i = 0; i < 16; i++) {
                if (mac[i] != data[0x60 + i]) {
                    return false;
                }
            }
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    private static byte[] aesEcb(byte[] key, byte[] input, boolean encrypt) {
        try {
            Cipher c = Cipher.getInstance("AES/ECB/NoPadding");
            c.init(encrypt ? Cipher.ENCRYPT_MODE : Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"));
            return c.doFinal(input);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static byte[] aesCbc(byte[] key, byte[] iv, byte[] input, boolean encrypt) {
        try {
            Cipher c = Cipher.getInstance("AES/CBC/NoPadding");
            c.init(encrypt ? Cipher.ENCRYPT_MODE : Cipher.DECRYPT_MODE,
                    new SecretKeySpec(key, "AES"), new javax.crypto.spec.IvParameterSpec(iv));
            return c.doFinal(input);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static byte[] aesCmac(byte[] key, byte[] msg) {
        // standard CMAC
        int n = (msg.length + 15) / 16;
        if (n == 0) {
            n = 1;
        }
        byte[] padded = msg;
        boolean complete = (msg.length % 16 == 0) && msg.length > 0;
        if (!complete) {
            int rem = msg.length % 16;
            padded = new byte[n * 16];
            System.arraycopy(msg, 0, padded, 0, msg.length);
            padded[msg.length] = (byte) 0x80;
        }
        // subkeys
        byte[] L = aesEcb(key, new byte[16], true);
        byte[] K1 = new byte[16];
        byte[] K2 = new byte[16];
        // shift left
        int carry = 0;
        for (int i = 15; i >= 0; i--) {
            int v = L[i] & 0xFF;
            K1[i] = (byte) ((v << 1) | carry);
            carry = (v >>> 7) & 1;
        }
        if ((L[0] & 0x80) != 0) {
            K1[15] = (byte) (K1[15] ^ 0x87);
        }
        carry = 0;
        for (int i = 15; i >= 0; i--) {
            int v = K1[i] & 0xFF;
            K2[i] = (byte) ((v << 1) | carry);
            carry = (v >>> 7) & 1;
        }
        if ((K1[0] & 0x80) != 0) {
            K2[15] = (byte) (K2[15] ^ 0x87);
        }

        byte[] X = new byte[16];
        int blocks = n;
        for (int i = 0; i < blocks - 1; i++) {
            for (int j = 0; j < 16; j++) {
                X[j] = (byte) (X[j] ^ padded[i * 16 + j]);
            }
            X = aesEcb(key, X, true);
        }
        byte[] last = new byte[16];
        System.arraycopy(padded, (blocks - 1) * 16, last, 0, 16);
        if (complete) {
            for (int j = 0; j < 16; j++) {
                last[j] = (byte) (last[j] ^ K1[j]);
            }
        } else {
            for (int j = 0; j < 16; j++) {
                last[j] = (byte) (last[j] ^ K2[j]);
            }
        }
        for (int j = 0; j < 16; j++) {
            X[j] = (byte) (X[j] ^ last[j]);
        }
        return aesEcb(key, X, true);
    }

    private static byte[] hmacSha1(byte[] key, byte[] msg) {
        try {
            Mac mac = Mac.getInstance("HmacSHA1");
            mac.init(new SecretKeySpec(key, "HmacSHA1"));
            byte[] full = mac.doFinal(msg);
            // return full (caller compares first 16)
            return full;
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    private static int be32(byte[] b, int o) {
        return ((b[o] & 0xFF) << 24) | ((b[o + 1] & 0xFF) << 16)
                | ((b[o + 2] & 0xFF) << 8) | (b[o + 3] & 0xFF);
    }

    private static long be64(byte[] b, int o) {
        long v = 0;
        for (int i = 0; i < 8; i++) {
            v = (v << 8) | (b[o + i] & 0xFF);
        }
        return v;
    }
}