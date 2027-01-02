package kz.inurasi.contrastport.core;

import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * Қолданба логы: соңғы N жолды сақтайды, мәтінге шығарады.
 * Android-қа тәуелсіз, сондықтан тесттен өтеді.
 */
public final class LogBuffer {

    private final int maxLines;
    private final ArrayDeque<String> lines = new ArrayDeque<>();
    private final SimpleDateFormat time = new SimpleDateFormat("HH:mm:ss.SSS", Locale.US);

    public LogBuffer(int maxLines) {
        if (maxLines <= 0) {
            throw new IllegalArgumentException("maxLines > 0 болуы керек");
        }
        this.maxLines = maxLines;
    }

    /** Деңгей: I (ақпарат), W (ескерту), E (қате). */
    public synchronized void add(String level, String tag, String message) {
        String stamp = time.format(new Date());
        StringBuilder sb = new StringBuilder();
        sb.append(stamp).append(' ').append(level).append('/').append(tag).append(": ");
        sb.append(message == null ? "" : message.replace('\n', ' '));
        lines.addLast(sb.toString());
        while (lines.size() > maxLines) {
            lines.removeFirst();
        }
    }

    public void info(String tag, String message) {
        add("I", tag, message);
    }

    public void warn(String tag, String message) {
        add("W", tag, message);
    }

    public void error(String tag, String message) {
        add("E", tag, message);
    }

    public synchronized List<String> lines() {
        return new ArrayList<>(lines);
    }

    public synchronized String dump() {
        StringBuilder sb = new StringBuilder();
        for (String l : lines) {
            sb.append(l).append('\n');
        }
        return sb.toString();
    }

    public synchronized int size() {
        return lines.size();
    }

    public synchronized void clear() {
        lines.clear();
    }
}
