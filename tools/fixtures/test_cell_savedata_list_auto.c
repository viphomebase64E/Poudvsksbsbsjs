/*
 * Guest-facing regression fixture for the verified cellSaveData overlay:
 * cellSaveDataListAutoSave (NID 0x4DD03A4E).  RPCS3 Modules/cellSaveData.cpp
 * @6868dfc2 implements ListAutoSave exactly like ListAutoLoad except the
 * direction flag (SAVEDATA_OP_LIST_AUTO_SAVE): funcFixed picks the directory,
 * then the stat/file callbacks run on it, and a save writes PARAM.SFO.
 * The fixture drives the full transaction through the pinned marshaller with
 * a simulated guest (fake ps3_guest_caller_fn answering funcFixed and
 * funcStat) and proves the save direction on the host filesystem, against
 * big-endian guest memory.  Compiled against the exact patched cellSaveData.c
 * from the pinned ps3recomp checkout; CELL_SAVEDATA_SOURCE is supplied by
 * tools/hle_overlays.py.
 */
#ifndef CELL_SAVEDATA_SOURCE
#error "CELL_SAVEDATA_SOURCE must name the patched cellSaveData.c"
#endif
#include CELL_SAVEDATA_SOURCE

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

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
void ps3_hle_register_ctx(uint32_t nid, const char* name, void (*fn)(ppu_context*))
{ (void)nid; (void)name; (void)fn; }

static int failures;
#define CHECK(condition, label) do { \
    if (condition) printf("[PASS] %s\n", label); \
    else { printf("[FAIL] %s\n", label); failures++; } \
} while (0)

void ppu_hle_register_all(void);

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

/* Nine-argument handlers are called through their natural signature (the
 * generated 8-GPR registration covers r3..r10; the ctx wrapper supplies arg9
 * from the caller's parameter save area at runtime). */
typedef s32 (*savedata_auto_fn)(u32 version, u32 errDialog,
                                CellSaveDataSetList* setList,
                                CellSaveDataSetBuf* setBuf,
                                CellSaveDataFixedCallback funcFixed,
                                CellSaveDataStatCallback funcStat,
                                CellSaveDataFileCallback funcFile,
                                u32 container, void* userdata);
static int32_t call9(void* h, u32 version, u32 errDialog, u32 setList, u32 setBuf,
                     u32 funcFixed, u32 funcStat, u32 funcFile, u32 container,
                     u32 userdata)
{
    savedata_auto_fn f = (savedata_auto_fn)(uintptr_t)h;
    return (int32_t)f(version, errDialog,
                      (CellSaveDataSetList*)(uintptr_t)setList,
                      (CellSaveDataSetBuf*)(uintptr_t)setBuf,
                      (CellSaveDataFixedCallback)(uintptr_t)funcFixed,
                      (CellSaveDataStatCallback)(uintptr_t)funcStat,
                      (CellSaveDataFileCallback)(uintptr_t)funcFile,
                      container, (void*)(uintptr_t)userdata);
}

static void put32(uint32_t ea, uint32_t v) { vm_write32(ea, v); }
static uint32_t get32(uint32_t ea) { return vm_read32(ea); }

/* --- simulated guest ---------------------------------------------------- */

#define FIXED_OPD  0x3000u
#define STAT_OPD   0x3100u
#define DIR1_EA    0x2200u   /* "FIXTST01" */
#define DIR2_EA    0x2240u   /* "FIXTST02" */
#define PARAMS_EA  0x2400u

static int fixed_calls, stat_calls;

static void fake_guest_caller(uint32_t opd_addr,
                              uint64_t arg0, uint64_t arg1, uint64_t arg2,
                              uint64_t arg3, uint64_t arg4, uint64_t arg5,
                              uint64_t arg6, uint64_t arg7)
{
    uint32_t cb = (uint32_t)arg0;
    uint32_t get = (uint32_t)arg1;
    uint32_t set = (uint32_t)arg2;
    (void)arg3; (void)arg4; (void)arg5; (void)arg6; (void)arg7;
    if (opd_addr == FIXED_OPD) {
        fixed_calls++;
        (void)get;   /* dirNum/dirListNum/dirList: funcFixed ignores the list */
        /* CellSaveDataSet: dirName EA at +0, newIcon at +4, option at +8. */
        put32(set + 0, arg5 ? DIR2_EA : DIR1_EA);
        put32(set + 8, 0);
        put32(cb + 0, (uint32_t)CELL_SAVEDATA_CBRESULT_OK_NEXT);
        return;
    }
    if (opd_addr == STAT_OPD) {
        stat_calls++;
        /* CellSaveDataStatSet: setParam EA at +0, reCreateMode at +4. */
        put32(set + 0, PARAMS_EA);
        put32(cb + 0, (uint32_t)CELL_SAVEDATA_CBRESULT_OK_LAST);
        return;
    }
    put32(cb + 0, (uint32_t)CELL_SAVEDATA_CBRESULT_ERR_FAILURE);
}

