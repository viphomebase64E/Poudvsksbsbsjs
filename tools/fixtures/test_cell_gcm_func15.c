/*
 * Guest-facing regression fixture for the verified cellGcmSys overlay:
 * _cellGcmFunc15 (NID 0x3A33C1FD).  RPCS3 Modules/cellGcmSys.cpp @6868dfc2
 * implements the import as an empty void function; the fixture pins that
 * behavior through ppu_hle.cpp's eight-GPR adapter against big-endian guest
 * memory.  Compiled against the exact patched cellGcmSys.c from the pinned
 * ps3recomp checkout; CELL_GCMSYS_SOURCE is supplied by tools/hle_overlays.py.
 */
#ifndef CELL_GCMSYS_SOURCE
#error "CELL_GCMSYS_SOURCE must name the patched cellGcmSys.c"
#endif
#include CELL_GCMSYS_SOURCE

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
uint64_t ps3_system_time_us(void) { return 0; }
int spu_taskset_round_busy(uint32_t* ts, uint32_t* tid) { (void)ts; (void)tid; return 0; }
int g_spu_ls_watch_n = -1;
void spu_ls_watch_slow(uint32_t lsa, int is_write, const uint8_t* p,
                       uint32_t pc, uint32_t lr)
{ (void)lsa; (void)is_write; (void)p; (void)pc; (void)lr; }

/* The rest of the walker's world: no graphics backend, no lifted program. */
PPU_THREAD_LOCAL ppu_context* g_active_ctx;
u32 g_rsx_last_reference;
void (*g_spu_put_hook)(uint32_t ea, uint32_t size);
void rsx_raise_user_cmd(uint32_t arg) { (void)arg; }
void ppu_dump_bctrl_ring(uint32_t n, const char* why) { (void)n; (void)why; }
void ppu_dump_guest_stack(ppu_context* c, const char* why) { (void)c; (void)why; }
void rsx_state_init(rsx_state* state) { (void)state; }
int  rsx_process_method(rsx_state* state, u32 method, u32 data)
{ (void)state; (void)method; (void)data; return 0; }
int  rsx_draw_engine_enabled(void) { return 0; }
void rsx_draw_engine_method(u32 method, u32 arg) { (void)method; (void)arg; }
int  rsx_process_vp_run(rsx_state* state, u32 method, const u8* src, u32 count)
{ (void)state; (void)method; (void)src; (void)count; return 0; }
rsx_backend* rsx_get_backend(void) { return NULL; }
void rsx_draw_engine_note_flip(u32 buffer_id) { (void)buffer_id; }
void rsx_draw_engine_guest_read(u32 l, u32 o, u32 p, u32 w, u32 h)
{ (void)l; (void)o; (void)p; (void)w; (void)h; }
void rsx_draw_engine_guest_wrote(u32 l, u32 o, u32 p, u32 w, u32 h)
{ (void)l; (void)o; (void)p; (void)w; (void)h; }
int  rsx_live_draw_enabled(void) { return 0; }
void rsx_live_draw_method(u32 method, u32 arg) { (void)method; (void)arg; }
int  rsx_live_draw_blit(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 w, u32 h)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)w; (void)h; return 0; }
void rsx_live_draw_note_resolve(u32 a, u32 b, u32 c, u32 d)
{ (void)a; (void)b; (void)c; (void)d; }
int  rsx_live_draw_resolve_blit(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 g,
                                u32 h, u32 i, u32 j, u32 k, u32 l)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; (void)h;
  (void)i; (void)j; (void)k; (void)l; return 0; }
void rsx_live_draw_set_display_buffer(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; }
void rsx_draw_engine_set_display_buffer(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; }
void rsx_tiling_set(u32 index, u32 location, u32 offset, u32 size, u32 pitch,
                    u32 bank)
{ (void)index; (void)location; (void)offset; (void)size; (void)pitch; (void)bank; }
int  rsx_tiling_active(void) { return 0; }
int  rsx_tiling_find(u32 location, u32 offset, u32 len, rsx_tile* out)
{ (void)location; (void)offset; (void)len; (void)out; return 0; }
int  rsx_tiled_read(const rsx_tiled_mem* mem, u32 location, u32 offset, void* dst,
                    u32 len)
{ (void)mem; (void)location; (void)offset; (void)dst; (void)len; return 0; }
int  rsx_tiled_write(const rsx_tiled_mem* mem, u32 location, u32 offset,
                     const void* src, u32 len)
{ (void)mem; (void)location; (void)offset; (void)src; (void)len; return 0; }

/* runtime/platform/win32_compat.c is not linked into this fixture; the FIFO
 * kick event just never fires (matches the pinned gcm test harness). */
#ifndef _WIN32
HANDLE CreateEventA(void* sa, BOOL manual_reset, BOOL initial_state, LPCSTR name)
{ (void)sa; (void)manual_reset; (void)initial_state; (void)name; return NULL; }
BOOL   SetEvent(HANDLE h) { (void)h; return 1; }
DWORD  WaitForSingleObject(HANDLE h, DWORD ms) { (void)h; (void)ms; return 0; }
#endif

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

static void put32(uint32_t ea, uint32_t v) { vm_write32(ea, v); }
static uint32_t get32(uint32_t ea) { return vm_read32(ea); }

int main(void)
{
    ppu_vm_size = 0x40000;
    vm_base = calloc(1, ppu_vm_size);
    if (!vm_base) return 2;
    ppu_hle_register_all();

    {
        static const char* const names[] = { "_cellGcmFunc15" };
        int all = 1;
        for (int i = 0; i < 1; i++)
            if (registration_count_of(names[i]) != 1 || !handler_of(names[i])) { all = 0; break; }
        CHECK(all, "_cellGcmFunc15 has exactly one generated registration");
        CHECK(nid_of("_cellGcmFunc15") == 0x3A33C1FDu,
              "_cellGcmFunc15 is registered under firmware NID 0x3A33C1FD");
    }

    {
        void* h = handler_of("_cellGcmFunc15");
        hle_generic f = (hle_generic)(uintptr_t)h;
        put32(0x3000, 0xDEADBEEFu);
        put32(0x3004, 0x11223344u);
        f(0x3000, 0, 0, 0, 0, 0, 0, 0);   /* void return: only probe side effects */
        CHECK(get32(0x3000) == 0xDEADBEEFu && get32(0x3004) == 0x11223344u,
              "_cellGcmFunc15 leaves guest memory untouched");
        f(0, 0, 0, 0, 0, 0, 0, 0);
        CHECK(get32(0x3000) == 0xDEADBEEFu,
              "_cellGcmFunc15 tolerates a NULL context");
    }

    if (failures) {
        printf("FAIL: %d cellGcmSys check(s)\n", failures);
        return 1;
    }
    printf("PASS: cellGcmSys _cellGcmFunc15 firmware surface\n");
    return 0;
}
