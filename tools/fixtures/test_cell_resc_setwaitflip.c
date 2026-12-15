/*
 * Guest-facing regression fixture for the verified cellResc overlay:
 * cellRescSetWaitFlip (NID 0x0D3C22CE).  RPCS3 Modules/cellResc.cpp
 * @6868dfc2 implements the import as an unconditional no-op that returns
 * CELL_OK; the fixture pins that behavior through ppu_hle.cpp's eight-GPR
 * adapter against big-endian guest memory.  Compiled against the exact
 * patched cellResc.c from the pinned ps3recomp checkout; CELL_RESC_SOURCE is
 * supplied by tools/hle_overlays.py.
 */
#ifndef CELL_RESC_SOURCE
#error "CELL_RESC_SOURCE must name the patched cellResc.c"
#endif
#include CELL_RESC_SOURCE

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
ps3_guest_caller_fn g_ps3_guest_caller = NULL;

/* Declared locally inside cellRescSetConvertAndFlip (not at file scope) and
 * only reached from that path; SetWaitFlip never calls them. */
s32 cellGcmSetFlipCommand(u32 bufferId) { (void)bufferId; return 0; }
u32 cellGcm_display_buffer_count(void) { return 1; }

static int failures;
#define CHECK(condition, label) do { \
    if (condition) printf("[PASS] %s\n", label); \
    else { printf("[FAIL] %s\n", label); failures++; } \
} while (0)

void ppu_hle_register_all(void);

typedef uint64_t (*hle_generic)(uint64_t, uint64_t, uint64_t, uint64_t,
                                uint64_t, uint64_t, uint64_t, uint64_t);

static char s_symbol_names[64][64];
static void* s_symbol_handlers[64];
static unsigned int s_symbol_nids[64];
static int s_symbol_count;

void ps3_hle_register(unsigned int nid, const char* name, void* handler)
{
    if (name && s_symbol_count < 64) {
        snprintf(s_symbol_names[s_symbol_count], 64, "%s", name);
        s_symbol_handlers[s_symbol_count] = handler;
        s_symbol_nids[s_symbol_count] = nid;
        s_symbol_count++;
    }
}

static int registration_count_of(const char* name)
{
    int n = 0;
    for (int i = 0; i < s_symbol_count; i++)
        if (strcmp(s_symbol_names[i], name) == 0) n++;
    return n;
}

static unsigned int nid_of(const char* name)
{
    for (int i = 0; i < s_symbol_count; i++)
        if (strcmp(s_symbol_names[i], name) == 0)
            return s_symbol_nids[i];
    return 0u;
}

static void* handler_of(const char* name)
{
    for (int i = 0; i < s_symbol_count; i++)
        if (strcmp(s_symbol_names[i], name) == 0)
            return s_symbol_handlers[i];
    return NULL;
}

/* ppu_hle.cpp stores the adapter result into ctx->gpr[3]; the guest reads the
 * error code from the low 32-bit word, so the fixture compares int32_t. */
static int32_t call1(void* h, uint64_t a)
{
    hle_generic f = (hle_generic)(uintptr_t)h;
    return (int32_t)f(a, 0, 0, 0, 0, 0, 0, 0);
}

static void put32(uint32_t ea, uint32_t v) { vm_write32(ea, v); }
static uint32_t get32(uint32_t ea) { return vm_read32(ea); }

int main(void)
{
    ppu_vm_size = 0x40000;
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) return 2;
    ppu_hle_register_all();

    {
        static const char* const names[] = { "cellRescSetWaitFlip" };
        int all = 1;
        for (int i = 0; i < 1; i++)
            if (registration_count_of(names[i]) != 1 || !handler_of(names[i])) { all = 0; break; }
        CHECK(all, "cellRescSetWaitFlip has exactly one generated registration");
        CHECK(nid_of("cellRescSetWaitFlip") == 0x0D3C22CEu,
              "cellRescSetWaitFlip is registered under firmware NID 0x0D3C22CE");
    }

    {
        void* h = handler_of("cellRescSetWaitFlip");
        put32(0x3000, 0xDEADBEEFu);
        put32(0x3004, 0x11223344u);
        CHECK(call1(h, 0x3000) == 0,
              "cellRescSetWaitFlip returns CELL_OK (RPCS3 no-op)");
        CHECK(get32(0x3000) == 0xDEADBEEFu && get32(0x3004) == 0x11223344u,
              "cellRescSetWaitFlip leaves guest memory untouched");
        CHECK(call1(h, 0) == 0,
              "cellRescSetWaitFlip tolerates a NULL context");
    }

    if (failures) {
        printf("FAIL: %d cellResc check(s)\n", failures);
        return 1;
    }
    printf("PASS: cellResc SetWaitFlip firmware surface\n");
    return 0;
}
