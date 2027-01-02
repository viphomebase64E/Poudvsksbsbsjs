package kz.inurasi.contrastport.core;

/**
 * Геймпад/сенсор батырмаларының битттік картасы (PS3 pad digital-битолары).
 *
 * Битт мәндері cellPad digital-режиміне сәйкес жазылған. Жауап беретін
 * ядро қосылғанда оларды SDK тақырыбымен (cellPad.h) салыстырып тексеру керек.
 *
 * Android KeyEvent кодтары тұрақты мәндер (android.view.KeyEvent), бірақ
 * бұл класс Android-қа тәуелсіз болу үшін сандармен жазылған.
 */
public final class PadButtons {

    public static final int SELECT = 0x0001;
    public static final int L3 = 0x0002;
    public static final int R3 = 0x0004;
    public static final int START = 0x0008;
    public static final int UP = 0x0010;
    public static final int RIGHT = 0x0020;
    public static final int DOWN = 0x0040;
    public static final int LEFT = 0x0080;
    public static final int L2 = 0x0100;
    public static final int R2 = 0x0200;
    public static final int L1 = 0x0400;
    public static final int R1 = 0x0800;
    public static final int TRIANGLE = 0x1000;
    public static final int CIRCLE = 0x2000;
    public static final int CROSS = 0x4000;
    public static final int SQUARE = 0x8000;

    private static final int KEY_DPAD_UP = 19;
    private static final int KEY_DPAD_DOWN = 20;
    private static final int KEY_DPAD_LEFT = 21;
    private static final int KEY_DPAD_RIGHT = 22;
    private static final int KEY_BUTTON_A = 96;
    private static final int KEY_BUTTON_B = 97;
    private static final int KEY_BUTTON_X = 99;
    private static final int KEY_BUTTON_Y = 100;
    private static final int KEY_BUTTON_L1 = 102;
    private static final int KEY_BUTTON_R1 = 103;
    private static final int KEY_BUTTON_L2 = 104;
    private static final int KEY_BUTTON_R2 = 105;
    private static final int KEY_BUTTON_THUMBL = 106;
    private static final int KEY_BUTTON_THUMBR = 107;
    private static final int KEY_BUTTON_START = 108;
    private static final int KEY_BUTTON_SELECT = 109;

    private PadButtons() {
    }

    /** Android keyCode → PS3 битт. Белгісіз код үшін 0. */
    public static int maskForKeyCode(int keyCode) {
        switch (keyCode) {
            case KEY_DPAD_UP: return UP;
            case KEY_DPAD_DOWN: return DOWN;
            case KEY_DPAD_LEFT: return LEFT;
            case KEY_DPAD_RIGHT: return RIGHT;
            case KEY_BUTTON_A: return CROSS;
            case KEY_BUTTON_B: return CIRCLE;
            case KEY_BUTTON_X: return SQUARE;
            case KEY_BUTTON_Y: return TRIANGLE;
            case KEY_BUTTON_L1: return L1;
            case KEY_BUTTON_R1: return R1;
            case KEY_BUTTON_L2: return L2;
            case KEY_BUTTON_R2: return R2;
            case KEY_BUTTON_THUMBL: return L3;
            case KEY_BUTTON_THUMBR: return R3;
            case KEY_BUTTON_START: return START;
            case KEY_BUTTON_SELECT: return SELECT;
            default: return 0;
        }
    }

    /** Батырма күйін жаңартады: down=true → бит қосылады, false → өшеді. */
    public static int withKey(int state, int keyCode, boolean down) {
        int mask = maskForKeyCode(keyCode);
        if (mask == 0) {
            return state;
        }
        return down ? (state | mask) : (state & ~mask);
    }
}
