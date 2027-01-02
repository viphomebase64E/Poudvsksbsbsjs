package kz.inurasi.contrastport.core;

/**
 * Графика баптаулары: рендер масштабы, сүзгі, FPS шектеуі, VSync және
 * FPS көрсеткіші. «key=value» мәтіні түрінде сақталады.
 */
public final class GraphicsSettings {

    /** Рендер масштабы (0.5..1.0). 1.0 = терезенің толық өлшемі. */
    public float renderScale = 1.0f;
    /** 0 = nearest, 1 = linear. */
    public int filter = 1;
    /** 0 = шектеусіз, әйтпесе 30/60/120. */
    public int fpsLimit = 60;
    public boolean vsync = true;
    public boolean showFps = true;

    public static GraphicsSettings defaults() {
        return new GraphicsSettings();
    }

    public void normalize() {
        if (renderScale < 0.5f || renderScale > 1.0f || Float.isNaN(renderScale)) {
            renderScale = 1.0f;
        }
        if (filter != 0 && filter != 1) {
            filter = 1;
        }
        if (fpsLimit != 0 && fpsLimit != 30 && fpsLimit != 60 && fpsLimit != 120) {
            fpsLimit = 60;
        }
    }

    public String serialize() {
        normalize();
        return "render_scale=" + renderScale + "\n"
                + "filter=" + filter + "\n"
                + "fps_limit=" + fpsLimit + "\n"
                + "vsync=" + (vsync ? 1 : 0) + "\n"
                + "show_fps=" + (showFps ? 1 : 0) + "\n";
    }

    public static GraphicsSettings parse(String text) {
        GraphicsSettings g = new GraphicsSettings();
        if (text == null) {
            return g;
        }
        for (String raw : text.split("\\r?\\n")) {
            String line = raw.trim();
            int eq = line.indexOf('=');
            if (eq <= 0) {
                continue;
            }
            String k = line.substring(0, eq).trim();
            String v = line.substring(eq + 1).trim();
            try {
                switch (k) {
                    case "render_scale": g.renderScale = Float.parseFloat(v); break;
                    case "filter": g.filter = Integer.parseInt(v); break;
                    case "fps_limit": g.fpsLimit = Integer.parseInt(v); break;
                    case "vsync": g.vsync = Integer.parseInt(v) != 0; break;
                    case "show_fps": g.showFps = Integer.parseInt(v) != 0; break;
                    default: break;
                }
            } catch (NumberFormatException ignored) {
                // Бұзылған жол: әдепкі мән қалады.
            }
        }
        g.normalize();
        return g;
    }
}
