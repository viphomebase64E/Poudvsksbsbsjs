/*
 * Guest-facing regression fixture for the verified cellL10n overlay trio:
 * UCS2stoUTF8s (2AD091C6), l10n_convert_str (A298CAD2) and
 * l10n_get_converter (CC1633CC).  Compiled against the exact patched
 * cellL10n.c from the pinned ps3recomp checkout; CELL_L10N_SOURCE is
 * supplied by tools/hle_overlays.py.  Guest EAs travel through the generic
 * eight-GPR adapter exactly like ppu_hle.cpp dispatches them, and all guest
 * words are big-endian.
 */
#ifndef CELL_L10N_SOURCE
#error "CELL_L10N_SOURCE must name the patched cellL10n.c"
#endif
#include CELL_L10N_SOURCE

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

uint8_t* vm_base;
uint32_t ppu_vm_size;
int g_resv_store_active;
uint32_t g_ww_lo, g_ww_hi;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int w) { (void)a; (void)v; (void)w; }
int spu_coh_is_reserved(uint32_t a) { (void)a; return 0; }
void spu_coh_notify_write(uint32_t a) { (void)a; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}

void ppu_hle_register_all(void);
static uint32_t ucs2_registration_count, convert_str_registration_count;
static uint32_t get_converter_registration_count;
static int name_ucs2_ok, name_convert_str_ok, name_get_converter_ok;
static void* registered_ucs2;
static void* registered_convert_str;
static void* registered_get_converter;

void ps3_hle_register(unsigned int nid, const char* name, void* handler)
{
    if (nid == 0x2AD091C6u) {
        name_ucs2_ok = name && strcmp(name, "UCS2stoUTF8s") == 0;
        ucs2_registration_count++;
        registered_ucs2 = handler;
    } else if (nid == 0xA298CAD2u) {
        name_convert_str_ok = name && strcmp(name, "l10n_convert_str") == 0;
        convert_str_registration_count++;
        registered_convert_str = handler;
    } else if (nid == 0xCC1633CCu) {
        name_get_converter_ok = name && strcmp(name, "l10n_get_converter") == 0;
        get_converter_registration_count++;
        registered_get_converter = handler;
    }
}

static int failures;
#define CHECK(condition, label) do { \
    if (condition) printf("[PASS] %s\n", label); \
    else { printf("[FAIL] %s\n", label); failures++; } \
} while (0)

typedef uint64_t (*hle_generic)(uint64_t, uint64_t, uint64_t, uint64_t,
                                uint64_t, uint64_t, uint64_t, uint64_t);

/* Guest helpers: everything is big-endian on the vm store. */
static void put16(uint32_t ea, uint16_t v)
{
    vm_base[ea] = (uint8_t)(v >> 8);
    vm_base[ea + 1] = (uint8_t)v;
}
static uint16_t get16(uint32_t ea)
{
    return (uint16_t)((vm_base[ea] << 8) | vm_base[ea + 1]);
}
static void put32(uint32_t ea, uint32_t v)
{
    vm_base[ea] = (uint8_t)(v >> 24);
    vm_base[ea + 1] = (uint8_t)(v >> 16);
    vm_base[ea + 2] = (uint8_t)(v >> 8);
    vm_base[ea + 3] = (uint8_t)v;
}
static uint32_t get32(uint32_t ea)
{
    return ((uint32_t)vm_base[ea] << 24) | ((uint32_t)vm_base[ea + 1] << 16) |
           ((uint32_t)vm_base[ea + 2] << 8) | (uint32_t)vm_base[ea + 3];
}

static int64_t call_trio(void* handler, uint64_t a0, uint64_t a1, uint64_t a2,
                         uint64_t a3, uint64_t a4)
{
    hle_generic fn = (hle_generic)(uintptr_t)handler;
    return (int64_t)fn(a0, a1, a2, a3, a4, 0, 0, 0);
}

