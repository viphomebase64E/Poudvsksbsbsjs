package kz.inurasi.contrastport.core;

import java.nio.charset.StandardCharsets;

/**
 * Android-сыз жұмыс істейтін тесттер. Іске қосу:
 *   javac -encoding UTF-8 -d build/classes $(find app/src/main/java/kz/inurasi/contrastport/core tests -name '*.java')
 *   java -cp build/classes kz.inurasi.contrastport.core.CoreTests
 */
public final class CoreTests {

    private static int passed = 0;
    private static int failed = 0;

    public static void main(String[] args) {
        testHeaderParses();
        testHeaderRejectsBadMagic();
        testHeaderRejectsShortInput();
        testTitleAndSize();
        testStickMapping();
        testStickDeadZone();
        testFpsCounter();
        testFpsEmptyAndWindow();
        testPadKeys();
        testLaunchGate();

        System.out.println("passed=" + passed + " failed=" + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }

    private static final String CONTENT_ID = "UP4133-NPUB31364_00-CONTRASTGAME0001";

    private static byte[] makeHeader(long totalSize) {
        byte[] h = new byte[PkgHeader.HEADER_SIZE];
        h[0] = 0x7F;
        h[1] = 'P';
        h[2] = 'K';
        h[3] = 'G';
        h[5] = 0x01;        // revision 0x0001
        h[7] = 0x01;        // type 1 = PS3
        h[0x14 + 3] = 0x10; // item_count = 16
        for (int i = 0; i < 8; i++) {
            h[0x18 + i] = (byte) (totalSize >>> (56 - 8 * i));
        }
        byte[] cid = CONTENT_ID.getBytes(StandardCharsets.US_ASCII);
        System.arraycopy(cid, 0, h, 0x30, cid.length);
        return h;
    }

    private static void testHeaderParses() {
        PkgHeader p = PkgHeader.parse(makeHeader(899578848L));
        check("header: type PS3", p.isPs3());
        check("header: revision", p.revision == 1);
        check("header: item count", p.itemCount == 16);
        check("header: total size", p.totalSize == 899578848L);
        check("header: content id", CONTENT_ID.equals(p.contentId));
    }

    private static void testHeaderRejectsBadMagic() {
        byte[] h = makeHeader(1);
        h[1] = 'X';
        check("header: bad magic rejected", throwsIae(() -> PkgHeader.parse(h)));
    }

    private static void testHeaderRejectsShortInput() {
        check("header: short input rejected", throwsIae(() -> PkgHeader.parse(new byte[10])));
        check("header: null rejected", throwsIae(() -> PkgHeader.parse(null)));
    }

    private static void testTitleAndSize() {
        PkgHeader p = PkgHeader.parse(makeHeader(100));
        check("title: NPUB31364 found", p.hasTitleId("NPUB31364"));
        check("title: other id not found", !p.hasTitleId("BLUS30001"));
        check("size: exact match", p.sizeMatches(100));
        check("size: mismatch", !p.sizeMatches(99));
        check("size: negative length", !p.sizeMatches(-1));
    }

    private static void testStickMapping() {
        VirtualStick s = new VirtualStick(100, 0.0);
        double[] r = s.map(100, 0);
        check("stick: full right", near(r[0], 1) && near(r[1], 0));
        r = s.map(-300, 0);
        check("stick: clamped left", near(r[0], -1) && near(r[1], 0));
        r = s.map(50, 50);
        double len = Math.hypot(r[0], r[1]);
        check("stick: diagonal clamped to 1", len <= 1.0 + 1e-9);
        check("stick: direction kept", near(r[0], r[1]));
        r = s.map(0, 0);
        check("stick: centre is zero", near(r[0], 0) && near(r[1], 0));
    }

    private static void testStickDeadZone() {
        VirtualStick s = new VirtualStick(100, 0.2);
        double[] r = s.map(10, 0);
        check("stick: inside deadzone is zero", near(r[0], 0) && near(r[1], 0));
        r = s.map(100, 0);
        check("stick: edge still 1 with deadzone", near(r[0], 1));
        r = s.map(60, 0);
        check("stick: deadzone rescale 0.5", near(r[0], 0.5));
        check("stick: bad radius rejected", throwsIae(() -> new VirtualStick(0, 0)));
    }

    private static void testFpsCounter() {
        FpsCounter f = new FpsCounter(1_000_000_000L);
        long step = 16_666_667L;
        for (int i = 0; i <= 120; i++) {
            f.onFrame(i * step);
        }
        check("fps: about 60", Math.abs(f.fps() - 60.0) < 0.5);
    }

    private static void testFpsEmptyAndWindow() {
        FpsCounter f = new FpsCounter(1_000_000_000L);
        check("fps: zero with no frames", f.fps() == 0);
        f.onFrame(0);
        check("fps: zero with one frame", f.fps() == 0);
        f.onFrame(500_000_000L);
        check("fps: two frames 0.5s apart = 2 fps", near(f.fps(), 2.0));
        f.onFrame(5_000_000_000L);
        check("fps: old frames dropped", f.fps() == 0);
    }

    private static void testPadKeys() {
        check("pad: A is cross", PadButtons.maskForKeyCode(96) == PadButtons.CROSS);
        check("pad: dpad up", PadButtons.maskForKeyCode(19) == PadButtons.UP);
        check("pad: unknown key is 0", PadButtons.maskForKeyCode(1) == 0);
        int s = PadButtons.withKey(0, 96, true);
        s = PadButtons.withKey(s, 19, true);
        check("pad: two keys down", s == (PadButtons.CROSS | PadButtons.UP));
        s = PadButtons.withKey(s, 96, false);
        check("pad: key up clears bit", s == PadButtons.UP);
    }

    private static void testLaunchGate() {
        PkgHeader good = PkgHeader.parse(makeHeader(500));
        GameRuntime ready = new GameRuntime() {
            public boolean isReady() { return true; }
            public String statusText() { return "ready"; }
        };
        LaunchGate.Result r1 = LaunchGate.evaluate(good, 500, "NPUB31364", new GameRuntime.NotConnected());
        check("gate: no runtime blocks play", !r1.canPlay && r1.message.contains("ядро"));
        LaunchGate.Result r2 = LaunchGate.evaluate(good, 500, "NPUB31364", ready);
        check("gate: all good allows play", r2.canPlay);
        LaunchGate.Result r3 = LaunchGate.evaluate(good, 499, "NPUB31364", ready);
        check("gate: size mismatch blocks", !r3.canPlay);
        LaunchGate.Result r4 = LaunchGate.evaluate(good, 500, "BLUS30001", ready);
        check("gate: wrong title blocks", !r4.canPlay);
        LaunchGate.Result r5 = LaunchGate.evaluate(null, 500, "NPUB31364", ready);
        check("gate: null header blocks", !r5.canPlay);
    }

    private interface Action {
        void run();
    }

    private static boolean throwsIae(Action a) {
        try {
            a.run();
            return false;
        } catch (IllegalArgumentException e) {
            return true;
        }
    }

    private static boolean near(double a, double b) {
        return Math.abs(a - b) < 1e-6;
    }

    private static void check(String name, boolean ok) {
        if (ok) {
            passed++;
        } else {
            failed++;
            System.out.println("FAIL: " + name);
        }
    }
}
