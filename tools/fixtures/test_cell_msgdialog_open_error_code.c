/*
 * Guest-facing regression fixture for the verified cellMsgDialog overlay:
 * cellMsgDialogOpenErrorCode (NID 0x3E22CB4B).  RPCS3 Modules/cellMsgDialog.cpp
 * @6868dfc2 maps the code through the localized error table, formats the code
 * after the text as "(%08x)" (lowercase hex), and opens the dialog with
 * SE_TYPE_ERROR | BUTTON_TYPE_OK; unknown codes fall back to "An error has
 * occurred.".  The fixture pins the table lookups, the formatted guest string
 * and the Open2 hand-off.  Compiled against the exact patched cellMsgDialog.c
 * from the pinned ps3recomp checkout; CELL_MSGDIALOG_SOURCE is supplied by
 * tools/hle_overlays.py.
 */
#ifndef CELL_MSGDIALOG_SOURCE
#error "CELL_MSGDIALOG_SOURCE must name the patched cellMsgDialog.c"
#endif
#include CELL_MSGDIALOG_SOURCE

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

/* queue_dialog_callback is only reached when the caller supplies a callback;
 * this fixture calls OpenErrorCode without one. */
s32 cellSysutilQueueGuestCallback(u32 opd, u64 arg0, u64 arg1)
{
    (void)opd; (void)arg0; (void)arg1;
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
static int32_t call4(void* h, uint64_t a, uint64_t b, uint64_t c, uint64_t d)
{
    hle_generic f = (hle_generic)(uintptr_t)h;
    return (int32_t)f(a, b, c, d, 0, 0, 0, 0);
}

int main(void)
{
    ppu_vm_size = 0x04000000;          /* covers the inject area at 0x03000000 */
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) return 2;
    ppu_hle_register_all();

    {
        void* h = handler_of("cellMsgDialogOpenErrorCode");
        CHECK(registration_count_of("cellMsgDialogOpenErrorCode") == 1 && h,
              "cellMsgDialogOpenErrorCode has exactly one generated registration");
        CHECK(nid_of("cellMsgDialogOpenErrorCode") == 0x3E22CB4Bu,
              "cellMsgDialogOpenErrorCode is registered under firmware NID 0x3E22CB4B");
    }

    const u32 msg_ea = ppu_hle_inject_base + 0x4900u;
    {
        void* h = handler_of("cellMsgDialogOpenErrorCode");
        CHECK(call4(h, 0x8001000Du, 0, 0x1234, 0) == 0,
              "OpenErrorCode(CELL_EFAULT) opens the dialog (CELL_OK)");
        CHECK(strcmp((const char*)(vm_base + msg_ea),
                     "Invalid memory access.\n(8001000d)") == 0,
              "the known code carries its localized text plus the formatted code");
        CHECK(s_type == (CELL_MSGDIALOG_TYPE_SE_TYPE_ERROR |
                         CELL_MSGDIALOG_TYPE_BUTTON_TYPE_OK),
              "Open2 got SE_TYPE_ERROR | BUTTON_TYPE_OK");
    }
    {
        void* h = handler_of("cellMsgDialogOpenErrorCode");
        CHECK(call4(h, 0x80029999u, 0, 0, 0) == 0,
              "OpenErrorCode accepts an unknown code");
        CHECK(strcmp((const char*)(vm_base + msg_ea),
                     "An error has occurred.\n(80029999)") == 0,
              "unknown codes fall back to the default message");
        CHECK(call4(h, 0x8001003Eu, 0, 0, 0) == 0 &&
              strcmp((const char*)(vm_base + msg_ea),
                     "Pointer is null.\n(8001003e)") == 0,
              "table boundaries hold at the last code (0x8001003E)");
    }

    if (failures) {
        printf("FAIL: %d cellMsgDialog check(s)\n", failures);
        return 1;
    }
    printf("PASS: cellMsgDialog OpenErrorCode firmware surface\n");
    return 0;
}
