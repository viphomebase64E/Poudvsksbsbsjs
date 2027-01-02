package kz.inurasi.contrastport.core;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/**
 * Сенсорлық басқару раскладкасы: әр батырманың орны (экранның ені/биіктігіне
 * қатысты 0..1), мөлшері (0.5..2.0) және мөлдірлігі (0.1..1.0) жеке сақталады.
 *
 * Мәтін түрінде сақталады (SharedPreferences, экспорт файлы):
 *   contrast-pad 1
 *   id x y size alpha
 */
public final class PadConfig {

    public static final String STICK_ID = "STICK";
    public static final String HEADER = "contrast-pad 1";

    public static final float MIN_X = 0.03f;
    public static final float MAX_X = 0.97f;
    public static final float MIN_Y = 0.05f;
    public static final float MAX_Y = 0.95f;
    public static final float MIN_SIZE = 0.5f;
    public static final float MAX_SIZE = 2.0f;
    public static final float MIN_ALPHA = 0.1f;
    public static final float MAX_ALPHA = 1.0f;

    /** Бір басқару элементі. */
    public static final class Item {
        public final String id;
        public final String label;
        public final int mask;
        public final boolean stick;
        /** Негізгі радиус: экранның кіші жағының үлесі. */
        public final float baseRadius;
        public float x;
        public float y;
        public float size;
        public float alpha;

        Item(String id, String label, int mask, boolean stick, float baseRadius,
             float x, float y, float size, float alpha) {
            this.id = id;
            this.label = label;
            this.mask = mask;
            this.stick = stick;
            this.baseRadius = baseRadius;
            this.x = x;
            this.y = y;
            this.size = size;
            this.alpha = alpha;
        }

        /** Орнын 0..1 аралығында Орнату (экраннан шығып кетпеуі үшін қысылады). */
        public void moveTo(float nx, float ny) {
            x = clamp(nx, MIN_X, MAX_X);
            y = clamp(ny, MIN_Y, MAX_Y);
        }

        public void setSize(float s) {
            size = clamp(s, MIN_SIZE, MAX_SIZE);
        }

        public void setAlpha(float a) {
            alpha = clamp(a, MIN_ALPHA, MAX_ALPHA);
        }
    }

    private final List<Item> items = new ArrayList<>();

    private PadConfig() {
    }

    private void add(String id, String label, int mask, boolean stick, float baseRadius,
                     float x, float y) {
        items.add(new Item(id, label, mask, stick, baseRadius, x, y, 1f, 0.75f));
    }

    /** Әдепкі раскладка (16:9 ландшафт үшін есептелген қатысты орындар). */
    public static PadConfig defaults() {
        PadConfig c = new PadConfig();
        c.add(STICK_ID, "L", 0, true, 0.27f, 0.15f, 0.60f);

        c.add("UP", "▲", PadButtons.UP, false, 0.068f, 0.400f, 0.640f);
        c.add("DOWN", "▼", PadButtons.DOWN, false, 0.068f, 0.400f, 0.800f);
        c.add("LEFT", "◀", PadButtons.LEFT, false, 0.068f, 0.355f, 0.720f);
        c.add("RIGHT", "▶", PadButtons.RIGHT, false, 0.068f, 0.445f, 0.720f);

        c.add("TRIANGLE", "△", PadButtons.TRIANGLE, false, 0.070f, 0.860f, 0.500f);
        c.add("CROSS", "✕", PadButtons.CROSS, false, 0.070f, 0.860f, 0.700f);
        c.add("SQUARE", "□", PadButtons.SQUARE, false, 0.070f, 0.780f, 0.600f);
        c.add("CIRCLE", "○", PadButtons.CIRCLE, false, 0.070f, 0.940f, 0.600f);

        c.add("L1", "L1", PadButtons.L1, false, 0.062f, 0.340f, 0.120f);
        c.add("L2", "L2", PadButtons.L2, false, 0.062f, 0.220f, 0.120f);
        c.add("R1", "R1", PadButtons.R1, false, 0.062f, 0.780f, 0.120f);
        c.add("R2", "R2", PadButtons.R2, false, 0.062f, 0.660f, 0.120f);

        c.add("L3", "L3", PadButtons.L3, false, 0.052f, 0.060f, 0.900f);
        c.add("R3", "R3", PadButtons.R3, false, 0.052f, 0.940f, 0.900f);
        c.add("SELECT", "SELECT", PadButtons.SELECT, false, 0.050f, 0.460f, 0.930f);
        c.add("START", "START", PadButtons.START, false, 0.050f, 0.540f, 0.930f);
        return c;
    }

    public List<Item> items() {
        return Collections.unmodifiableList(items);
    }

    public Item get(String id) {
        for (Item it : items) {
            if (it.id.equals(id)) {
                return it;
            }
        }
        return null;
    }

    /** Бір элементті әдепкі күйге қайтарады. */
    public void resetItem(String id) {
        Item d = defaults().get(id);
        Item cur = get(id);
        if (d == null || cur == null) {
            return;
        }
        cur.x = d.x;
        cur.y = d.y;
        cur.size = d.size;
        cur.alpha = d.alpha;
    }

    /** Барлық элементті әдепкі күйге қайтарады. */
    public void resetAll() {
        PadConfig d = defaults();
        for (Item it : items) {
            Item src = d.get(it.id);
            if (src != null) {
                it.x = src.x;
                it.y = src.y;
                it.size = src.size;
                it.alpha = src.alpha;
            }
        }
    }

    public String serialize() {
        StringBuilder sb = new StringBuilder(HEADER).append('\n');
        for (Item it : items) {
            sb.append(it.id).append(' ')
                    .append(fmt(it.x)).append(' ')
                    .append(fmt(it.y)).append(' ')
                    .append(fmt(it.size)).append(' ')
                    .append(fmt(it.alpha)).append('\n');
        }
        return sb.toString();
    }

    /**
     * Мәтіннен оқиды. Бос немесе бұзылған жол әдепкі мәнді қалдырады,
     * белгісіз id атталып кетеді.
     */
    public static PadConfig parse(String text) {
        PadConfig c = defaults();
        if (text == null) {
            return c;
        }
        String[] lines = text.split("\\r?\\n");
        for (String raw : lines) {
            String line = raw.trim();
            if (line.isEmpty() || line.startsWith("#") || line.startsWith("contrast-pad")) {
                continue;
            }
            String[] p = line.split("\\s+");
            if (p.length != 5) {
                continue;
            }
            Item it = c.get(p[0]);
            if (it == null) {
                continue;
            }
            try {
                float x = Float.parseFloat(p[1]);
                float y = Float.parseFloat(p[2]);
                float size = Float.parseFloat(p[3]);
                float alpha = Float.parseFloat(p[4]);
                if (Float.isNaN(x) || Float.isNaN(y) || Float.isNaN(size) || Float.isNaN(alpha)) {
                    continue;
                }
                it.moveTo(x, y);
                it.setSize(size);
                it.setAlpha(alpha);
            } catch (NumberFormatException ignored) {
                // Бұзылған жол: әдепкі мән қалады.
            }
        }
        return c;
    }

    private static String fmt(float v) {
        return String.format(Locale.US, "%.4f", v);
    }

    public static float clamp(float v, float lo, float hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }
}
