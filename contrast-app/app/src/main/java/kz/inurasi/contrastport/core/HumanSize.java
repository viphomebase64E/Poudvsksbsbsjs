package kz.inurasi.contrastport.core;

import java.util.Locale;

/** Байт өлшемін адамға түсінікті жазбаға айналдырады (1024 негізінде). */
public final class HumanSize {

    private static final String[] UNITS = {"КБ", "МБ", "ГБ", "ТБ"};

    private HumanSize() {
    }

    public static String format(long bytes) {
        if (bytes < 0) {
            return "белгісіз";
        }
        if (bytes < 1024) {
            return bytes + " Б";
        }
        double value = bytes;
        int unit = -1;
        do {
            value /= 1024.0;
            unit++;
        } while (value >= 1024.0 && unit < UNITS.length - 1);
        return String.format(Locale.US, "%.1f %s", value, UNITS[unit]);
    }
}
