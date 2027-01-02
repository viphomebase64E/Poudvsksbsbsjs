package kz.inurasi.contrastport.core;

/**
 * Виртуалды стик: экрандағы ығысуды [-1..1] осьтеріне айналдырады.
 * Радиустан тыс ығысу қысқартылады, deadzone ішіндегі мән нөлге тең.
 */
public final class VirtualStick {

    private final double radius;
    private final double deadZone;

    /**
     * @param radius   стиктің максималды ығысу радиусы (пиксель), > 0
     * @param deadZone 0..1 аралығындағы өлі аймақ үлесі
     */
    public VirtualStick(double radius, double deadZone) {
        if (radius <= 0) {
            throw new IllegalArgumentException("radius > 0 болуы керек");
        }
        if (deadZone < 0 || deadZone >= 1) {
            throw new IllegalArgumentException("deadZone [0, 1) аралығында болуы керек");
        }
        this.radius = radius;
        this.deadZone = deadZone;
    }

    /** Ығысуды {x, y} жұбына айналдырады, әр компонент [-1, 1]. */
    public double[] map(double dx, double dy) {
        double dist = Math.hypot(dx, dy);
        if (dist == 0) {
            return new double[] {0, 0};
        }
        double m = Math.min(dist, radius) / radius;
        if (m < deadZone) {
            return new double[] {0, 0};
        }
        double scaled = (m - deadZone) / (1 - deadZone);
        double k = scaled / dist;
        return new double[] {dx * k, dy * k};
    }
}
