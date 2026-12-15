/*
 * Guest-facing regression fixture for the verified sceNpTrophy overlay:
 * sceNpTrophyAbortHandle (NID 0x48BD97C7).  RPCS3 Modules/sceNpTrophy.cpp
 * @6868dfc2: out-of-range handles are rejected with INVALID_ARGUMENT before
 * anything else, an in-range id with no live handle is unknown, and a live
 * handle is marked aborted ("once it is aborted it cannot be used anymore").
 * The pinned header numbers trophy errors from the SDK block (0x805516xx) and
 * lacks UNKNOWN_HANDLE, so the unknown case reports the module's existing
 * INVALID_HANDLE convention; the aborted check in RegisterContext mirrors
 * RPCS3's handle guard.  Compiled against the exact patched sceNpTrophy.c
 * from the pinned ps3recomp checkout; CELL_NPTROPHY_SOURCE is supplied by
 * tools/hle_overlays.py.
 */
#ifndef CELL_NPTROPHY_SOURCE
#error "CELL_NPTROPHY_SOURCE must name the patched sceNpTrophy.c"
#endif
#include CELL_NPTROPHY_SOURCE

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

s32 cellSysutilQueueGuestCallbackArgs(u32 opd, const u64 args[8])
{
    (void)opd; (void)args;
    return 0;
}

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

static int32_t call5(void* h, uint64_t a, uint64_t b, uint64_t c, uint64_t d,
                     uint64_t e)
{
    hle_generic f = (hle_generic)(uintptr_t)h;
    return (int32_t)f(a, b, c, d, e, 0, 0, 0);
}

int main(void)
{
    ppu_vm_size = 0x04000000;
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) return 2;
    ppu_hle_register_all();

    {
        void* h = handler_of("sceNpTrophyAbortHandle");
        CHECK(registration_count_of("sceNpTrophyAbortHandle") == 1 && h,
              "sceNpTrophyAbortHandle has exactly one generated registration");
        CHECK(nid_of("sceNpTrophyAbortHandle") == 0x48BD97C7u,
              "sceNpTrophyAbortHandle is registered under firmware NID 0x48BD97C7");
    }

    {
        void* h = handler_of("sceNpTrophyAbortHandle");
        CHECK(call1(h, 0) == (int32_t)SCE_NP_TROPHY_ERROR_INVALID_ARGUMENT,
              "AbortHandle(0) rejects the invalid sentinel with INVALID_ARGUMENT");
        CHECK(call1(h, SCE_NP_TROPHY_MAX_HANDLES + 1) ==
              (int32_t)SCE_NP_TROPHY_ERROR_INVALID_ARGUMENT,
              "AbortHandle(5) rejects an out-of-range id with INVALID_ARGUMENT");
        CHECK(call1(h, 2) == (int32_t)SCE_NP_TROPHY_ERROR_INVALID_HANDLE,
              "AbortHandle on an id with no live handle reports the unknown case");
        CHECK(s_handles[2].in_use == 0,
              "the unknown probe left no state behind");
    }

    {
        /* A live handle in slot 1: abort marks it, RegisterContext refuses it. */
        s_trophy_initialized = 1;
        s_handles[1].in_use = 1;
        s_contexts[1].in_use = 1;
        void* h = handler_of("sceNpTrophyAbortHandle");
        CHECK(call1(h, 1) == 0, "AbortHandle(1) succeeds on a live handle");
        CHECK(s_handles[1].is_aborted == 1,
              "AbortHandle marked the handle aborted");

        void* reg = handler_of("sceNpTrophyRegisterContext");
        CHECK(reg && call5(reg, 1, 1, 0x3000, 0x1234, 0) ==
              (int32_t)SCE_NP_TROPHY_ERROR_ABORT,
              "RegisterContext refuses an aborted handle with ERROR_ABORT");
        CHECK(s_contexts[1].registered == 0,
              "the refused registration left the context unregistered");
    }

    if (failures) {
        printf("FAIL: %d sceNpTrophy check(s)\n", failures);
        return 1;
    }
    printf("PASS: sceNpTrophy AbortHandle firmware surface\n");
    return 0;
}