int main(void)
{
    ppu_vm_size = 0x40000;
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) {
        fprintf(stderr, "could not allocate guest fixture memory\n");
        return 2;
    }

    ppu_hle_register_all();
    CHECK(ucs2_registration_count == 1 && convert_str_registration_count == 1 &&
          get_converter_registration_count == 1 &&
          name_ucs2_ok && name_convert_str_ok && name_get_converter_ok,
          "generated runtime HLE table registers each trio NID exactly once");
    CHECK(registered_ucs2 && registered_convert_str && registered_get_converter,
          "all three trio handlers are registered symbols");

    /* --- l10n_get_converter: packs, never validates --- */
    CHECK(call_trio(registered_get_converter, 0, 3, 0, 0, 0) == 3,
          "UTF8->UCS2 converter id is the packed pair");
    CHECK(call_trio(registered_get_converter, 24, 0, 0, 0, 0) == 0x180000u,
          "CodePage 932 -> UTF8 packs as 24<<16");
    CHECK(call_trio(registered_get_converter, 5, 1, 0, 0, 0) == 0x50001u,
          "ISO-8859-1 -> UTF16 packs without validation");

    /* --- UCS2stoUTF8s: lone surrogate unit stops the conversion --- */
    {
        const uint32_t src = 0x1000, src_len = 0x1100, dst = 0x1200, dst_len = 0x1300;
        put32(src_len, 5);
        put32(dst_len, 64);
        put16(src + 0, 0x0048);   /* 'H' -> 1 byte */
        put16(src + 2, 0x0069);   /* 'i' -> 1 byte */
        put16(src + 4, 0x00E9);   /* -> 2 bytes */
        put16(src + 6, 0x4E2D);   /* -> 3 bytes */
        put16(src + 8, 0xD83D);   /* lone high surrogate -> illegal */
        int64_t rc = call_trio(registered_ucs2, src, src_len, dst, dst_len, 0);
        CHECK(rc == 1, "lone surrogate unit reports SRCIllegal");
        CHECK(get32(src_len) == 1,
              "SRCIllegal leaves the remaining unit count at the failing unit");
        CHECK(get32(dst_len) == 7,
              "SRCIllegal reports the bytes written before the failure");
        CHECK(vm_base[dst] == 'H' && vm_base[dst + 1] == 'i' &&
              vm_base[dst + 2] == 0xC3 && vm_base[dst + 3] == 0xA9 &&
              vm_base[dst + 4] == 0xE4 && vm_base[dst + 5] == 0xB8 &&
              vm_base[dst + 6] == 0xAD,
              "bytes written before the illegal unit are the expected UTF-8");
    }
    {
        const uint32_t src = 0x1400, src_len = 0x1500, dst = 0x1600, dst_len = 0x1700;
        put32(src_len, 4);
        put32(dst_len, 64);
        put16(src + 0, 0x0048);   /* 'H' */
        put16(src + 2, 0x0069);   /* 'i' */
        put16(src + 4, 0x00E9);   /* 2 bytes */
        put16(src + 6, 0x4E2D);   /* 3 bytes */
        int64_t rc = call_trio(registered_ucs2, src, src_len, dst, dst_len, 0);
        CHECK(rc == 0 && get32(dst_len) == 7 && get32(src_len) == 4,
              "UCS2stoUTF8s converts units, reports bytes, keeps src_len");
        CHECK(vm_base[dst] == 'H' && vm_base[dst + 1] == 'i' &&
              vm_base[dst + 2] == 0xC3 && vm_base[dst + 3] == 0xA9 &&
              vm_base[dst + 4] == 0xE4 && vm_base[dst + 5] == 0xB8 &&
              vm_base[dst + 6] == 0xAD,
              "multi-byte UCS-2 converts to the canonical UTF-8 bytes");
    }
    {
        /* DSTExhausted: capacity 2 bytes for a 3-byte conversion. */
        const uint32_t src = 0x1800, src_len = 0x1900, dst = 0x1A00, dst_len = 0x1B00;
        put32(src_len, 2);
        put32(dst_len, 2);
        put16(src + 0, 0x0041);   /* 'A' (1 byte) */
        put16(src + 2, 0x4E2D);   /* 3 bytes -- does not fit */
        int64_t rc = call_trio(registered_ucs2, src, src_len, dst, dst_len, 0);
        CHECK(rc == 2, "insufficient destination reports DSTExhausted");
        CHECK(get32(dst_len) == 1 && get32(src_len) == 1,
              "DSTExhausted reports bytes written and remaining units");
        CHECK(vm_base[dst] == 'A', "the fitting unit was written");
    }
    {
        const uint32_t src_len = 0x1C00, dst_len = 0x1D00;
        put32(src_len, 0);
        put32(dst_len, 99);
        int64_t rc = call_trio(registered_ucs2, 0, src_len, 0, dst_len, 0);
        CHECK(rc == 0 && get32(dst_len) == 0,
              "zero-length source converts to an empty result");
    }

    /* --- l10n_convert_str: firmware 5-arg ABI with packed cd --- */
    {
        /* UTF8(0) -> UCS2(3): cd = 0x00000003. */
        const uint32_t src = 0x2000, src_len = 0x2100, dst = 0x2200, dst_len = 0x2300;
        memcpy(vm_base + src, "A\xc3\xa9", 3);
        put32(src_len, 3);
        put32(dst_len, 64);
        int64_t rc = call_trio(registered_convert_str, 3, src, src_len, dst, dst_len);
        CHECK(rc == 0 && get32(dst_len) == 4 && get32(src_len) == 3,
              "UTF8->UCS2 string conversion reports units written");
        CHECK(get16(dst) == 0x0041 && get16(dst + 2) == 0x00E9,
              "UTF8->UCS2 produces big-endian UCS-2 units");
    }
    {
        /* UTF16(1) -> UTF8(0): cd = 0x00010000. */
        const uint32_t src = 0x2400, src_len = 0x2500, dst = 0x2600, dst_len = 0x2700;
        put16(src + 0, 0xD83D);   /* high surrogate */
        put16(src + 2, 0xDE00);   /* low surrogate -> U+1F600 */
        put32(src_len, 4);
        put32(dst_len, 64);
        int64_t rc = call_trio(registered_convert_str, 0x10000, src, src_len, dst, dst_len);
        CHECK(rc == 0 && get32(dst_len) == 4,
              "UTF16->UTF8 handles surrogate pairs");
        CHECK(vm_base[dst] == 0xF0 && vm_base[dst + 1] == 0x9F &&
              vm_base[dst + 2] == 0x98 && vm_base[dst + 3] == 0x80,
              "U+1F600 encodes to the canonical four UTF-8 bytes");
    }
    {
        /* dst == NULL: size query. */
        const uint32_t src = 0x2800, src_len = 0x2900, dst_len = 0x2B00;
        memcpy(vm_base + src, "\xe4\xb8\xad", 3);
        put32(src_len, 3);
        put32(dst_len, 12345);
        int64_t rc = call_trio(registered_convert_str, 0x00000003, src, src_len, 0, dst_len);
        CHECK(rc == 0 && get32(dst_len) == 2,
              "NULL destination reports the required byte count");
    }
    {
        /* UTF8(0) -> UTF32(2): cd = 0x00000002. */
        const uint32_t src = 0x2C00, src_len = 0x2D00, dst = 0x2E00, dst_len = 0x2F00;
        memcpy(vm_base + src, "\xe4\xb8\xad", 3);
        put32(src_len, 3);
        put32(dst_len, 64);
        int64_t rc = call_trio(registered_convert_str, 2, src, src_len, dst, dst_len);
        CHECK(rc == 0 && get32(dst_len) == 4 && get32(dst) == 0x00004E2D,
              "UTF8->UTF32 writes big-endian codepoints");
    }
    {
        /* ISO-8859-1(5) -> UTF8(0): cd = 0x00050000. */
        const uint32_t src = 0x3000, src_len = 0x3100, dst = 0x3200, dst_len = 0x3300;
        vm_base[src] = 0xE9;
        put32(src_len, 1);
        put32(dst_len, 64);
        int64_t rc = call_trio(registered_convert_str, 0x00050000, src, src_len, dst, dst_len);
        CHECK(rc == 0 && get32(dst_len) == 2 &&
              vm_base[dst] == 0xC3 && vm_base[dst + 1] == 0xA9,
              "ISO-8859-1 codepoint 0xE9 converts to UTF-8");
    }
    {
        /* DSTExhausted on a unit boundary. */
        const uint32_t src = 0x3400, src_len = 0x3500, dst = 0x3600, dst_len = 0x3700;
        memcpy(vm_base + src, "AB", 2);
        put32(src_len, 2);
        put32(dst_len, 3);      /* room for only one UCS-2 unit */
        int64_t rc = call_trio(registered_convert_str, 3, src, src_len, dst, dst_len);
        CHECK(rc == 2 && get32(dst_len) == 2,
              "DSTExhausted keeps whole units and reports bytes written");
    }
    {
        /* Unknown codepages report ConverterUnknown. */
        const uint32_t src = 0x3800, src_len = 0x3900, dst = 0x3A00, dst_len = 0x3B00;
        put32(src_len, 2);
        put32(dst_len, 64);
        int64_t rc = call_trio(registered_convert_str,
                               (24u << 16) | 0u, src, src_len, dst, dst_len);
        CHECK(rc == 3,
              "unsupported firmware codepage pair reports ConverterUnknown");
    }
    {
        /* Identity conversion copies bytes. */
        const uint32_t src = 0x3C00, src_len = 0x3D00, dst = 0x3E00, dst_len = 0x3F00;
        memcpy(vm_base + src, "ICE", 3);
        put32(src_len, 3);
        put32(dst_len, 64);
        int64_t rc = call_trio(registered_convert_str, 0, src, src_len, dst, dst_len);
        CHECK(rc == 0 && get32(dst_len) == 3 && memcmp(vm_base + dst, "ICE", 3) == 0,
              "identity conversion copies the bytes verbatim");
    }

    free(vm_base);
    if (failures) {
        fprintf(stderr, "FAIL: %d cellL10n trio check(s)\n", failures);
        return 1;
    }
    puts("PASS: cellL10n trio firmware ABI and conversion behavior");
    return 0;
}
