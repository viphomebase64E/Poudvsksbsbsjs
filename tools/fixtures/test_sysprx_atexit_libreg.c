/*
 * Guest-facing regression fixture for the verified sysPrxForUser overlay:
 * _sys_process_atexitspawn (NID 0x2C847572), _sys_process_at_Exitspawn
 * (NID 0x96328741) and sys_prx_register_library (NID 0x42B23552).
 * RPCS3 Modules/sysPrxForUser.cpp @6868dfc2 stores the atexit hook in a
 * vm::gvar guest variable only when the slot is still empty; lv2 sys_prx.cpp
 * @6868dfc2 validates the library pointer with vm::check_addr and fails with
 * CELL_EFAULT before anything else.  The fixture pins both contracts through
 * ppu_hle.cpp's eight-GPR adapter against big-endian guest memory.  Compiled
 * against the exact patched sysPrxForUser.c from the pinned ps3recomp
 * checkout; CELL_SYSPRX_SOURCE is supplied by tools/hle_overlays.py.
 */
#ifndef CELL_SYSPRX_SOURCE
#error "CELL_SYSPRX_SOURCE must name the patched sysPrxForUser.c"
#endif
#include CELL_SYSPRX_SOURCE

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

uint8_t* vm_base;
uint32_t ppu_vm_size;
uint32_t ppu_hle_inject_base = 0x03000000u;
int g_resv_store_active;
uint32_t g_ww_lo, g_ww_hi;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int w) { (void)a; (void)v; (void)w; }
int spu_coh_is_reserved(uint32_t a) { (void)a; return 0; }
void spu_coh_notify_write(uint32_t a) { (void)a; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
ps3_guest_caller_fn g_ps3_guest_caller = NULL;

void ppu_hle_register_all(void);

static int failures;
#define CHECK(condition, label) do { \
    if (condition) printf("[PASS] %s\n", label); \
    else { printf("[FAIL] %s\n", label); failures++; } \
} while (0)

typedef uint64_t (*hle_generic)(uint64_t, uint64_t, uint64_t, uint64_t,
                                uint64_t, uint64_t, uint64_t, uint64_t);

static char s_symbol_names[256][64];
static void* s_symbol_handlers[256];
static unsigned int s_symbol_nids[256];
static int s_symbol_count;

void ps3_hle_register(unsigned int nid, const char* name, void* handler)
{
    if (name && s_symbol_count < 256) {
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
    ppu_vm_size = 0x04000000;          /* covers the inject area at 0x03000000 */
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) return 2;
    ppu_hle_register_all();

    {
        static const char* const names[] = {
            "_sys_process_atexitspawn", "_sys_process_at_Exitspawn",
            "sys_prx_register_library",
        };
        static const unsigned int nids[] = {
            0x2C847572u, 0x96328741u, 0x42B23552u,
        };
        int all = 1;
        for (int i = 0; i < 3; i++)
            if (registration_count_of(names[i]) != 1 || !handler_of(names[i])
                || nid_of(names[i]) != nids[i]) { all = 0; break; }
        CHECK(all, "the three sysPrxForUser handlers have exactly one "
                   "generated registration under their firmware NIDs");
    }

    /* RPCS3: *g_ppu_atexitspawn keeps the FIRST hook registered. */
    {
        void* h = handler_of("_sys_process_atexitspawn");
        CHECK(call1(h, 0x11220000) == 0, "atexitspawn accepts the first hook");
        CHECK(get32(ppu_hle_inject_base + 0x4800) == 0x11220000u,
              "atexitspawn stored the first hook in its guest slot");
        call1(h, 0x11220004);
        CHECK(get32(ppu_hle_inject_base + 0x4800) == 0x11220000u,
              "atexitspawn keeps the first hook when another is registered");
    }
    {
        void* h = handler_of("_sys_process_at_Exitspawn");
        CHECK(call1(h, 0x33440000) == 0, "at_Exitspawn accepts the first hook");
        CHECK(get32(ppu_hle_inject_base + 0x4804) == 0x33440000u,
              "at_Exitspawn stored into its own slot");
        call1(h, 0x33440004);
        CHECK(get32(ppu_hle_inject_base + 0x4804) == 0x33440000u,
              "at_Exitspawn keeps the first hook");
        CHECK(get32(ppu_hle_inject_base + 0x4800) == 0x11220000u,
              "the two atexit slots are independent");
    }

    /* lv2: vm::check_addr failure -> CELL_EFAULT, before anything else. */
    {
        void* h = handler_of("sys_prx_register_library");
        CHECK(call1(h, 0) == (int32_t)CELL_EFAULT,
              "register_library rejects a NULL library with CELL_EFAULT");
        CHECK(call1(h, (uint64_t)ppu_vm_size + 0x1000) == (int32_t)CELL_EFAULT,
              "register_library rejects an out-of-range library with CELL_EFAULT");
        CHECK(call1(h, 0x5000) == 0,
              "register_library accepts an in-range library header");
        CHECK(call1(h, ppu_hle_inject_base + 0x4810) == 0,
              "register_library accepts a second registration");
    }

    if (failures) {
        printf("FAIL: %d sysPrxForUser check(s)\n", failures);
        return 1;
    }
    printf("PASS: sysPrxForUser atexit/library-registration firmware surface\n");
    return 0;
}
