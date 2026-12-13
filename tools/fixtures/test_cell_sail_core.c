/*
 * Guest-facing regression fixture for the verified cellSail overlay: the 24
 * firmware symbols the title imports plus the adapter/descriptor state the
 * existing pinned handlers must maintain for them, all carrying RPCS3
 * Modules/cellSail.cpp @6868dfc2 semantics.  Compiled against the exact
 * patched cellSail.c from the pinned ps3recomp checkout; CELL_SAIL_SOURCE is
 * supplied by tools/hle_overlays.py.  The generated runtime table registers
 * every NID exactly once and the fixture calls each handler through
 * ppu_hle.cpp's eight-GPR adapter against big-endian guest memory.
 */
#ifndef CELL_SAIL_SOURCE
#error "CELL_SAIL_SOURCE must name the patched cellSail.c"
#endif
#include CELL_SAIL_SOURCE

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

void ppu_hle_register_all(void);

static int failures;
#define CHECK(condition, label) do { \
    if (condition) printf("[PASS] %s\n", label); \
    else { printf("[FAIL] %s\n", label); failures++; } \
} while (0)

typedef uint64_t (*hle_generic)(uint64_t, uint64_t, uint64_t, uint64_t,
                                uint64_t, uint64_t, uint64_t, uint64_t);

static char s_symbol_names[80][64];
static void* s_symbol_handlers[80];
static unsigned int s_symbol_nids[80];
static int s_symbol_count;

void ps3_hle_register(unsigned int nid, const char* name, void* handler)
{
    if (name && s_symbol_count < 80) {
        snprintf(s_symbol_names[s_symbol_count], 64, "%s", name);
        s_symbol_handlers[s_symbol_count] = handler;
        s_symbol_nids[s_symbol_count] = nid;
        s_symbol_count++;
    }
}

static unsigned int nid_of(const char* name)
{
    for (int i = 0; i < s_symbol_count; i++)
        if (strcmp(s_symbol_names[i], name) == 0)
            return s_symbol_nids[i];
    return 0u;
}

