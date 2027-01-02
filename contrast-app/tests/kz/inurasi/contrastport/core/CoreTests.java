package kz.inurasi.contrastport.core;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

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
        testHeaderSizeFallback();
        testHumanSize();
        testLaunchGateUnknownLength();
        testElfHeader();
        testElfHeaderRejectsBadInput();
        testPadConfigDefaults();
        testPadConfigRoundTrip();
        testPadConfigClamp();
        testGraphicsSettings();
        testLogBuffer();
        testSaveArchive();
        testSaveArchiveRejectsTraversal();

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

    private static byte[] makeHeaderWithData(long dataOffset, long dataSize) {
        byte[] h = makeHeader(0);
        for (int i = 0; i < 8; i++) {
            h[0x20 + i] = (byte) (dataOffset >>> (56 - 8 * i));
            h[0x28 + i] = (byte) (dataSize >>> (56 - 8 * i));
        }
        return h;
    }

    private static void testHeaderSizeFallback() {
        PkgHeader p = PkgHeader.parse(makeHeaderWithData(0x100, 0x300));
        check("header: data offset parsed", p.dataOffset == 0x100);
        check("header: data size parsed", p.dataSize == 0x300);
        check("header: expected size from data region", p.expectedFileSize() == 0x400);
        check("header: data size match", p.sizeMatches(0x400));
        check("header: data size mismatch", !p.sizeMatches(0x3FF));
        PkgHeader none = PkgHeader.parse(makeHeader(0));
        check("header: unknown expected size", none.expectedFileSize() == -1 && !none.sizeMatches(0));
    }

    private static void testHumanSize() {
        check("size: zero bytes", "0 Б".equals(HumanSize.format(0)));
        check("size: 1023 bytes", "1023 Б".equals(HumanSize.format(1023)));
        check("size: 1 KB", "1.0 КБ".equals(HumanSize.format(1024)));
        check("size: PKG example", "857.9 МБ".equals(HumanSize.format(899578848L)));
        check("size: unknown", "белгісіз".equals(HumanSize.format(-1)));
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

    private static byte[] makeElfBytes() {
        byte[] b = new byte[ElfHeader.SIZE];
        b[0] = 0x7F;
        b[1] = 'E';
        b[2] = 'L';
        b[3] = 'F';
        b[4] = 2;           // ELFCLASS64
        b[5] = 2;           // ELFDATA2MSB (big-endian)
        b[6] = 1;           // EV_CURRENT
        b[16] = 0;
        b[17] = 2;          // ET_EXEC
        b[18] = 0;
        b[19] = 21;         // EM_PPC64
        b[24 + 5] = 1;      // entry = 0x10000 (big-endian u64 at 0x18)
        b[56] = 0;
        b[57] = 2;          // e_phnum = 2
        return b;
    }

    private static void testElfHeader() {
        ElfHeader h = ElfHeader.parse(makeElfBytes());
        check("elf: PS3 ELF64 BE PPC64", h.isPs3Elf());
        check("elf: entry", h.entry == 0x10000L);
        check("elf: has entry", h.hasEntry());
        check("elf: phnum", h.programHeaderCount == 2);
        byte[] d = makeElfBytes();
        d[17] = 3;          // ET_DYN is also accepted
        check("elf: ET_DYN accepted", ElfHeader.parse(d).isPs3Elf());
    }

    private static void testElfHeaderRejectsBadInput() {
        byte[] le = makeElfBytes();
        le[5] = 1;          // little-endian
        check("elf: rejects little-endian", !ElfHeader.parse(le).isPs3Elf());
        byte[] x86 = makeElfBytes();
        x86[19] = 62;       // EM_X86_64
        check("elf: rejects non-PPC64 machine", !ElfHeader.parse(x86).isPs3Elf());
        byte[] ppc32 = makeElfBytes();
        ppc32[4] = 1;       // ELFCLASS32
        check("elf: rejects ELF32", !ElfHeader.parse(ppc32).isPs3Elf());
        check("elf: short input throws", throwsIae(() -> ElfHeader.parse(new byte[] {1, 2, 3})));
        byte[] bad = makeElfBytes();
        bad[1] = 'X';
        check("elf: bad magic throws", throwsIae(() -> ElfHeader.parse(bad)));
    }

    private static void testLaunchGateUnknownLength() {
        PkgHeader good = PkgHeader.parse(makeHeader(500));
        GameRuntime ready = new GameRuntime() {
            public boolean isReady() { return true; }
            public String statusText() { return "ready"; }
        };
        LaunchGate.Result r = LaunchGate.evaluate(good, -1, "NPUB31364", ready);
        check("gate: unknown length blocks", !r.canPlay && r.message.contains("өлшем"));
        check("gate: unrelated key leaves state", PadButtons.withKey(PadButtons.CROSS, 1, true) == PadButtons.CROSS);
    }

    private static void testPadConfigDefaults() {
        PadConfig c = PadConfig.defaults();
        check("pad: 17 controls", c.items().size() == 17);
        check("pad: cross mask", c.get("CROSS").mask == PadButtons.CROSS);
        check("pad: stick flag", c.get(PadConfig.STICK_ID).stick && c.get(PadConfig.STICK_ID).mask == 0);
        check("pad: start mask", c.get("START").mask == PadButtons.START);
        for (PadConfig.Item it : c.items()) {
            check("pad: in range " + it.id, it.x >= PadConfig.MIN_X && it.x <= PadConfig.MAX_X
                    && it.y >= PadConfig.MIN_Y && it.y <= PadConfig.MAX_Y
                    && it.size >= PadConfig.MIN_SIZE && it.size <= PadConfig.MAX_SIZE
                    && it.alpha >= PadConfig.MIN_ALPHA && it.alpha <= PadConfig.MAX_ALPHA);
        }
    }

    private static void testPadConfigRoundTrip() {
        PadConfig c = PadConfig.defaults();
        c.get("CROSS").moveTo(0.7f, 0.8f);
        c.get("CROSS").setSize(1.5f);
        c.get("CROSS").setAlpha(0.4f);
        c.get(PadConfig.STICK_ID).setSize(0.8f);
        PadConfig p = PadConfig.parse(c.serialize());
        check("pad: roundtrip x", near(p.get("CROSS").x, 0.7));
        check("pad: roundtrip y", near(p.get("CROSS").y, 0.8));
        check("pad: roundtrip size", near(p.get("CROSS").size, 1.5));
        check("pad: roundtrip alpha", near(p.get("CROSS").alpha, 0.4));
        check("pad: roundtrip stick size", near(p.get(PadConfig.STICK_ID).size, 0.8));
        check("pad: other item default", near(p.get("TRIANGLE").size, 1.0));
        check("pad: null text defaults", near(PadConfig.parse(null).get("CROSS").x, 0.86));
        PadConfig broken = PadConfig.parse("junk\nZZZ 1 2 3 4\nCROSS a b c d\nCROSS 0.5 0.5 1.2 0.6\n");
        check("pad: broken lines ignored", near(broken.get("CROSS").x, 0.5) && near(broken.get("CROSS").size, 1.2));
    }

    private static void testPadConfigClamp() {
        PadConfig c = PadConfig.defaults();
        PadConfig.Item it = c.get("CIRCLE");
        it.moveTo(-5f, 9f);
        check("pad: clamp x", near(it.x, PadConfig.MIN_X));
        check("pad: clamp y", near(it.y, PadConfig.MAX_Y));
        it.setSize(99f);
        check("pad: clamp size", near(it.size, PadConfig.MAX_SIZE));
        it.setSize(0.01f);
        check("pad: clamp size low", near(it.size, PadConfig.MIN_SIZE));
        it.setAlpha(0f);
        check("pad: clamp alpha", near(it.alpha, PadConfig.MIN_ALPHA));
        c.resetItem("CIRCLE");
        check("pad: reset item", near(it.x, 0.94) && near(it.size, 1.0) && near(it.alpha, 0.75));
        c.resetAll();
        check("pad: reset all", near(c.get("CROSS").x, 0.86));
    }

    private static void testGraphicsSettings() {
        GraphicsSettings g = GraphicsSettings.defaults();
        check("gfx: defaults", g.renderScale == 1.0f && g.fpsLimit == 60 && g.filter == 1
                && g.vsync && g.showFps);
        g.renderScale = 0.75f;
        g.filter = 0;
        g.fpsLimit = 30;
        g.vsync = false;
        g.showFps = false;
        GraphicsSettings p = GraphicsSettings.parse(g.serialize());
        check("gfx: roundtrip", p.renderScale == 0.75f && p.filter == 0 && p.fpsLimit == 30
                && !p.vsync && !p.showFps);
        GraphicsSettings bad = GraphicsSettings.parse("render_scale=9\nfps_limit=17\nfilter=5\nvsync=x\n");
        check("gfx: normalize", bad.renderScale == 1.0f && bad.fpsLimit == 60 && bad.filter == 1 && bad.vsync);
        check("gfx: null text", GraphicsSettings.parse(null).fpsLimit == 60);
    }

    private static void testLogBuffer() {
        LogBuffer log = new LogBuffer(3);
        log.info("T", "one");
        log.warn("T", "two");
        log.error("T", "three");
        log.info("T", "four");
        check("log: capped", log.size() == 3);
        check("log: dropped oldest", !log.dump().contains("one"));
        check("log: has newest", log.dump().contains("four") && log.dump().contains("E/T: three"));
        LogBuffer one = new LogBuffer(5);
        one.info("T", "a\nb");
        check("log: newline flattened", !one.dump().contains("a\nb") && one.dump().contains("a b"));
        log.clear();
        check("log: cleared", log.size() == 0);
    }

    private static void testSaveArchive() {
        try {
            File src = Files.createTempDirectory("save-src").toFile();
            File sub = new File(src, "slot1");
            check("save: mkdir", sub.mkdirs());
            try (FileOutputStream out = new FileOutputStream(new File(src, "a.bin"))) {
                out.write(new byte[] {1, 2, 3});
            }
            try (FileOutputStream out = new FileOutputStream(new File(sub, "b.bin"))) {
                out.write(new byte[] {4, 5});
            }
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            int entries = SaveArchive.zip(src, bos);
            check("save: zip entries", entries == 3);
            File dst = Files.createTempDirectory("save-dst").toFile();
            int n = SaveArchive.unzip(new ByteArrayInputStream(bos.toByteArray()), dst);
            check("save: unzip count", n == 2);
            check("save: file a", new File(dst, "a.bin").length() == 3);
            check("save: nested file b", new File(dst, "slot1/b.bin").length() == 2);
            File empty = Files.createTempDirectory("save-empty").toFile();
            ByteArrayOutputStream eb = new ByteArrayOutputStream();
            check("save: empty dir zip", SaveArchive.zip(empty, eb) == 1);
            check("save: empty zip unzip", SaveArchive.unzip(new ByteArrayInputStream(eb.toByteArray()), dst) == 0);
        } catch (IOException e) {
            check("save: io error " + e.getMessage(), false);
        }
    }

    private static void testSaveArchiveRejectsTraversal() {
        try {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            try (ZipOutputStream zip = new ZipOutputStream(bos)) {
                zip.putNextEntry(new ZipEntry(SaveArchive.PREFIX + "../evil.txt"));
                zip.write('x');
                zip.closeEntry();
            }
            File dst = Files.createTempDirectory("save-evil").toFile();
            boolean threw = false;
            try {
                SaveArchive.unzip(new ByteArrayInputStream(bos.toByteArray()), dst);
            } catch (IOException e) {
                threw = true;
            }
            check("save: rejects path traversal", threw);
            check("save: nothing written outside", !new File(dst.getParentFile(), "evil.txt").exists());
        } catch (IOException e) {
            check("save: traversal io error " + e.getMessage(), false);
        }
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
