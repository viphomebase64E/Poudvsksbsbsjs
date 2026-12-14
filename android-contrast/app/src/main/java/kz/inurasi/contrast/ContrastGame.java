package kz.inurasi.contrast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Ожидания игры Contrast (PS3, NPUB31364) и простое хранилище настроек
 * files/contrast.ini (key=value, как iceage3.ini у базового проекта).
 *
 * Константы — параметры проверки ФАЙЛА ПОЛЬЗОВАТЕЛЯ, а не игровой контент.
 * Игровые данные в APK не входят.
 *
 * ВАЖНО про «md5»: поле pkg_md5 в config/contrast.json — это rap-password
 * (hex .rap-лицензии «прошлой версии»), а НЕ дайджест PKG (см. tools/
 * pkg_analyzer.py: «МД5 прошлой версии — это пароль лицензии (.rap)»).
 * Дайджест самого файла — наблюдение: DE70FEE391D22C9CD7F2BA61043E662B,
 * наблюден на эталонном PKG в CI (md5-гейт NPUB31364) и на устройстве.
 * Ранее здесь стоял rap-password — установка отклоняла ПРАВИЛЬНЫЙ файл
 * («MD5 DE70… не совпадает с D9CF…»); константа ниже — дайджест ФАЙЛА.
 */
public final class ContrastGame {
    public static final String TITLE_ID = "NPUB31364";
    public static final String CONTENT_ID = "UP4133-NPUB31364_00-CONTRASTGAME0001";
    public static final long PKG_SIZE_BYTES = 899578848L;
    public static final String PKG_FILE_MD5 = "DE70FEE391D22C9CD7F2BA61043E662B";

    private ContrastGame() {
    }

    /** Ключи и подписи строк настроек. Значения пишутся в contrast.ini. */
    public static final String INI_FILE = "contrast.ini";

    public static String get(File ini, String key, String fallback) {
        for (String line : readLines(ini)) {
            int eq = line.indexOf('=');
            if (eq > 0 && line.substring(0, eq).trim().equals(key)) {
                return line.substring(eq + 1).trim();
            }
        }
        return fallback;
    }

    public static void set(File ini, String key, String value) {
        List<String> lines = readLines(ini);
        List<String> out = new ArrayList<>();
        boolean replaced = false;
        for (String line : lines) {
            int eq = line.indexOf('=');
            if (eq > 0 && line.substring(0, eq).trim().equals(key)) {
                out.add(key + "=" + value);
                replaced = true;
            } else if (!line.trim().isEmpty()) {
                out.add(line);
            }
        }
        if (!replaced) {
            out.add(key + "=" + value);
        }
        try {
            FileOutputStream stream = new FileOutputStream(ini);
            StringBuilder sb = new StringBuilder();
            for (String line : out) {
                sb.append(line).append('\n');
            }
            stream.write(sb.toString().getBytes(StandardCharsets.UTF_8));
            stream.close();
        } catch (IOException ignored) {
        }
    }

    private static List<String> readLines(File ini) {
        List<String> lines = new ArrayList<>();
        if (ini == null || !ini.isFile()) {
            return lines;
        }
        try {
            FileInputStream in = new FileInputStream(ini);
            byte[] data = new byte[(int) ini.length()];
            int got = 0;
            while (got < data.length) {
                int n = in.read(data, got, data.length - got);
                if (n < 0) {
                    break;
                }
                got += n;
            }
            in.close();
            for (String line : new String(data, 0, got, StandardCharsets.UTF_8).split("\n")) {
                lines.add(line.trim());
            }
        } catch (IOException ignored) {
        }
        return lines;
    }
}
