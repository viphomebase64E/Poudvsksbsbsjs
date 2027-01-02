package kz.inurasi.contrastport.core;

import java.util.ArrayDeque;

/**
 * Қозғалмалы терезедегі FPS есептегіші. Уақыт наносекундпен беріледі,
 * сондықтан тест үшін уақытты сырттан беруге болады.
 */
public final class FpsCounter {

    private final long windowNanos;
    private final ArrayDeque<Long> frames = new ArrayDeque<>();

    public FpsCounter(long windowNanos) {
        if (windowNanos <= 0) {
            throw new IllegalArgumentException("windowNanos > 0 болуы керек");
        }
        this.windowNanos = windowNanos;
    }

    /** Кадр аяқталған уақыт (nanoTime немесе Choreographer frameTimeNanos). */
    public void onFrame(long nowNanos) {
        frames.addLast(nowNanos);
        while (!frames.isEmpty() && nowNanos - frames.peekFirst() > windowNanos) {
            frames.removeFirst();
        }
    }

    /** Терезедегі орташа FPS. Кемі 2 кадр болмаса 0. */
    public double fps() {
        if (frames.size() < 2) {
            return 0;
        }
        long span = frames.peekLast() - frames.peekFirst();
        if (span <= 0) {
            return 0;
        }
        return (frames.size() - 1) * 1_000_000_000.0 / span;
    }
}
