package kz.inurasi.contrast;

import android.content.Context;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import javax.crypto.Cipher;
import javax.crypto.spec.SecretKeySpec;

/**
 * Установщик PS3 PKG (Contrast NPUB31364): SAF → проверка → извлечение файлов.
 *
 * Пользователь выбирает СВОЙ PKG через SAF; файл читается на месте, пока идёт
 * проверка. Формат контейнера и keystream — те же, что в tools/pkg_analyzer.py
 * и в закреплённом authority tools/pkg_extract.py (sp00nznet/ps3recomp @e85647a3):
 *   - retail «finalized»: AES-128-CTR, публичная константа контейнера
 *     PS3_GPKG_KEY, счётчик = big-endian RIV + номер 16-байтового блока;
 *   - «debug» (rev 0): SHA-1-keystream из QA-digest (как RPCS3 PKGLoader).
 *
 * Юридические границы (D14): это открытие контейнера файла пользователя.
 * Подделки лицензий и обхода активации здесь нет.
 * Расшифровка SELF/NPDRM (EBOOT.BIN → EBOOT.elf, этап D8) выполняется
 * ТОЛЬКО личным .rap владельца (D17) через нативный D8-дешифратор
 * (install_iso.cpp / libia3install.so) с публичными константами RPCS3 —
 * тем же кодом, что и в CI (парный тест tools/test_self_npdrm.py).
 */
public final class PkgInstaller {

    static {
        // D8-дешифратор SELF/NPDRM (общий с ледяным Installer, тот же код
        // проходит самотест ia3tool selftest и парный тест на CI).
        System.loadLibrary("ia3install");
    }

    /**
     * D8: EBOOT.BIN (NPDRM SELF) → EBOOT.elf. keysText — публичные константы
     * (ContrastGame.SELF_KEYS_TEXT), rap — личный .rap владельца, ровно
     * 16 байт (D17). Коды: 0 = успех; 12 = нет SELF-ключа; 13 = расшифровка
     * не дала корректный ELF (неверный пароль/лицензия); 17 = NPDRM-цепочке
     * не хватает ключа; прочие — ошибки чтения/записи.
     */
    private static native int decryptSelfFile(String inPath, String outPath,
                                              String keysText, byte[] rap);

    /**
     * D21: вывод RIF-ключа (rap_to_rif) из личного .rap в 16 сырых байт.
     * Рантайм берёт его для EDAT licence 1/2 ($PS3_RIF_KEY / exdata).
     */
    private static native int writeRifkeyFile(String keysText, byte[] rap,
                                              String outPath);

    /** RIF-ключ владельца: files/exdata/<content id>.rifkey (16 байт, 0600). */
    public static File rifkeyFile(File gameDir) {
        return new File(gameDir.getParentFile(),
                "exdata/" + ContrastGame.CONTENT_ID + ".rifkey");
    }

    /** Сохранённый .rap владельца: files/exdata/<content id>.rap (16 сырых байт). */
    public static File rapFile(File gameDir) {
        return new File(gameDir.getParentFile(),
                "exdata/" + ContrastGame.CONTENT_ID + ".rap");
    }

    private static byte[] readRapBytes(File f) {
        if (f == null || !f.isFile() || f.length() != 16) return null;
        try {
            java.io.FileInputStream in = new java.io.FileInputStream(f);
            try {
                byte[] buf = new byte[16];
                int n = 0, got;
                while (n < 16 && (got = in.read(buf, n, 16 - n)) > 0) n += got;
                return n == 16 ? buf : null;
            } finally {
                in.close();
            }
        } catch (Exception e) {
            return null;
        }
    }

    /**
     * D23: синхронная гарантия RIF-ключа ДО старта libmain (блокирующая, мгновенная).
     *
     * Контраст умирал чёрным экраном именно здесь: ключ сводился асинхронно и
     * только из PLAY лаунчера, а старт напрямую (недавние/повтор) шёл в слепую —
     * EDAT-слой честно отказывал, игра читала шифротекст как конфиг и падала на
     * собственном OOM-гарде. Теперь старт игры сам доводит ключ из сохранённого
     * .rap (тот же rap_to_rif, только ключ владельца, D17). Возвращает null,
     * если ключ на месте; иначе — причину для показа пользователю.
     */
    public static String ensureRifkeyBlocking(File gameDir) {
        try {
            File out = rifkeyFile(gameDir);
            if (out.isFile() && out.length() == 16) return null;
            byte[] rap = readRapBytes(rapFile(gameDir));
            if (rap == null) {
                return "нет пароля (RAP): откройте лаунчер, нажмите PLAY "
                        + "и введите пароль — файл .rap вашей лицензии";
            }
            //noinspection ResultOfMethodCallIgnored
            out.getParentFile().mkdirs();
            int rc = writeRifkeyFile(ContrastGame.SELF_KEYS_TEXT, rap,
                    out.getAbsolutePath());
            return rc == 0 ? null : "не удалось вывести RIF-ключ (код " + rc + ")";
        } catch (Throwable t) {
            return "ошибка RIF-ключа: " + t.getMessage();
        }
    }