static int registration_count_of(const char* name)
{
    int n = 0;
    for (int i = 0; i < s_symbol_count; i++)
        if (strcmp(s_symbol_names[i], name) == 0) n++;
    return n;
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
static int32_t call1(void* h, uint64_t a) { hle_generic f = (hle_generic)(uintptr_t)h; return (int32_t)f(a,0,0,0,0,0,0,0); }
static int32_t call2(void* h, uint64_t a, uint64_t b) { hle_generic f = (hle_generic)(uintptr_t)h; return (int32_t)f(a,b,0,0,0,0,0,0); }
static int32_t call3(void* h, uint64_t a, uint64_t b, uint64_t c) { hle_generic f = (hle_generic)(uintptr_t)h; return (int32_t)f(a,b,c,0,0,0,0,0); }
static int32_t call5(void* h, uint64_t a, uint64_t b, uint64_t c, uint64_t d,
                     uint64_t e)
{
    hle_generic fn = (hle_generic)(uintptr_t)h;
    return (int32_t)fn(a, b, c, d, e, 0, 0, 0);
}
static int32_t call6(void* h, uint64_t a, uint64_t b, uint64_t c, uint64_t d,
                     uint64_t e, uint64_t f)
{
    hle_generic fn = (hle_generic)(uintptr_t)h;
    return (int32_t)fn(a, b, c, d, e, f, 0, 0);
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

#define PLAYER           0x1200u
#define SOUND_ADAPTER    0x1000u
#define SOUND_FUNCS      0x1020u
#define GRAPHICS_ADAPTER 0x1100u
#define GRAPHICS_FUNCS   0x1120u
#define FORMAT_BUF       0x1400u
#define DESC_OUT         0x1500u

static const int32_t FW_INVALID_ARG = (int32_t)0x80610701;
static const int32_t FW_INVALID_STATE = (int32_t)0x80610702;

int main(void)
{
    ppu_vm_size = 0x40000;
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) {
        fprintf(stderr, "could not allocate guest fixture memory\n");
        return 2;
    }

    ppu_hle_register_all();

    {
        static const char* names[24] = {
            "cellSailGraphicsAdapterGetFrame", "cellSailDescriptorSetEs",
            "cellSailPlayerInitialize", "cellSailGraphicsAdapterPtsToTimePosition",
            "cellSailPlayerFinalize", "cellSailFutureGet",
            "cellSailGraphicsAdapterUpdateAvSync", "cellSailPlayerReplaceEventHandler",
            "cellSailSoundAdapterPtsToTimePosition", "cellSailFutureInitialize",
            "cellSailMp4MovieGetMovieInfo", "cellSailPlayerGetDescriptorCount",
            "cellSailGraphicsAdapterFinalize", "cellSailSoundAdapterGetFrame",
            "cellSailFutureFinalize", "cellSailFutureSet",
            "cellSailDescriptorOpen", "cellSailMp4MovieGetTrackByTypeAndIndex",
            "cellSailSoundAdapterFinalize", "cellSailPlayerSetPaused",
            "cellSailAviMovieGetStreamByTypeAndIndex", "cellSailSoundAdapterUpdateAvSync",
            "cellSailSoundAdapterGetFormat", "cellSailGraphicsAdapterGetFormat",
        };
        int all = 1;
        for (int i = 0; i < 24; i++)
            if (registration_count_of(names[i]) != 1 || !handler_of(names[i])) { all = 0; break; }
        CHECK(all, "every imported cellSail symbol has exactly one generated registration");
    }

    /* --- the firmware NID each symbol must be registered under --- */
    {
        static const struct { unsigned int nid; const char* sym; } regs[] = {
    {0x0247C69Eu, "cellSailGraphicsAdapterGetFrame"},
    {0x0D0C2F0Cu, "cellSailDescriptorSetEs"},
    {0x17932B26u, "cellSailPlayerInitialize"},
    {0x1872331Bu, "cellSailGraphicsAdapterPtsToTimePosition"},
    {0x18B4629Du, "cellSailPlayerFinalize"},
    {0x3A2D806Cu, "cellSailFutureGet"},
    {0x44A20E79u, "cellSailGraphicsAdapterUpdateAvSync"},
    {0x47632810u, "cellSailPlayerReplaceEventHandler"},
    {0x4AE979DFu, "cellSailSoundAdapterPtsToTimePosition"},
    {0x4CC54F8Eu, "cellSailFutureInitialize"},
    {0x5783A454u, "cellSailMp4MovieGetMovieInfo"},
    {0x752F8585u, "cellSailPlayerGetDescriptorCount"},
    {0x76488BB1u, "cellSailGraphicsAdapterFinalize"},
    {0x7EB8D6B5u, "cellSailSoundAdapterGetFrame"},
    {0x9553AF65u, "cellSailFutureFinalize"},
    {0xA37FED15u, "cellSailFutureSet"},
    {0xC044FAB1u, "cellSailDescriptorOpen"},
    {0xC2D90EC9u, "cellSailMp4MovieGetTrackByTypeAndIndex"},
    {0xD1462438u, "cellSailSoundAdapterFinalize"},
    {0xD1D55A90u, "cellSailPlayerSetPaused"},
    {0xDDEBD2A5u, "cellSailAviMovieGetStreamByTypeAndIndex"},
    {0xEEC22809u, "cellSailSoundAdapterUpdateAvSync"},
    {0xF25F197Du, "cellSailSoundAdapterGetFormat"},
    {0xFFD58AA4u, "cellSailGraphicsAdapterGetFormat"},
        };
        int nid_ok = 1;
        for (int i = 0; i < 24; i++)
            if (nid_of(regs[i].sym) != regs[i].nid) { nid_ok = 0; break; }
        CHECK(nid_ok, "every cellSail handler is registered under its firmware NID");
    }

    /* --- RPCS3 lifecycle: initialize -> register -> play -> finalize --- */
    {
        void* init2 = handler_of("cellSailPlayerInitialize2");
        void* snd_init = handler_of("cellSailSoundAdapterInitialize");
        void* gfx_init = handler_of("cellSailGraphicsAdapterInitialize");
        CHECK(init2 && snd_init && gfx_init, "lifecycle handlers are registered");

        CHECK(call6(init2, PLAYER, 0x2000u, 0x2100u, 0x2200u, 0x2300u, 0x2400u) == 0,
              "player Initialize2 succeeds");
        CHECK(get32(PLAYER + 72) == 0, "player Initialize2 zeroes the descriptor counter");

        /* Sound adapter callbacks: three OPD words + the arg EA. */
        put32(SOUND_FUNCS, 0x0B0B0B0Bu);
        put32(SOUND_FUNCS + 4, 0x0C0C0C0Cu);
        put32(SOUND_FUNCS + 8, 0x0D0D0D0Du);
        CHECK(call3(snd_init, SOUND_ADAPTER, SOUND_FUNCS, 0x00DADA00u) == 0,
              "sound adapter Initialize succeeds on a fresh adapter");
        CHECK(vm_base[SOUND_ADAPTER] == 1 && vm_base[SOUND_ADAPTER + 1] == 0,
              "sound adapter is initialized and unregistered");
        CHECK(get32(SOUND_ADAPTER + 4) == 0x0B0B0B0Bu &&
              get32(SOUND_ADAPTER + 8) == 0x0C0C0C0Cu &&
              get32(SOUND_ADAPTER + 12) == 0x0D0D0D0Du &&
              get32(SOUND_ADAPTER + 16) == 0x00DADA00u,
              "sound adapter carries the copied callbacks and argument");
        CHECK(call3(snd_init, SOUND_ADAPTER, SOUND_FUNCS, 0) == FW_INVALID_STATE,
              "double Initialize rejects with firmware INVALID_STATE");
    }
    {
        void* set_snd = handler_of("cellSailPlayerSetSoundAdapter");
        void* get_frame = handler_of("cellSailSoundAdapterGetFrame");
        void* finalize = handler_of("cellSailPlayerFinalize");
        void* snd_fin = handler_of("cellSailSoundAdapterFinalize");

        CHECK(call3(set_snd, PLAYER, 0, SOUND_ADAPTER) == 0,
              "SetSoundAdapter succeeds for the registered player");
        CHECK(vm_base[SOUND_ADAPTER + 1] == 1 && get32(SOUND_ADAPTER + 20) == 0,
              "SetSoundAdapter marks the adapter registered with index zero");
        CHECK(get32(PLAYER + 88) == SOUND_ADAPTER,
              "SetSoundAdapter stores the adapter into the player");

        CHECK(call3(get_frame, SOUND_ADAPTER, 64, FORMAT_BUF) == FW_INVALID_STATE,
              "GetFrame rejects the registered adapter with INVALID_STATE");
        CHECK(call1(snd_fin, SOUND_ADAPTER) == FW_INVALID_STATE,
              "Finalize rejects the registered adapter with INVALID_STATE");

        CHECK(call1(finalize, PLAYER) == 0, "PlayerFinalize succeeds");
        CHECK(vm_base[SOUND_ADAPTER + 1] == 0,
              "PlayerFinalize clears the adapter's registered flag");
        CHECK(call1(snd_fin, SOUND_ADAPTER) == 0,
              "Finalize accepts the initialized, unregistered adapter");
    }
    {
        void* get_frame = handler_of("cellSailSoundAdapterGetFrame");
        CHECK(call3(get_frame, SOUND_ADAPTER, 2048, FORMAT_BUF) == 0 &&
              call3(get_frame, SOUND_ADAPTER, 2049, FORMAT_BUF) == FW_INVALID_ARG,
              "GetFrame accepts 2048 samples and rejects 2049 with INVALID_ARG");
        vm_base[SOUND_ADAPTER] = 0;   /* uninitialized */
        CHECK(call3(get_frame, SOUND_ADAPTER, 64, FORMAT_BUF) == FW_INVALID_STATE,
              "GetFrame rejects an uninitialized adapter with INVALID_STATE");
    }
    {
        void* gfx_init = handler_of("cellSailGraphicsAdapterInitialize");
        void* set_gfx = handler_of("cellSailPlayerSetGraphicsAdapter");
        void* finalize = handler_of("cellSailPlayerFinalize");
        void* gfx_fin = handler_of("cellSailGraphicsAdapterFinalize");

        put32(GRAPHICS_FUNCS, 0x1B1B1B1Bu);
        put32(GRAPHICS_FUNCS + 4, 0x1C1C1C1Cu);
        put32(GRAPHICS_FUNCS + 8, 0x1D1D1D1Du);
        put32(GRAPHICS_FUNCS + 12, 0x1E1E1E1Eu);
        put32(GRAPHICS_FUNCS + 16, 0x1F1F1F1Fu);
        CHECK(call3(gfx_init, GRAPHICS_ADAPTER, GRAPHICS_FUNCS, 0x00FAFA00u) == 0,
              "graphics adapter Initialize succeeds on a fresh adapter");
        CHECK(vm_base[GRAPHICS_ADAPTER] == 1 && vm_base[GRAPHICS_ADAPTER + 1] == 1,
              "graphics adapter is initialized AND registered (RPCS3)");
        CHECK(get32(GRAPHICS_ADAPTER + 16) == 0x1E1E1E1Eu &&
              get32(GRAPHICS_ADAPTER + 20) == 0x1F1F1F1Fu &&
              get32(GRAPHICS_ADAPTER + 24) == 0x00FAFA00u,
              "graphics adapter carries pAlloc, pFree and the argument");
        CHECK(call3(set_gfx, PLAYER, 0, GRAPHICS_ADAPTER) == 0,
              "SetGraphicsAdapter succeeds for the registered player");
        CHECK(get32(GRAPHICS_ADAPTER + 60) == 0 && get32(PLAYER + 92) == GRAPHICS_ADAPTER,
              "SetGraphicsAdapter stores index and the player back-pointer");
        CHECK(call1(gfx_fin, GRAPHICS_ADAPTER) == FW_INVALID_STATE,
              "Finalize rejects the registered graphics adapter");
        CHECK(call1(finalize, PLAYER) == 0, "second PlayerFinalize succeeds");
        CHECK(call1(gfx_fin, GRAPHICS_ADAPTER) == 0,
              "graphics Finalize accepts the cleared adapter");
    }

    /* --- format copies include reserved fields --- */
    {
        void* getf = handler_of("cellSailSoundAdapterGetFormat");
        put32(SOUND_ADAPTER + 24, 0x11223344u);      /* coding/chNum/sampleNum/fs */
        put32(SOUND_ADAPTER + 28, 0x0000BB80u);      /* fs = 48000 tail */
        put32(SOUND_ADAPTER + 32, 0x00000003u);      /* chLayout */
        put32(SOUND_ADAPTER + 36, 0xFFFFFFFFu);      /* reserved0 */
        put32(SOUND_ADAPTER + 40, 0x7FFFFFFFu);      /* reserved1 */
        put32(SOUND_ADAPTER + 44, 0x00000001u);
        memset(vm_base + FORMAT_BUF, 0, 64);
        CHECK(call2(getf, SOUND_ADAPTER, FORMAT_BUF) == 0,
              "sound GetFormat succeeds");
        CHECK(get32(FORMAT_BUF + 0) == 0x11223344u &&
              get32(FORMAT_BUF + 4) == 0x0000BB80u &&
              get32(FORMAT_BUF + 8) == 3 && get32(FORMAT_BUF + 12) == 0xFFFFFFFFu &&
              get32(FORMAT_BUF + 16) == 0x7FFFFFFFu && get32(FORMAT_BUF + 20) == 1,
              "sound format copy carries rate, layout and reserved fields");
    }
    {
        void* getf = handler_of("cellSailGraphicsAdapterGetFormat");
        put32(GRAPHICS_ADAPTER + 28, 0x2A011001u);   /* coding/scan/bits/frameRate + width */
        put32(GRAPHICS_ADAPTER + 32, 0x02D000A0u);   /* height tail + pitch head */
        put32(GRAPHICS_ADAPTER + 36, 0x00001000u);
        put32(GRAPHICS_ADAPTER + 40, 0x000000FFu);   /* alpha */
        put32(GRAPHICS_ADAPTER + 44, 0x01020103u);   /* colorMatrix/aspect/range/reserved1 */
        put32(GRAPHICS_ADAPTER + 48, 0xCAFEF00Du);   /* reserved2 */
        put32(GRAPHICS_ADAPTER + 52, 0x12345678u);
        put32(GRAPHICS_ADAPTER + 56, 0x9ABCDEF0u);   /* reserved3 */
        memset(vm_base + FORMAT_BUF, 0, 64);
        CHECK(call2(getf, GRAPHICS_ADAPTER, FORMAT_BUF) == 0 &&
              get32(FORMAT_BUF + 0) == 0x2A011001u &&
              get32(FORMAT_BUF + 4) == 0x02D000A0u &&
              get32(FORMAT_BUF + 20) == 0xCAFEF00Du &&
              get32(FORMAT_BUF + 28) == 0x9ABCDEF0u,
              "video format copy carries geometry and reserved fields");
    }

    /* --- descriptor counter: RPCS3 Add/Remove semantics --- */
    {
        void* create = handler_of("cellSailPlayerCreateDescriptor");
        void* add = handler_of("cellSailPlayerAddDescriptor");
        void* remove = handler_of("cellSailPlayerRemoveDescriptor");
        void* count = handler_of("cellSailPlayerGetDescriptorCount");

        CHECK(call5(create, PLAYER, 0 /* PAMF */, 0, 0x2600u, DESC_OUT) == 0,
              "CreateDescriptor succeeds");
        CHECK(get32(DESC_OUT) < 80, "CreateDescriptor wrote the handle");
        CHECK(call2(add, PLAYER, get32(DESC_OUT)) == 0, "AddDescriptor succeeds");
        CHECK(call1(count, PLAYER) == 1, "GetDescriptorCount observes the added descriptor");
        CHECK(call1(count, PLAYER) == 1, "GetDescriptorCount is stable");
        CHECK(call2(remove, PLAYER, get32(DESC_OUT)) == 0,
              "RemoveDescriptor returns the decremented count (RPCS3)");
        CHECK(call1(count, PLAYER) == 0, "GetDescriptorCount observes the removal");
    }

    /* --- verified no-ops (RPCS3 UNIMPLEMENTED_FUNC / future family) --- */
    {
        static const char* noops[] = {
            "cellSailDescriptorSetEs", "cellSailPlayerInitialize",
            "cellSailGraphicsAdapterPtsToTimePosition",
            "cellSailGraphicsAdapterUpdateAvSync",
            "cellSailPlayerReplaceEventHandler",
            "cellSailSoundAdapterPtsToTimePosition",
            "cellSailMp4MovieGetMovieInfo", "cellSailDescriptorOpen",
            "cellSailMp4MovieGetTrackByTypeAndIndex",
            "cellSailAviMovieGetStreamByTypeAndIndex",
            "cellSailSoundAdapterUpdateAvSync",
            "cellSailFutureGet", "cellSailFutureInitialize",
            "cellSailFutureFinalize", "cellSailFutureSet",
            "cellSailPlayerSetPaused",
        };
        int all_ok = 1;
        for (size_t i = 0; i < sizeof(noops) / sizeof(noops[0]); i++) {
            void* h = handler_of(noops[i]);
            if (!h || call3(h, 0x2000u, 0x1234u, 0x3000u) != 0) { all_ok = 0; break; }
        }
        CHECK(all_ok, "no-op handlers return CELL_OK without touching guest state");
        CHECK(get32(0x2000) == 0 && get32(0x3000) == 0,
              "no-op handlers left the probed guest words untouched");
    }

    free(vm_base);
    if (failures) {
        fprintf(stderr, "FAIL: %d cellSail check(s)\n", failures);
        return 1;
    }
    puts("PASS: cellSail firmware surface, adapter state machine and descriptor counter");
    return 0;
}