int main(void)
{
    /* The pinned savedata marshaller carves its callback blocks out of guest
     * memory at SAVEDATA_SCRATCH_BASE (0x024E0000), so the VM must span it. */
    ppu_vm_size = 0x04000000;
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) return 2;
    ppu_hle_register_all();

    {
        static const char* const names[] = { "cellSaveDataListAutoSave" };
        int all = 1;
        for (int i = 0; i < 1; i++)
            if (registration_count_of(names[i]) != 1 || !handler_of(names[i])) { all = 0; break; }
        CHECK(all, "cellSaveDataListAutoSave has exactly one generated registration");
        CHECK(nid_of("cellSaveDataListAutoSave") == 0x4DD03A4Eu,
              "cellSaveDataListAutoSave is registered under firmware NID 0x4DD03A4E");
    }

    /* RPCS3 validates errDialog before anything else (0..2 allowed). */
    {
        void* h = handler_of("cellSaveDataListAutoSave");
        fixed_calls = stat_calls = 0;
        CHECK(call9(h, 1 /*version*/, 3 /*errDialog*/, 0x2000, 0x2100,
                    FIXED_OPD, STAT_OPD, 0, 0, 0x1234)
              == (int32_t)CELL_SAVEDATA_ERROR_PARAM,
              "ListAutoSave rejects errDialog > 2 with CELL_SAVEDATA_ERROR_PARAM");
        CHECK(fixed_calls == 0 && stat_calls == 0,
              "the rejected call never reached the guest callbacks");
    }

    /* Full save transaction in an isolated gamedata root. */
    char root_tmpl[] = "/tmp/savedata-fixture-XXXXXX";
    char* root = mkdtemp(root_tmpl);
    if (!root) return 2;
    setenv("PS3_GAMEDATA_ROOT", root, 1);

    put32(0x2000 + 8, 0);            /* setList.dirNamePrefix = "" */
    put32(0x2100 + 0, 8);            /* setBuf.dirListMax */
    put32(0x2100 + 4, 8);            /* setBuf.fileListMax */
    memset(vm_base + DIR1_EA, 0, 32);
    memset(vm_base + DIR2_EA, 0, 32);
    memcpy(vm_base + DIR1_EA, "FIXTST01", 9);
    memcpy(vm_base + DIR2_EA, "FIXTST02", 9);
    memset(vm_base + PARAMS_EA, 0, 176);
    g_ps3_guest_caller = fake_guest_caller;

    char path[512];
    {
        void* h = handler_of("cellSaveDataListAutoSave");
        fixed_calls = stat_calls = 0;
        int32_t rc = call9(h, 1, 0, 0x2000, 0x2100, FIXED_OPD, STAT_OPD, 0,
                           0, 0x1234);
        CHECK(rc == 0, "ListAutoSave completes the funcFixed->funcStat transaction");
        CHECK(fixed_calls == 1 && stat_calls == 1,
              "ListAutoSave dispatched funcFixed and funcStat once each");
        snprintf(path, sizeof(path),
                 "%s/dev_hdd0/home/00000001/savedata/FIXTST01/PARAM.SFO", root);
        CHECK(access(path, F_OK) == 0,
              "ListAutoSave wrote PARAM.SFO under the save root (is_save=1)");
    }

    /* Control: the load direction must NOT write anything. */
    {
        void* h = handler_of("cellSaveDataListAutoLoad");
        if (!h) {
            CHECK(0, "cellSaveDataListAutoLoad is linked for the control probe");
        } else {
            fixed_calls = stat_calls = 0;
            int32_t rc = call9(h, 1, 0, 0x2000, 0x2100, FIXED_OPD, STAT_OPD, 0,
                               0, 0x1234);
            CHECK(rc == 0, "ListAutoLoad (control) completes with the same flow");
            snprintf(path, sizeof(path),
                     "%s/dev_hdd0/home/00000001/savedata/FIXTST02/PARAM.SFO", root);
            CHECK(access(path, F_OK) != 0,
                  "ListAutoLoad (control) wrote no PARAM.SFO (is_save=0)");
        }
    }

    g_ps3_guest_caller = NULL;
    if (failures) {
        printf("FAIL: %d cellSaveData check(s)\n", failures);
        return 1;
    }
    printf("PASS: cellSaveData ListAutoSave firmware surface\n");
    return 0;
}