    /** D21: гарантировать RIF-ключ для EDAT-файлов игры (идемпотентно). */
    public static void ensureRifkeyAsync(final File gameDir, final byte[] rap,
                                         final Listener listener) {
        final Handler main = new Handler(Looper.getMainLooper());
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    File out = rifkeyFile(gameDir);
                    if (out.isFile() && out.length() == 16) {
                        main.post(new Runnable() {
                            @Override
                            public void run() {
                                listener.onDone("RIF-ключ уже на месте.");
                            }
                        });
                        return;
                    }
                    if (rap == null || rap.length != 16) {
                        throw new IOException("нужен пароль (RAP): ровно 16 байт");
                    }
                    //noinspection ResultOfMethodCallIgnored
                    out.getParentFile().mkdirs();
                    int rc = writeRifkeyFile(ContrastGame.SELF_KEYS_TEXT, rap,
                            out.getAbsolutePath());
                    if (rc != 0) {
                        throw new IOException("не удалось вывести RIF-ключ (код " + rc + ")");
                    }
                    main.post(new Runnable() {
                        @Override
                        public void run() {
                            listener.onDone("RIF-ключ записан: EDAT игры будут расшифрованы.");
                        }
                    });
                } catch (final Exception error) {
                    main.post(new Runnable() {
                        @Override
                        public void run() {
                            listener.onError("Ошибка: " + error.getMessage());
                        }
                    });
                }
            }
        }, "rifkey").start();
    }

    /** Публичная константа контейнера retail PS3 PKG (не DRM-ключ титула). */
    static final byte[] PS3_GPKG_KEY = hex("2e7b71d7c9c9a14ea3221f188828b8f8");

    private static final int HEADER_SIZE = 0x80;
    private static final int ENTRY_SIZE = 0x20;
    private static final long TABLE_NAME_WINDOW = 1 << 20;
    private static final int MAX_ITEM_COUNT = 65536;
    private static final int MAX_NAME_BYTES = 4096;

    /** Запись таблицы PKG. */
    public static final class Entry {
        public final String name;
        final long fileOffset, fileSize;

        Entry(String name, long fileOffset, long fileSize) {
            this.name = name;
            this.fileOffset = fileOffset;
            this.fileSize = fileSize;
        }
    }

    /** Результат разбора контейнера. */
    public static final class PkgInfo {
        public int revision, pkgType, itemCount;
        public long totalSize, dataOffset, dataSize, pkgSize;
        public String contentId, keystream, displayName;
        public final ArrayList<Entry> entries = new ArrayList<>();
        public final Map<String, String> paramSfo = new HashMap<>();
        public String titleId, title, appVer;
        public int unsafeNames;
    }

    /** Колбэки фоновой установки; все вызовы — на главном потоке. */
    public interface Listener {
        void onPhase(String message);

        void onProgress(long done, long total);

        void onDone(String summary);

        void onError(String message);
    }

    private final FileChannel channel;
    private final long dataOffset, dataSize;
    private final byte[] riv, qa;
    private String kind;

    private PkgInstaller(FileChannel channel, long dataOffset, long dataSize,
                         byte[] riv, byte[] qa) {
        this.channel = channel;
        this.dataOffset = dataOffset;
        this.dataSize = dataSize;
        this.riv = riv;
        this.qa = qa;
    }

    // ---- чтение и keystream ------------------------------------------------

    private void readAt(long position, byte[] out) throws IOException {
        int got = 0;
        while (got < out.length) {
            int n = channel.read(ByteBuffer.wrap(out, got, out.length - got),
                    position + got);
            if (n < 0) {
                throw new IOException("PKG обрезан: не хватает байт на позиции " + position);
            }
            got += n;
        }
    }

    /** Keystream блоков [startBlock, startBlock+nblocks); seekable по блокам. */
    private static byte[] keystream(String kind, byte[] riv, byte[] qa,
                                    long startBlock, int nblocks) throws Exception {
        byte[] out = new byte[nblocks * 16];
        if ("finalized".equals(kind)) {
            byte[] counter = riv.clone();
            addCounter(counter, startBlock);
            for (int i = 0; i < nblocks; i++) {
                System.arraycopy(counter, 0, out, i * 16, 16);
                incrementCounter(counter);
            }
            Cipher ecb = Cipher.getInstance("AES/ECB/NoPadding");
            ecb.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(PS3_GPKG_KEY, "AES"));
            return ecb.doFinal(out);
        }
        if (!"debug".equals(kind)) {
            throw new IOException("неизвестный keystream: " + kind);
        }
        // debug: SHA-1 по 0x40-байтовому блоку из QA-digest (RPCS3 PKGLoader)
        MessageDigest sha1 = MessageDigest.getInstance("SHA-1");
        for (int i = 0; i < nblocks; i++) {
            byte[] block = new byte[0x40];
            System.arraycopy(qa, 0, block, 0x00, 8);
            System.arraycopy(qa, 0, block, 0x08, 8);
            System.arraycopy(qa, 8, block, 0x10, 8);
            System.arraycopy(qa, 8, block, 0x18, 8);
            long index = startBlock + i;
            for (int b = 0; b < 8; b++) {
                block[0x38 + b] = (byte) (index >>> (56 - 8 * b));
            }
            byte[] digest = sha1.digest(block);
            System.arraycopy(digest, 0, out, i * 16, 16);
        }
        return out;
    }

    /** counter += value (128-битный big-endian счётчик). */
    private static void addCounter(byte[] counter, long value) {
        long carry = value;
        for (int i = 15; i >= 0 && carry != 0; i--) {
            long sum = (counter[i] & 0xFFL) + (carry & 0xFFL);
            counter[i] = (byte) sum;
            carry = (carry >>> 8) + (sum >>> 8);
        }
    }

    private static void incrementCounter(byte[] counter) {
        for (int i = 15; i >= 0; i--) {
            if (++counter[i] != 0) {
                break;
            }
        }
    }

    private byte[] decryptRange(String useKind, long start, int length) throws Exception {
        if (length <= 0) {
            return new byte[0];
        }
        long block = start / 16;
        int inner = (int) (start % 16);
        int nblocks = (int) ((inner + length + 15) / 16);
        byte[] chunk = new byte[nblocks * 16];
        readAt(dataOffset + block * 16, chunk);
        byte[] ks = keystream(useKind, riv, qa, block, nblocks);
        byte[] out = new byte[length];
        for (int i = 0; i < length; i++) {
            out[i] = (byte) (chunk[inner + i] ^ ks[inner + i]);
        }
        return out;
    }

    private byte[] readEntryRange(Entry entry, long offset, int length) throws Exception {
        return decryptRange(kind, entry.fileOffset + offset, length);
    }

    // ---- заголовок и таблица ------------------------------------------------

    private static PkgInfo parseHeader(FileChannel channel, long fileSize) throws IOException {
        byte[] header = new byte[HEADER_SIZE];
        readAll(channel, header, 0);
        if (header[0] != 0x7F || header[1] != 'P' || header[2] != 'K' || header[3] != 'G') {
            throw new IOException("файл не является PS3 PKG (нет магии 7F 'PKG')");
        }
        PkgInfo info = new PkgInfo();
        info.revision = be16(header, 4);
        info.pkgType = be16(header, 6);
        if (info.pkgType == 2) {
            throw new IOException("PSP/PS1-Classic PKG (pkg_type=2) не поддерживаются");
        }
        info.itemCount = be32(header, 0x14);
        info.totalSize = be64(header, 0x18);
        info.dataOffset = be64(header, 0x20);
        info.dataSize = be64(header, 0x28);
        int cidEnd = 0x30;
        while (cidEnd < 0x60 && header[cidEnd] != 0) {
            cidEnd++;
        }
        info.contentId = new String(header, 0x30, cidEnd - 0x30, StandardCharsets.US_ASCII);
        info.pkgSize = fileSize;
        if (info.itemCount <= 0 || info.itemCount > MAX_ITEM_COUNT) {
            throw new IOException("подозрительное число записей PKG: " + info.itemCount);
        }
        if (info.dataOffset < HEADER_SIZE || info.dataSize < (long) info.itemCount * ENTRY_SIZE) {
            throw new IOException("data-область PKG меньше таблицы записей");
        }
        if (fileSize < info.dataOffset + info.dataSize) {
            throw new IOException("PKG обрезан: файл " + fileSize + " байт, data-область требует "
                    + (info.dataOffset + info.dataSize) + " (не докачан?)");
        }
        return info;
    }

    private static void readAll(FileChannel channel, byte[] out, long position) throws IOException {
        int got = 0;
        while (got < out.length) {
            int n = channel.read(ByteBuffer.wrap(out, got, out.length - got), position + got);
            if (n < 0) {
                throw new IOException("файл обрезан");
            }
            got += n;
        }
    }

    /** Расшифровать таблицу записей; keystream определяется автоматически. */
    private ArrayList<Entry> parseTable(int itemCount, int revision) throws Exception {
        long base = (long) itemCount * ENTRY_SIZE;
        long[] windows = {
                Math.min(dataSize, base + TABLE_NAME_WINDOW),
                Math.min(dataSize, base + TABLE_NAME_WINDOW * 16),
        };
        String primary = revision == 0 ? "debug" : "finalized";
        String secondary = revision == 0 ? "finalized" : "debug";
        for (String candidate : new String[]{primary, secondary}) {
            for (long window : windows) {
                ArrayList<Entry> parsed =
                        tryParseTable(candidate, itemCount, (int) window);
                if (parsed != null) {
                    kind = candidate;
                    return parsed;
                }
            }
        }
        throw new IOException("таблица файлов PKG не расшифровалась ни одним известным keystream");
    }

    private ArrayList<Entry> tryParseTable(String candidate, int itemCount, int window) {
        try {
            byte[] blob = decryptRange(candidate, 0, window);
            ArrayList<Entry> list = new ArrayList<>();
            for (int i = 0; i < itemCount; i++) {
                if ((long) (i + 1) * ENTRY_SIZE > blob.length) {
                    return null;
                }
                int row = i * ENTRY_SIZE;
                int nameOffset = be32(blob, row);
                int nameSize = be32(blob, row + 4);
                long fileOffset = be64(blob, row + 8);
                long fileSize = be64(blob, row + 0x10);
                if (nameSize <= 0 || nameSize > MAX_NAME_BYTES) {
                    return null;
                }
                if ((long) nameOffset + nameSize > blob.length) {
                    return null;
                }
                if (fileSize > 0 && fileOffset + fileSize > dataSize) {
                    return null;
                }
                StringBuilder sb = new StringBuilder(nameSize);
                for (int b = 0; b < nameSize; b++) {
                    int ch = blob[nameOffset + b] & 0xFF;
                    if (ch < 0x20 || ch > 0x7E) {
                        return null;
                    }
                    sb.append((char) ch);
                }
                String name = sb.toString();
                if (name.trim().isEmpty()) {
                    return null;
                }
                list.add(new Entry(name, fileOffset, fileSize));
            }
            return list;
        } catch (Exception failed) {
            return null;
        }
    }

    // ---- публичное API --------------------------------------------------------

    /**
     * Быстрый разбор контейнера: заголовок, таблица файлов, PARAM.SFO.
     * Файл читается по позициям через SAF fd; ничего не пишется на диск.
     */
    public static PkgInfo inspect(Context ctx, Uri uri, String displayName) throws IOException {
        ParcelFileDescriptor pfd = ctx.getContentResolver().openFileDescriptor(uri, "r");
        if (pfd == null) {
            throw new IOException("SAF не дал дескриптор файла");
        }
        FileInputStream fis = null;
        try {
            fis = new FileInputStream(pfd.getFileDescriptor());
            FileChannel channel = fis.getChannel();
            PkgInfo info = parseHeader(channel, channel.size());
            info.displayName = displayName;
            byte[] header = new byte[HEADER_SIZE];
            readAll(channel, header, 0);
            byte[] riv = new byte[16];
            byte[] qa = new byte[16];
            System.arraycopy(header, 0x70, riv, 0, 16);
            System.arraycopy(header, 0x60, qa, 0, 16);
            PkgInstaller installer = new PkgInstaller(channel, info.dataOffset,
                    info.dataSize, riv, qa);
            ArrayList<Entry> table = installer.parseTable(info.itemCount, info.revision);
            info.entries.addAll(table);
            info.keystream = installer.kind;
            for (Entry entry : table) {
                String[] parts = safeEntryParts(entry.name);
                if (parts == null) {
                    info.unsafeNames++;
                    continue;
                }
                if (entry.fileSize > 0 && join(parts).equalsIgnoreCase("PARAM.SFO")) {
                    byte[] sfo = installer.readEntryRange(entry, 0,
                            (int) Math.min(entry.fileSize, 1 << 20));
                    parseParamSfo(sfo, info.paramSfo);
                    break;
                }
            }
            info.titleId = info.paramSfo.get("TITLE_ID");
            info.title = info.paramSfo.get("TITLE");
            info.appVer = info.paramSfo.get("APP_VER");
            return info;
        } catch (IOException err) {
            throw err;
        } catch (Exception err) {
            throw new IOException("разбор PKG не удался: " + err.getMessage(), err);
        } finally {
            if (fis != null) {
                try {
                    fis.close();
                } catch (Exception ignored) {
                }
            }
            try {
                pfd.close();
            } catch (Exception ignored) {
            }
        }
    }

    /**
     * Мгновенные проверки выбранного файла против ожиданий Contrast.
     * Возвращает список проблем; пустой список = файл принят.
     */
    public static List<String> quickVerify(PkgInfo info) {
        List<String> problems = new ArrayList<>();
        if (info.pkgType != 1) {
            problems.add("это не PS3 PKG (тип " + info.pkgType + ")");
        }
        if (!ContrastGame.CONTENT_ID.equals(info.contentId)) {
            problems.add("Content ID «" + info.contentId + "» — не Contrast ("
                    + ContrastGame.CONTENT_ID + ")");
        }
        if (info.pkgSize != ContrastGame.PKG_SIZE_BYTES) {
            problems.add("размер " + info.pkgSize + " байт вместо "
                    + ContrastGame.PKG_SIZE_BYTES + " — файл обрезан или другой версии");
        }
        if (info.titleId == null || !ContrastGame.TITLE_ID.equalsIgnoreCase(info.titleId)) {
            problems.add("Title ID «" + info.titleId + "» — не " + ContrastGame.TITLE_ID);
        }
        boolean hasEboot = false;
        for (Entry entry : info.entries) {
            String[] parts = safeEntryParts(entry.name);
            if (parts != null && join(parts).equalsIgnoreCase("USRDIR/EBOOT.BIN")) {
                hasEboot = true;
                break;
            }
        }
        if (!hasEboot) {
            problems.add("в контейнере нет USRDIR/EBOOT.BIN");
        }
        return problems;
    }

    /**
     * Фоновая установка: (опционально) MD5 всего PKG, затем извлечение всех
     * безопасных записей в dest с возобновлением (install-state.json).
     */
    public static void installAsync(final Context ctx, final Uri uri, final File dest,
                                    final boolean verifyMd5, final Listener listener) {
        final Handler main = new Handler(Looper.getMainLooper());
        new Thread(new Runnable() {
            @Override
            public void run() {
                String error = null;
                String summary = null;
                ParcelFileDescriptor pfd = null;
                FileInputStream fis = null;
                try {
                    pfd = ctx.getContentResolver().openFileDescriptor(uri, "r");
                    if (pfd == null) {
                        throw new IOException("SAF не дал дескриптор файла");
                    }
                    fis = new FileInputStream(pfd.getFileDescriptor());
                    FileChannel channel = fis.getChannel();
                    PkgInfo info = parseHeader(channel, channel.size());
                    byte[] header = new byte[HEADER_SIZE];
                    readAll(channel, header, 0);
                    byte[] riv = new byte[16];
                    byte[] qa = new byte[16];
                    System.arraycopy(header, 0x70, riv, 0, 16);
                    System.arraycopy(header, 0x60, qa, 0, 16);
                    PkgInstaller installer = new PkgInstaller(channel, info.dataOffset,
                            info.dataSize, riv, qa);

                    if (verifyMd5) {
                        postPhase(main, listener, "Проверяю целостность файла (MD5)…");
                        String md5 = md5File(channel, main, listener, info.pkgSize);
                        if (!ContrastGame.PKG_FILE_MD5.equalsIgnoreCase(md5)) {
                            throw new IOException("MD5 " + md5 + " не совпадает с "
                                    + ContrastGame.PKG_FILE_MD5 + " — файл повреждён или не тот");
                        }
                    }

                    postPhase(main, listener, "Читаю таблицу файлов…");
                    ArrayList<Entry> table = installer.parseTable(info.itemCount, info.revision);

                    if (!dest.isDirectory() && !dest.mkdirs()) {
                        throw new IOException("не удалось создать каталог " + dest);
                    }
                    File stateFile = new File(dest.getParentFile(), "install-state.json");
                    JSONObject state = readState(stateFile);

                    long totalBytes = 0;
                    for (Entry entry : table) {
                        totalBytes += entry.fileSize;
                    }
                    final long grandTotal = totalBytes;
                    long doneBytes = 0;
                    int written = 0, skipped = 0, unsafe = 0;
                    byte[] buffer = new byte[1 << 20];

                    for (Entry entry : table) {
                        String[] parts = safeEntryParts(entry.name);
                        if (parts == null) {
                            unsafe++;
                            continue;
                        }
                        String relative = join(parts);
                        File out = new File(dest, relative);
                        if (entry.fileSize == 0) {
                            //noinspection ResultOfMethodCallIgnored
                            out.mkdirs();
                            continue;
                        }
                        JSONObject prev = state.optJSONObject(relative);
                        if (prev != null && prev.optLong("size") == entry.fileSize
                                && out.isFile() && out.length() == entry.fileSize) {
                            doneBytes += entry.fileSize;
                            skipped++;
                            continue; // уже готово — не перерабатываем
                        }
                        postPhase(main, listener, "Извлекаю " + relative + "…");
                        File tmp = new File(out.getAbsolutePath() + ".tmp");
                        File parent = out.getParentFile();
                        if (parent != null && !parent.isDirectory() && !parent.mkdirs()) {
                            throw new IOException("не удалось создать " + parent);
                        }
                        MessageDigest sha256 = MessageDigest.getInstance("SHA-256");
                        FileOutputStream fos = new FileOutputStream(tmp);
                        long offset = 0;
                        try {
                            while (offset < entry.fileSize) {
                                int step = (int) Math.min(buffer.length, entry.fileSize - offset);
                                byte[] chunk = installer.readEntryRange(entry, offset, step);
                                fos.write(chunk);
                                sha256.update(chunk);
                                offset += step;
                                doneBytes += step;
                                final long progress = doneBytes;
                                main.post(new Runnable() {
                                    @Override
                                    public void run() {
                                        listener.onProgress(progress, grandTotal);
                                    }
                                });
                            }
                        } finally {
                            fos.close();
                        }
                        if (!tmp.renameTo(out)) {
                            //noinspection ResultOfMethodCallIgnored
                            out.delete();
                            if (!tmp.renameTo(out)) {
                                throw new IOException("не удалось сохранить " + relative);
                            }
                        }
                        JSONObject record = new JSONObject();
                        record.put("size", entry.fileSize);
                        record.put("sha256", hex(sha256.digest()));
                        state.put(relative, record);
                        writeState(stateFile, state);
                        written++;
                    }
                    summary = "Готово: извлечено " + written + " файлов, пропущено "
                            + skipped + " (уже готовы)" + (unsafe > 0
                            ? ", небезопасных имён пропущено: " + unsafe : "")
                            + ". Нажмите PLAY и введите пароль (RAP) для расшифровки EBOOT.";
                } catch (Throwable t) {
                    error = t.getMessage() == null ? t.toString() : t.getMessage();
                } finally {
                    if (fis != null) {
                        try {
                            fis.close();
                        } catch (Exception ignored) {
                        }
                    }
                    if (pfd != null) {
                        try {
                            pfd.close();
                        } catch (Exception ignored) {
                        }
                    }
                }
                final String err = error;
                final String ok = summary;
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        if (err != null) {
                            listener.onError(err);
                        } else {
                            listener.onDone(ok);
                        }
                    }
                });
            }
        }, "contrast-install").start();
    }

    private static void postPhase(Handler main, final Listener listener, final String text) {
        main.post(new Runnable() {
            @Override
            public void run() {
                listener.onPhase(text);
            }
        });
    }

    private static String md5File(FileChannel channel, Handler main, final Listener listener,
                                  long fileSize) throws Exception {
        MessageDigest md5 = MessageDigest.getInstance("MD5");
        byte[] buffer = new byte[1 << 20];
        long done = 0;
        while (done < fileSize) {
            int step = (int) Math.min(buffer.length, fileSize - done);
            ByteBuffer buf = ByteBuffer.wrap(buffer, 0, step);
            int got = 0;
            while (got < step) {
                int n = channel.read(buf, done + got);
                if (n < 0) {
                    throw new IOException("PKG обрезан во время MD5");
                }
                got += n;
            }
            md5.update(buffer, 0, step);
            done += step;
            final long progress = done;
            final long total = fileSize;
            main.post(new Runnable() {
                @Override
                public void run() {
                    listener.onProgress(progress, total);
                }
            });
        }
        return hex(md5.digest()).toUpperCase(Locale.ROOT);
    }

    private static JSONObject readState(File file) {
        try {
            FileInputStream in = new FileInputStream(file);
            byte[] data = new byte[(int) file.length()];
            int got = 0;
            while (got < data.length) {
                int n = in.read(data, got, data.length - got);
                if (n < 0) {
                    break;
                }
                got += n;
            }
            in.close();
            return new JSONObject(new String(data, 0, got, StandardCharsets.UTF_8));
        } catch (Exception missing) {
            return new JSONObject();
        }
    }

    private static void writeState(File file, JSONObject state) throws Exception {
        File tmp = new File(file.getAbsolutePath() + ".tmp");
        FileOutputStream out = new FileOutputStream(tmp);
        out.write(state.toString(2).getBytes(StandardCharsets.UTF_8));
        out.close();
        if (!tmp.renameTo(file)) {
            //noinspection ResultOfMethodCallIgnored
            file.delete();
            if (!tmp.renameTo(file)) {
                throw new IOException("не удалось записать install-state.json");
            }
        }
    }

    // ---- имена, PARAM.SFO, мелочи ---------------------------------------------

    /**
     * Безопасные компоненты имени записи или null для враждебных имён
     * («..», абсолютные пути, буквы дисков) — как в tools/pkg_analyzer.py.
     */
    static String[] safeEntryParts(String name) {
        String raw = name.replace('\\', '/');
        if (raw.startsWith("/")) {
            return null;
        }
        String[] split = raw.split("/");
        List<String> parts = new ArrayList<>();
        for (String part : split) {
            String p = part.trim();
            if (p.isEmpty() || p.equals(".")) {
                continue;
            }
            if (p.equals("..") || p.contains(":")) {
                return null;
            }
            parts.add(p);
        }
        return parts.isEmpty() ? null : parts.toArray(new String[0]);
    }

    private static String join(String[] parts) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < parts.length; i++) {
            if (i > 0) {
                sb.append('/');
            }
            sb.append(parts[i]);
        }
        return sb.toString();
    }

    /** PARAM.SFO (PSF LE) → map; формат записей 16 байт, как в iso_analyzer.py. */
    static void parseParamSfo(byte[] data, Map<String, String> out) {
        if (data.length < 0x14 || data[0] != 0 || data[1] != 'P' || data[2] != 'S' || data[3] != 'F') {
            return;
        }
        int keyStart = le32(data, 0x08);
        int dataStart = le32(data, 0x0C);
        int count = le32(data, 0x10);
        if (keyStart > data.length || dataStart > data.length) {
            return;
        }
        for (int i = 0; i < count; i++) {
            int entry = 0x14 + i * 0x10;
            if (entry + 0x10 > data.length) {
                return;
            }
            int keyOff = le16(data, entry);
            int type = le16(data, entry + 2);
            int valueLen = le32(data, entry + 4);
            int valueOff = le32(data, entry + 0x0C);
            int keyPos = keyStart + keyOff;
            if (keyPos < 0 || keyPos >= data.length) {
                continue;
            }
            int keyEnd = keyPos;
            while (keyEnd < data.length && data[keyEnd] != 0) {
                keyEnd++;
            }
            String key = new String(data, keyPos, keyEnd - keyPos, StandardCharsets.US_ASCII);
            int valuePos = dataStart + valueOff;
            if (key.isEmpty() || valuePos < 0 || valuePos + valueLen > data.length) {
                continue;
            }
            if ((type & 0x0200) != 0) {
                int end = valuePos;
                while (end < valuePos + valueLen && data[end] != 0) {
                    end++;
                }
                out.put(key, new String(data, valuePos, end - valuePos, StandardCharsets.UTF_8));
            } else if ((type & 0x0400) != 0 && valueLen == 4) {
                out.put(key, Integer.toString(le32(data, valuePos)));
            }
        }
    }

    // ---- BE/LE упаковка и hex ---------------------------------------------------

    private static int be16(byte[] b, int off) {
        return ((b[off] & 0xFF) << 8) | (b[off + 1] & 0xFF);
    }

    private static int be32(byte[] b, int off) {
        return ((b[off] & 0xFF) << 24) | ((b[off + 1] & 0xFF) << 16)
                | ((b[off + 2] & 0xFF) << 8) | (b[off + 3] & 0xFF);
    }

    private static long be64(byte[] b, int off) {
        return ((long) be32(b, off) << 32) | (be32(b, off + 4) & 0xFFFFFFFFL);
    }

    private static int le16(byte[] b, int off) {
        return (b[off] & 0xFF) | ((b[off + 1] & 0xFF) << 8);
    }

    private static int le32(byte[] b, int off) {
        return (b[off] & 0xFF) | ((b[off + 1] & 0xFF) << 8)
                | ((b[off + 2] & 0xFF) << 16) | ((b[off + 3] & 0xFF) << 24);
    }

    static String hex(byte[] data) {
        StringBuilder sb = new StringBuilder(data.length * 2);
        for (byte b : data) {
            sb.append(Character.forDigit((b >> 4) & 0xF, 16));
            sb.append(Character.forDigit(b & 0xF, 16));
        }
        return sb.toString();
    }

    private static byte[] hex(String text) {
        byte[] out = new byte[text.length() / 2];
        for (int i = 0; i < out.length; i++) {
            out[i] = (byte) Integer.parseInt(text.substring(i * 2, i * 2 + 2), 16);
        }
        return out;
    }

    /** Хвост лога последнего запуска (диагностика в лаунчере). */
    static String tailLog(File logFile, int maxLines) {
        if (logFile == null || !logFile.isFile()) {
            return null;
        }
        try {
            BufferedReader reader = new BufferedReader(new InputStreamReader(
                    new FileInputStream(logFile), StandardCharsets.UTF_8));
            List<String> lines = new ArrayList<>();
            String line;
            while ((line = reader.readLine()) != null) {
                lines.add(line);
                if (lines.size() > maxLines) {
                    lines.remove(0);
                }
            }
            reader.close();
            StringBuilder sb = new StringBuilder();
            for (String s : lines) {
                sb.append(s).append('\n');
            }
            return sb.toString();
        } catch (Exception unreadable) {
            return "лог не читается: " + unreadable.getMessage();
        }
    }

    /**
     * D8-расшифровка установленного EBOOT.BIN → EBOOT.elf (D17: личный .rap
     * владельца, 16 байт). Пишет EBOOT.elf рядом с EBOOT.BIN
     * (game/PS3_GAME/USRDIR/), затем проверяет форму ELF (ia3_check_elf).
     */
    public static void decryptEbootAsync(final File gameDir, final byte[] rap,
                                         final Listener listener) {
        final Handler main = new Handler(Looper.getMainLooper());
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    if (rap == null || rap.length != 16) {
                        throw new IOException("нужен пароль (RAP): ровно 16 байт");
                    }
                    File bin = new File(gameDir, "PS3_GAME/USRDIR/EBOOT.BIN");
                    File elf = new File(gameDir, "PS3_GAME/USRDIR/EBOOT.elf");
                    if (!bin.isFile()) {
                        throw new IOException("нет " + bin.getAbsolutePath()
                                + " — сначала установите игру (SELECT GAME)");
                    }
                    // D21: RIF-ключ для EDAT игры (licence 1/2) — до дешифровки,
                    // чтобы один и тот же пароль закрыл и EBOOT, и данные.
                    File rk = rifkeyFile(gameDir);
                    //noinspection ResultOfMethodCallIgnored
                    rk.getParentFile().mkdirs();
                    int rrc = writeRifkeyFile(ContrastGame.SELF_KEYS_TEXT, rap,
                            rk.getAbsolutePath());
                    if (rrc != 0) {
                        throw new IOException("не удалось вывести RIF-ключ (код " + rrc + ")");
                    }
                    final String phase = "D8: расшифровка EBOOT.BIN → EBOOT.elf…";
                    main.post(new Runnable() { @Override public void run() { listener.onPhase(phase); } });
                    int rc = decryptSelfFile(bin.getAbsolutePath(), elf.getAbsolutePath(),
                            ContrastGame.SELF_KEYS_TEXT, rap);
                    if (rc != 0) {
                        String msg;
                        switch (rc) {
                            case 12: msg = "нет SELF-ключа для этой версии EBOOT"; break;
                            case 13: msg = "расшифровка не дала корректный ELF — неверный пароль (RAP)?"; break;
                            case 17: msg = "NPDRM-цепочке не хватает ключа (конфигурация D8)"; break;
                            default: msg = "ошибка D8-дешифратора (код " + rc + ")";
                        }
                        // EBOOT.elf пишется только атомарно (tmp → rename), при
                        // ошибке его не было и нет — прежний файл не трогаем.
                        throw new IOException(msg);
                    }
                    final String done = "EBOOT.elf готов (" + elf.length() + " байт) — игра готова к запуску.";
                    main.post(new Runnable() { @Override public void run() { listener.onDone(done); } });
                } catch (final Exception error) {
                    main.post(new Runnable() {
                        @Override
                        public void run() {
                            listener.onError("Ошибка: " + error.getMessage());
                        }
                    });
                }
            }
        }, "pkg-decrypt").start();
    }

    /** Проверка файлов игры (перехэширование по install-state.json). */
    public static void verifyInstalledAsync(final File dest, final Listener listener) {
        final Handler main = new Handler(Looper.getMainLooper());
        new Thread(new Runnable() {
            @Override
            public void run() {
                String error = null;
                String summary = null;
                try {
                    File stateFile = new File(dest.getParentFile(), "install-state.json");
                    JSONObject state = readState(stateFile);
                    int ok = 0, bad = 0, missing = 0;
                    List<String> names = new ArrayList<>();
                    Iterator<String> keys = state.keys();
                    while (keys.hasNext()) {
                        names.add(keys.next());
                    }
                    for (int i = 0; i < names.size(); i++) {
                        String relative = names.get(i);
                        JSONObject record = state.optJSONObject(relative);
                        File file = new File(dest, relative);
                        postPhase(main, listener, "Проверяю " + relative + "…");
                        final long progress = i + 1;
                        final long total = names.size();
                        main.post(new Runnable() {
                            @Override
                            public void run() {
                                listener.onProgress(progress, total);
                            }
                        });
                        if (!file.isFile()) {
                            missing++;
                            continue;
                        }
                        MessageDigest sha256 = MessageDigest.getInstance("SHA-256");
                        FileInputStream in = new FileInputStream(file);
                        byte[] buffer = new byte[1 << 20];
                        int n;
                        while ((n = in.read(buffer)) > 0) {
                            sha256.update(buffer, 0, n);
                        }
                        in.close();
                        String digest = hex(sha256.digest());
                        if (record != null && digest.equalsIgnoreCase(record.optString("sha256"))) {
                            ok++;
                        } else {
                            bad++;
                        }
                    }
                    summary = "Проверка файлов: в порядке " + ok
                            + (bad > 0 ? ", повреждено " + bad : "")
                            + (missing > 0 ? ", отсутствует " + missing : "");
                    if (bad > 0 || missing > 0) {
                        error = summary + " — переустановите игру (SELECT GAME)";
                    }
                } catch (Throwable t) {
                    error = t.getMessage() == null ? t.toString() : t.getMessage();
                }
                final String err = error;
                final String doneText = summary;
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        if (err != null) {
                            listener.onError(err);
                        } else {
                            listener.onDone(doneText);
                        }
                    }
                });
            }
        }, "contrast-verify").start();
    }
}
