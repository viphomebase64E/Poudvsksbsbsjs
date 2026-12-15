/*
 * Guest-facing regression fixture for cellPamfReaderSetStreamWithTypeAndIndex.
 * The test is compiled against the exact patched cellPamf.c from the pinned
 * ps3recomp checkout; CELL_PAMF_SOURCE is supplied by tools/hle_overlays.py.
 */
#ifndef CELL_PAMF_SOURCE
#error "CELL_PAMF_SOURCE must name the pinned cellPamf.c"
#endif
#include CELL_PAMF_SOURCE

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
static uint32_t pamf_registration_count;
static int pamf_registration_name_matches;
static void* registered_pamf_handler;

void ps3_hle_register(unsigned int nid, const char* name, void* handler)
{
    if (nid != 0x28B4E2C1u)
        return;
    pamf_registration_count++;
    pamf_registration_name_matches =
        name && strcmp(name, "cellPamfReaderSetStreamWithTypeAndIndex") == 0;
    registered_pamf_handler = handler;
}

static int failures;
#define CHECK(condition, label) do { \
    if (condition) printf("[PASS] %s\n", label); \
    else { printf("[FAIL] %s\n", label); failures++; } \
} while (0)

#define READER_EA 0x1000u
#define PAMF_EA   0x10000u
#define EA(value) ((CellPamfReader*)(uintptr_t)(value))

typedef uint64_t (*hle_generic)(uint64_t, uint64_t, uint64_t, uint64_t,
                                uint64_t, uint64_t, uint64_t, uint64_t);

/* ppu_hle.cpp calls ordinary handlers through this eight-GPR adapter shape;
 * the guest reader pointer remains an EA until pamf_get translates it. */
static s32 call_set_type_index(uint32_t reader_ea, uint64_t stream_type,
                               uint64_t stream_index)
{
    hle_generic handler = (hle_generic)(uintptr_t)registered_pamf_handler;
    return (s32)handler(reader_ea, stream_type, stream_index, 0, 0, 0, 0, 0);
}

static void put16(uint32_t ea, uint16_t value)
{
    vm_base[ea] = (uint8_t)(value >> 8);
    vm_base[ea + 1] = (uint8_t)value;
}

static void build_header(void)
{
    static const uint8_t raw_types[] = {
        PAMF_RAW_TYPE_M2V, PAMF_RAW_TYPE_AVC,
        PAMF_RAW_TYPE_ATRAC3PLUS, PAMF_RAW_TYPE_AVC,
    };
    vm_write32(PAMF_EA + PAMF_OFF_MAGIC, CELL_PAMF_MAGIC);
    vm_write32(PAMF_EA + PAMF_OFF_VERSION, 0x00040100);
    vm_write32(PAMF_EA + PAMF_OFF_DATA_OFFSET, 0x800);
    vm_write32(PAMF_EA + PAMF_OFF_DATA_SIZE, 0x100);
    vm_write32(PAMF_EA + PAMF_OFF_STREAM_TABLE, 0x30);
    put16(PAMF_EA + PAMF_OFF_NUM_STREAMS, (uint16_t)(sizeof(raw_types) / sizeof(raw_types[0])));
    vm_write32(PAMF_EA + PAMF_OFF_PRESENT_START, 0);
    vm_write32(PAMF_EA + PAMF_OFF_PRESENT_END, 0);
    vm_write32(PAMF_EA + PAMF_OFF_MUX_RATE, 0);
    vm_write32(PAMF_EA + PAMF_OFF_EP_OFFSET, 0x100);
    vm_write32(PAMF_EA + PAMF_OFF_EP_COUNT, 0);
    for (uint32_t i = 0; i < sizeof(raw_types) / sizeof(raw_types[0]); i++)
        vm_base[PAMF_EA + 0x30 + i * PAMF_STREAM_DESC_SIZE] = raw_types[i];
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
    CHECK(pamf_registration_count == 1 && pamf_registration_name_matches &&
          registered_pamf_handler != NULL,
          "generated runtime HLE table registers the verified NID and symbol");
    if (!registered_pamf_handler) {
        free(vm_base);
        return 2;
    }

    CHECK(CELL_PAMF_ERROR_STREAM_NOT_FOUND == 0x80610501u,
          "libpamf stream-not-found code matches the SDK");
    CHECK(CELL_PAMF_ERROR_INVALID_PAMF == 0x80610502u,
          "libpamf invalid-PAMF code matches the SDK");
    CHECK(CELL_PAMF_ERROR_INVALID_ARG == 0x80610503u,
          "libpamf invalid-argument code matches the SDK");
    CHECK(CELL_PAMF_ERROR_EP_NOT_FOUND == 0x80610507u,
          "libpamf entry-point code matches the SDK");
    CHECK(CELL_PAMF_ERROR_NOT_AVAILABLE == 0x80610508u,
          "libpamf not-available code matches the SDK");

    CHECK(call_set_type_index(
              READER_EA, CELL_PAMF_STREAM_TYPE_AVC, 0) ==
              (s32)CELL_PAMF_ERROR_INVALID_ARG,
          "uninitialized reader returns invalid-argument");
    CHECK(call_set_type_index(
              0, CELL_PAMF_STREAM_TYPE_AVC, 0) ==
              (s32)CELL_PAMF_ERROR_INVALID_ARG,
          "null reader returns invalid-argument");

    build_header();
    CHECK(cellPamfReaderInitialize(EA(READER_EA), (void*)(uintptr_t)PAMF_EA,
                                   0x800, 0) == CELL_OK,
          "valid PAMF reader initializes");
    CHECK(cellPamfReaderGetStreamIndex(EA(READER_EA)) == 0,
          "reader begins at absolute stream zero");

    CHECK(call_set_type_index(
              READER_EA, CELL_PAMF_STREAM_TYPE_AVC, 0) == CELL_OK &&
          cellPamfReaderGetStreamIndex(EA(READER_EA)) == 1,
          "type-relative AVC index zero selects absolute stream one");
    CHECK(call_set_type_index(
              READER_EA, CELL_PAMF_STREAM_TYPE_AVC, 1) == CELL_OK &&
          cellPamfReaderGetStreamIndex(EA(READER_EA)) == 3,
          "type-relative AVC index one selects absolute stream three");
    CHECK(call_set_type_index(
              READER_EA, CELL_PAMF_STREAM_TYPE_M2V, 0) == CELL_OK &&
          cellPamfReaderGetStreamIndex(EA(READER_EA)) == 0,
          "a different stream type selects its matching stream");

    CHECK(call_set_type_index(
              READER_EA, CELL_PAMF_STREAM_TYPE_AVC, 2) ==
              (s32)CELL_PAMF_ERROR_STREAM_NOT_FOUND &&
          cellPamfReaderGetStreamIndex(EA(READER_EA)) == 0,
          "missing type-relative index returns stream-not-found without changing state");
    CHECK(call_set_type_index(
              READER_EA, 0xFF, 0) ==
              (s32)CELL_PAMF_ERROR_STREAM_NOT_FOUND,
          "unknown stream type returns stream-not-found");
    CHECK(call_set_type_index(
              READER_EA, CELL_PAMF_STREAM_TYPE_AVC, 4) ==
              (s32)CELL_PAMF_ERROR_INVALID_ARG,
          "index outside the total stream count returns invalid-argument");

    free(vm_base);
    if (failures) {
        fprintf(stderr, "FAIL: %d cellPamf type/index check(s)\n", failures);
        return 1;
    }
    puts("PASS: cellPamf type/index guest behavior and error codes");
    return 0;
}
