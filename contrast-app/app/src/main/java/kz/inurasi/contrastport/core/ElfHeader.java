package kz.inurasi.contrastport.core;

/**
 * Декодталған PS3 EBOOT.ELF (ELF64, big-endian, PowerPC64) тақырыбын тексереді.
 * Тек метадерек оқылады: файл шифрланбайды, өзгертілмейді және сыртқа
 * жіберілмейді.
 */
public final class ElfHeader {

    public static final int SIZE = 64;

    public final int elfClass;
    public final int data;
    public final int type;
    public final int machine;
    public final long entry;
    public final int programHeaderCount;

    private ElfHeader(int elfClass, int data, int type, int machine, long entry, int programHeaderCount) {
        this.elfClass = elfClass;
        this.data = data;
        this.type = type;
        this.machine = machine;
        this.entry = entry;
        this.programHeaderCount = programHeaderCount;
    }

    /** Байттардан тақырыпты оқиды; тым қысқа болса IllegalArgumentException. */
    public static ElfHeader parse(byte[] bytes) {
        if (bytes == null || bytes.length < SIZE) {
            throw new IllegalArgumentException("ELF файлы тым қысқа: кемінде 64 байт керек");
        }
        if (bytes[0] != 0x7F || bytes[1] != 'E' || bytes[2] != 'L' || bytes[3] != 'F') {
            throw new IllegalArgumentException("Бұл ELF файл емес (0x7F 'E' 'L' 'F' табылмады)");
        }
        int elfClass = bytes[4] & 0xFF;
        int data = bytes[5] & 0xFF;
        int type = u16(bytes, 16);
        int machine = u16(bytes, 18);
        long entry = u64(bytes, 24);
        int phnum = u16(bytes, 56);
        return new ElfHeader(elfClass, data, type, machine, entry, phnum);
    }

    /** ELF64, big-endian, PowerPC64 (Cell PPU). */
    public boolean isPs3Elf() {
        return elfClass == 2 && data == 2 && machine == 21 && (type == 2 || type == 3);
    }

    public boolean hasEntry() {
        return entry != 0;
    }

    public static int u16(byte[] b, int off) {
        return ((b[off] & 0xFF) << 8) | (b[off + 1] & 0xFF);
    }

    public static long u64(byte[] b, int off) {
        long v = 0;
        for (int i = 0; i < 8; i++) {
            v = (v << 8) | (b[off + i] & 0xFFL);
        }
        return v;
    }
}
