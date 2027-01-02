#include "hle/Hle.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dirent.h>
#include <fstream>
#include <set>
#include <sys/stat.h>
#include <sstream>

#include "runtime/PpuState.h"
#include "runtime/Runtime.h"
#include "spurs/Spurs.h"

namespace port {
namespace {

constexpr uint32_t CELL_OK = 0;
constexpr uint32_t CELL_ENOENT = 0x80010002u;
constexpr uint32_t CELL_EBADF = 0x80010009u;
constexpr uint32_t CELL_EINVAL = 0x80010016u;
constexpr uint32_t CELL_ENOMEM = 0x80010004u;
constexpr uint32_t CELL_ENOSYS = 0x8001003Cu;  // exported function is not supported

std::string guestCString(PpuState& s, uint64_t addr, size_t maxLen = 512) {
    std::string out;
    if (addr == 0 || s.mem == nullptr) return out;
    for (size_t i = 0; i < maxLen; i++) {
        if (addr + i >= s.mem->size()) break;
        uint8_t c = s.mem->r8(addr + i);
        if (c == 0) break;
        out.push_back(static_cast<char>(c));
    }
    return out;
}

void guestWriteString(PpuState& s, uint64_t addr, const char* text, uint64_t size) {
    if (addr == 0 || size == 0) return;
    const size_t n = std::strlen(text);
    for (uint64_t i = 0; i < size; i++) {
        s.mem->w8(addr + i, i < n ? static_cast<uint8_t>(text[i]) : 0);
    }
}

std::string hostRoot() {
    const char* r = std::getenv("PS3PORT_FS_ROOT");
    return r ? std::string(r) : std::string();
}

// Resolves a guest path to candidate host paths. PS3PORT_FS_ROOT may point to
// the folder that contains PS3_GAME, to PS3_GAME itself, or directly to USRDIR.
std::vector<std::string> hostCandidates(const std::string& guestPath) {
    std::vector<std::string> out;
    const std::string root = hostRoot();
    if (root.empty()) return out;
    std::string p = guestPath;
    while (!p.empty() && p[0] == '/') p.erase(p.begin());
    auto add = [&](const std::string& rel) {
        std::string c = root;
        if (!rel.empty()) c += "/" + rel;
        out.push_back(c);
    };
    if (p.empty()) { add(""); return out; }
    add(p);
    auto restAfter = [&](const char* prefix, std::string& rest) {
        const size_t n = std::strlen(prefix);
        if (p.size() >= n && p.compare(0, n, prefix) == 0) { rest = p.substr(n); return true; }
        return false;
    };
    std::string rest;
    if (restAfter("dev_bdvd/", rest)) {
        add(rest);
        if (rest == "PS3_GAME/USRDIR") add("");
    }
    if (restAfter("dev_bdvd/PS3_GAME/USRDIR/", rest)) {
        add(rest);
        add("PS3_GAME/USRDIR/" + rest);
        add("USRDIR/" + rest);
    }
    if (restAfter("dev_hdd0/", rest)) {
        add(rest);
    }
    if (restAfter("FIOS-UNREALENGINE3/", rest)) {
        add(rest);
        add("PS3_GAME/USRDIR/" + rest);
        add("USRDIR/" + rest);
    }
    return out;
}

bool hostStat(const std::string& guestPath, bool& isDir, uint64_t& size, int64_t& mtime) {
    for (const std::string& c : hostCandidates(guestPath)) {
        struct stat st{};
        if (::stat(c.c_str(), &st) == 0) {
            isDir = S_ISDIR(st.st_mode);
            size = static_cast<uint64_t>(st.st_size);
            mtime = static_cast<int64_t>(st.st_mtime);
            return true;
        }
    }
    return false;
}

std::string findHostFile(const std::string& guestPath) {
    for (const std::string& c : hostCandidates(guestPath)) {
        struct stat st{};
        if (::stat(c.c_str(), &st) == 0 && !S_ISDIR(st.st_mode)) return c;
    }
    return std::string();
}

bool loadHostFile(const std::string& path, std::vector<uint8_t>& out) {
    for (const std::string& c : hostCandidates(path)) {
        struct stat st{};
        if (::stat(c.c_str(), &st) != 0 || S_ISDIR(st.st_mode)) continue;
        std::ifstream in(c, std::ios::binary);
        if (!in) continue;
        out.assign((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        return true;
    }
    return false;
}

bool hostDirListing(const std::string& guestPath, std::vector<std::pair<std::string, bool>>& out) {
    for (const std::string& c : hostCandidates(guestPath)) {
        DIR* d = ::opendir(c.c_str());
        if (!d) continue;
        std::set<std::string> names;
        while (struct dirent* e = ::readdir(d)) {
            std::string n = e->d_name;
            if (n == "." || n == "..") continue;
            names.insert(n);
        }
        ::closedir(d);
        for (const std::string& n : names) {
            struct stat st{};
            bool isDir = false;
            if (::stat((c + "/" + n).c_str(), &st) == 0) isDir = S_ISDIR(st.st_mode);
            out.push_back({n, isDir});
        }
        return true;
    }
    return false;
}

// ---- cellSysutil -----------------------------------------------------------

void hle_cellSysutilRegisterCallback(PpuState& s) {
    // (slot, func, userdata): callbacks are stored in guest memory by the game;
    // the runtime keeps no dispatcher yet.
    s.gpr[3] = CELL_OK;
}
void hle_cellSysutilUnregisterCallback(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellSysutilCheckCallback(PpuState& s) {
    if (s.rt) s.rt->wakeAllBlocked();
    s.gpr[3] = CELL_OK;
}
void hle_cellSysutilGetSystemParamInt(PpuState& s) {
    // r3 = id, r4 = pointer to value.
    const uint32_t id = static_cast<uint32_t>(s.gpr[3]);
    uint32_t value = 0;
    switch (id) {
        case 0x001: value = 0; break;  // LANG (Japanese=0, English=1)
        case 0x002: value = 0; break;  // ENTER_BUTTON_ASSIGN
        case 0x011: value = 0; break;  // LIMIT_CPU_USAGE
        default: value = 0; break;
    }
    if (s.gpr[4]) s.mem->w32(s.gpr[4], value);
    s.gpr[3] = CELL_OK;
}
void hle_cellSysutilGetSystemParamString(PpuState& s) {
    // (id, buf, bufsize)
    guestWriteString(s, s.gpr[4], "user", s.gpr[5]);
    s.gpr[3] = CELL_OK;
}
void hle_cellSysutilExit(PpuState& s) { s.rt->halt(static_cast<int>(s.gpr[3] & 0xFF)); }

void hle_cellVideoOutConfigure(PpuState& s) {
    // (videoOut, config*, option*, waitForEvent)
    s.rt->log("HLE cellVideoOutConfigure");
    s.gpr[3] = CELL_OK;
}
void hle_cellVideoOutGetDeviceInfo(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellVideoOutGetNumberOfDevice(PpuState& s) {
    s.gpr[3] = (static_cast<uint32_t>(s.gpr[3]) == 0) ? 1 : 0;
}
void hle_cellVideoOutGetResolution(PpuState& s) {
    // (resolutionId, CellVideoOutResolution* {u16 width, u16 height})
    const uint32_t id = static_cast<uint32_t>(s.gpr[3]);
    uint16_t w = 1280, h = 720;
    switch (id) {
        case 1: w = 1920; h = 1080; break;  // 1080
        case 2: w = 1280; h = 720; break;   // 720
        case 3: w = 720; h = 480; break;    // 480
        case 4: w = 720; h = 576; break;    // 576
        default: w = 1280; h = 720; break;
    }
    if (s.gpr[4]) {
        s.mem->w16(s.gpr[4], w);
        s.mem->w16(s.gpr[4] + 2, h);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellVideoOutGetResolutionAvailability(PpuState& s) {
    (void)s;  // not_an_error(1) when available
    s.gpr[3] = 1;
}
void hle_cellAudioOutConfigure(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellAudioOutGetDeviceInfo(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellAudioOutGetNumberOfDevice(PpuState& s) {
    s.gpr[3] = (static_cast<uint32_t>(s.gpr[3]) == 0) ? 1 : 0;
}
void hle_cellAudioOutGetState(PpuState& s) {
    // (audioOut, deviceIndex, CellAudioOutState*)
    if (s.gpr[5]) {
        for (int i = 0; i < 24; i++) s.mem->w8(s.gpr[5] + static_cast<uint64_t>(i), 0);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellAudioOutGetSoundAvailability(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellAudioOutGetConfiguration(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellSaveDataAutoSave2(PpuState& s) { s.rt->log("HLE cellSaveDataAutoSave2"); s.gpr[3] = CELL_OK; }
void hle_cellSaveDataAutoLoad2(PpuState& s) { s.rt->log("HLE cellSaveDataAutoLoad2"); s.gpr[3] = CELL_OK; }
void hle_cellSaveDataDelete2(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellSysCacheMount(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellStorageDataImport(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellMsgDialogOpen2(PpuState& s) { s.rt->log("HLE cellMsgDialogOpen2"); s.gpr[3] = CELL_OK; }
void hle_cellMsgDialogAbort(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellOskDialogLoadAsync(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellOskDialogUnloadAsync(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellOskDialogAbort(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellOskDialogSetKeyLayoutOption(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellOskDialogSetInitialKeyLayout(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellOskDialogSetDeviceMask(PpuState& s) { s.gpr[3] = CELL_OK; }

// ---- cellGcmSys ------------------------------------------------------------

void hle_cellGcmInit(PpuState& s) {
    // Test fixture convention: (bodySize, cmdSize, ioAddress) in r3/r4/r5.
    const uint64_t io = s.gpr[5];
    if (io != 0) {
        s.rt->rsx().initFifo(io, io + 0x1000, 0x10000);
    }
    s.gpr[3] = CELL_OK;
}
static uint64_t g_gcmBegin = 0, g_gcmEnd = 0, g_gcmControl = 0;
static uint64_t g_flipHandler = 0, g_flipArg = 0;
static uint64_t g_vblankHandler = 0, g_vblankArg = 0;
void hle_cellGcmInitBody(PpuState& s) {
    // _cellGcmInitBody(CellGcmContextData** context, u32 cmdSize, u32 ioSize, u32 ioAddress)
    const uint64_t context = s.gpr[3];
    const uint32_t cmdSize = static_cast<uint32_t>(s.gpr[4]);
    const uint64_t io = s.gpr[6];
    uint64_t begin = 0, end = 0;
    if (io != 0 && cmdSize >= 0x2000 && io + cmdSize <= s.mem->size()) {
        begin = io + 0x1000;
        end = io + cmdSize - 4;
    } else {
        const uint64_t bufSize = cmdSize >= 0x2000 ? (cmdSize + 0xFFF) & ~0xFFFull : 0x100000ull;
        const uint64_t buf = s.rt->allocGuestMemory(bufSize);
        if (buf == 0) { s.gpr[3] = CELL_ENOMEM; return; }
        begin = buf + 0x1000;
        end = buf + bufSize - 4;
    }
    const uint64_t ctx = s.rt->allocGuestMemory(0x100);
    const uint64_t desc = s.rt->allocGuestMemory(0x10);
    if (g_gcmControl == 0) g_gcmControl = s.rt->allocGuestMemory(0x100);
    if (ctx == 0 || desc == 0 || g_gcmControl == 0) { s.gpr[3] = CELL_ENOMEM; return; }
    // CellGcmContextData: +0 begin, +4 end, +8 current, +C callback descriptor.
    s.mem->w32(desc, static_cast<uint32_t>(s.rt->gcmCallbackTrampoline()));
    s.mem->w32(desc + 4, static_cast<uint32_t>(s.gpr[2]));
    s.mem->w32(ctx + 0, static_cast<uint32_t>(begin));
    s.mem->w32(ctx + 4, static_cast<uint32_t>(end));
    s.mem->w32(ctx + 8, static_cast<uint32_t>(begin));
    s.mem->w32(ctx + 0xC, static_cast<uint32_t>(desc));
    // CellGcmControl: +0 put, +4 get, +8 ref (reference fence).
    s.mem->w32(g_gcmControl + 0, static_cast<uint32_t>(begin));
    s.mem->w32(g_gcmControl + 4, static_cast<uint32_t>(begin));
    s.mem->w32(g_gcmControl + 8, 0);
    if (context) s.mem->w32(context, static_cast<uint32_t>(ctx));
    g_gcmBegin = begin;
    g_gcmEnd = end;
    char b[180];
    std::snprintf(b, sizeof b, "HLE _cellGcmInitBody: context=0x%llX cmd=0x%X io=0x%llX -> ctx=0x%llX buf=0x%llX..0x%llX",
                  static_cast<unsigned long long>(context), cmdSize,
                  static_cast<unsigned long long>(io), static_cast<unsigned long long>(ctx),
                  static_cast<unsigned long long>(begin), static_cast<unsigned long long>(end));
    s.rt->log(b);
    if (io != 0) {
        const uint32_t fifoSize = cmdSize > 0 ? (cmdSize & ~3u) : 0x10000u;
        s.rt->rsx().initFifo(io, io + 0x1000, fifoSize);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmGetControlRegister(PpuState& s) {
    if (g_gcmControl == 0) g_gcmControl = s.rt->allocGuestMemory(0x100);
    s.gpr[3] = static_cast<uint32_t>(g_gcmControl);
}
void hle_cellGcmCallback(PpuState& s) {
    // Called by libgcm when the command buffer is full: wrap current back to begin.
    const uint64_t ctx = s.gpr[3];
    if (ctx != 0) {
        const uint32_t begin = s.mem->r32(ctx + 0);
        s.mem->w32(ctx + 8, begin);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetClearColor(PpuState& s) {
    // cellGcmSetClearColor(CellGcmContextData* context, u32 color)
    const uint32_t color = static_cast<uint32_t>(s.gpr[4]);
    if (!s.rt->rsx().fifoReady()) {
        s.gpr[3] = 1;
        return;
    }
    s.rt->rsx().pushMethods(s, {{NV4097_SET_COLOR_CLEAR_VALUE, {color}}});
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetClearSurface(PpuState& s) {
    // cellGcmSetClearSurface(CellGcmContextData* context, u32 flags)
    const uint32_t flags = static_cast<uint32_t>(s.gpr[4]);
    if (!s.rt->rsx().fifoReady()) {
        s.gpr[3] = 1;
        return;
    }
    s.rt->rsx().pushMethods(s, {{NV4097_CLEAR_SURFACE, {flags}}});
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetFlip(PpuState& s) {
    // cellGcmSetFlip(CellGcmContextData* context, u8 id)
    if (!s.rt->rsx().fifoReady()) {
        s.gpr[3] = 1;
        return;
    }
    s.rt->rsx().pushMethods(s, {{RSX_FLIP, {}}});
    s.rt->rsx().process(s);
    // Invoke the game's flip handler if one was registered.
    if (g_flipHandler != 0) {
        std::fprintf(stderr, "flip: calling handler 0x%llX arg=0x%llX\n", (unsigned long long)g_flipHandler, (unsigned long long)g_flipArg);
        const uint64_t prevR3 = s.gpr[3];
        s.gpr[3] = g_flipArg;
        s.dispatch(g_flipHandler);
        s.gpr[3] = prevR3;
        std::fprintf(stderr, "flip: handler returned\n");
    } else {
        std::fprintf(stderr, "flip: no handler registered\n");
    }
    // Vblank handler is stored but not invoked synchronously: calling it here
    // can re-enter the guest and deadlock. The game relies on the flip handler.
    (void)g_vblankHandler;
    (void)g_vblankArg;
    // Mark the flip as completed immediately so the game does not spin on
    // the control register waiting for RSX.
    if (g_gcmControl != 0) {
        const uint32_t begin = g_gcmBegin != 0 ? static_cast<uint32_t>(g_gcmBegin) : 0;
        s.mem->w32(g_gcmControl + 0, begin);
        s.mem->w32(g_gcmControl + 4, begin);
        s.mem->w32(g_gcmControl + 8, 0xFFFFFFFFu);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetFlipImmediate(PpuState& s) {
    if (s.rt->rsx().fifoReady()) {
        s.rt->rsx().pushMethods(s, {{RSX_FLIP, {}}});
        s.rt->rsx().process(s);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetWaitFlip(PpuState& s) {
    if (s.rt->rsx().fifoReady()) s.rt->rsx().process(s);
    if (g_gcmControl != 0) {
        const uint32_t begin = g_gcmBegin != 0 ? static_cast<uint32_t>(g_gcmBegin) : 0;
        s.mem->w32(g_gcmControl + 0, begin);
        s.mem->w32(g_gcmControl + 4, begin);
        s.mem->w32(g_gcmControl + 8, 0xFFFFFFFFu);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmFlush(PpuState& s) {
    if (s.rt->rsx().fifoReady()) s.rt->rsx().process(s);
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetDisplayBuffer(PpuState& s) {
    // (id, offset, pitch, width, height)
    s.rt->setDisplayBuffer(static_cast<uint32_t>(s.gpr[4]), static_cast<uint32_t>(s.gpr[7]),
                           static_cast<uint32_t>(s.gpr[8]), static_cast<uint32_t>(s.gpr[6]));
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetFlipMode(PpuState& s) { (void)s; s.gpr[3] = CELL_OK; }
void hle_cellGcmSetFlipHandler(PpuState& s) {
    // cellGcmSetFlipHandler(handler, arg)
    g_flipHandler = s.gpr[3];
    g_flipArg = s.gpr[4];
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetVBlankHandler(PpuState& s) {
    g_vblankHandler = s.gpr[3];
    g_vblankArg = s.gpr[4];
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmSetUserHandler(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellGcmSetGraphicsHandler(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellGcmAddressToOffset(PpuState& s) {
    // A reference command (NV4097_SET_REFERENCE, method 0x1D90) just written
    // before the current pointer is retired immediately: mirror its value into
    // the control block's ref field so reference fences do not spin.
    if (g_gcmControl != 0 && s.gpr[3] >= 8) {
        if (s.mem->r32(s.gpr[3] - 8) == 0x00040050u) {
            s.mem->w32(g_gcmControl + 8, s.mem->r32(s.gpr[3] - 4));
        }
    }
    if (s.gpr[4]) s.mem->w32(s.gpr[4], static_cast<uint32_t>(s.gpr[3]) & 0x0FFFFFFFu);
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmMapMainMemory(PpuState& s) {
    if (s.gpr[5]) s.mem->w32(s.gpr[5], static_cast<uint32_t>(s.gpr[3]) & 0x0FFFFFFFu);
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmGetConfiguration(PpuState& s) {
    if (s.gpr[3]) {
        for (int i = 0; i < 64; i++) s.mem->w8(s.gpr[3] + static_cast<uint64_t>(i), 0);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellGcmGetLabelAddress(PpuState& s) {
    // Labels live in RSX local memory on real hardware. Keep them in guest RAM
    // so PPU code can read and write them directly.
    static uint64_t labelBase = 0;
    if (labelBase == 0) {
        labelBase = s.rt->allocGuestMemory(0x4000);
        if (labelBase == 0) { s.gpr[3] = 0; return; }
    }
    s.gpr[3] = labelBase + (static_cast<uint32_t>(s.gpr[3]) & 0xFFu) * 0x10u;
}
void hle_cellGcmGetTimeStamp(PpuState& s) { s.gpr[3] = static_cast<uint32_t>(s.rt->ticks()); }
void hle_cellGcmOk(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellGcmGetDefaultCommandWordSize(PpuState& s) { s.gpr[3] = 0x100; }
void hle_cellGcmGetDefaultSegmentWordSize(PpuState& s) { s.gpr[3] = 0x20; }
void hle_cellGcmGetTiledPitchSize(PpuState& s) {
    const uint32_t v = static_cast<uint32_t>(s.gpr[3]);
    s.gpr[3] = v ? ((v + 0xFFu) & ~0xFFu) : 0;
}

// ---- cellPad / sys_io ------------------------------------------------------

void hle_cellPadInit(PpuState& s) {
    s.rt->setPadEnabled(true);
    s.gpr[3] = CELL_OK;
}
void hle_cellPadEnd(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellPadGetData(PpuState& s) {
    // (port, CellPadData*): +0 s32 len (=24), +4 u16 button[8], +20 u32 reserved
    const uint64_t out = s.gpr[4];
    if (out != 0) {
        const uint32_t buttons = s.rt->padButtons();
        s.mem->w32(out, 24);
        for (int i = 0; i < 8; i++) s.mem->w16(out + 4 + static_cast<uint64_t>(i) * 2, 0);
        s.mem->w16(out + 4, static_cast<uint16_t>(buttons & 0xFFFFu));
        s.mem->w16(out + 6, static_cast<uint16_t>((buttons >> 16) & 0xFFFFu));
        s.mem->w32(out + 20, 0);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellPadGetInfo2(PpuState& s) {
    // (CellPadInfo2* info): write max_connect=1, port_max=1, port_set=1, port_off=0
    if (s.gpr[3]) {
        for (int i = 0; i < 64; i++) s.mem->w8(s.gpr[3] + static_cast<uint64_t>(i), 0);
        s.mem->w32(s.gpr[3] + 0, 1);
        s.mem->w32(s.gpr[3] + 4, 1);
        s.mem->w32(s.gpr[3] + 8, 1);
        s.mem->w32(s.gpr[3] + 12, 0);
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellPadOk(PpuState& s) { s.gpr[3] = CELL_OK; }

// ---- sys_fs ----------------------------------------------------------------

void writeStatSize(PpuState& s, uint64_t sb, bool isDir, uint64_t size, int64_t mtime) {
    if (sb == 0) return;
    for (int i = 0; i < 64; i++) s.mem->w8(sb + static_cast<uint64_t>(i), 0);
    const uint32_t dirMode = 0040755;   // CELL_FS_S_IFDIR | rwxr-xr-x
    const uint32_t fileMode = 0100644;  // CELL_FS_S_IFREG | rw-r--r--
    s.mem->w32(sb + 0, isDir ? dirMode : fileMode);
    if (mtime != 0) {
        s.mem->w64(sb + 16, static_cast<uint64_t>(mtime));
        s.mem->w64(sb + 24, static_cast<uint64_t>(mtime));
        s.mem->w64(sb + 32, static_cast<uint64_t>(mtime));
    }
    s.mem->w64(sb + 40, isDir ? 0 : size);
    s.mem->w64(sb + 48, 4096);
    s.mem->w64(sb + 56, isDir ? 0 : (size + 511) / 512);
}

void writeStat(PpuState& s, uint64_t sb, const Runtime::GuestFile& f) {
    uint64_t size = 0;
    if (!f.isDir) size = f.hostPath.empty() ? static_cast<uint64_t>(f.data.size()) : f.hostSize;
    writeStatSize(s, sb, f.isDir, size, 0);
}

void hle_cellFsOpen(PpuState& s) {
    // (path, flags, u32* fd, arg, size)
    const std::string path = guestCString(s, s.gpr[3]);
    const uint32_t flags = static_cast<uint32_t>(s.gpr[4]);
    { char b[260]; std::snprintf(b, sizeof b, "HLE cellFsOpen path='%s' flags=0x%X lr=%llX", path.c_str(), flags, (unsigned long long)s.lr); s.rt->log(b); }
    const uint64_t fdOut = s.gpr[5];
    if (path.empty() || fdOut == 0) {
        s.gpr[3] = CELL_EINVAL;
        return;
    }
    auto& files = s.rt->files();
    Runtime::GuestFile* found = nullptr;
    for (auto& kv : files) {
        if (kv.second.path == path && !kv.second.isDir) {
            found = &kv.second;
            break;
        }
    }
    if (found == nullptr) {
        const bool create = (flags & 0x40u) != 0;  // CELL_FS_O_CREAT (000100 octal)
        Runtime::GuestFile f;
        f.path = path;
        const bool trunc = (flags & 0x200u) != 0;  // CELL_FS_O_TRUNC (001000 octal)
        if (create || trunc) {
            // Files the game creates or truncates live in RAM.
            std::vector<uint8_t> disk;
            if (!trunc && loadHostFile(path, disk)) f.data = std::move(disk);
        } else {
            // Read-only open of a host game file: stream from disk.
            const std::string hp = findHostFile(path);
            if (!hp.empty()) {
                struct stat st{};
                ::stat(hp.c_str(), &st);
                f.hostPath = hp;
                f.hostSize = static_cast<uint64_t>(st.st_size);
            } else if (s.rt->dirs().count(path) == 0) {
                char b[160];
                std::snprintf(b, sizeof b, "HLE cellFsOpen: ENOENT %s (flags=0x%X)", path.c_str(), flags);
                s.rt->log(b);
                s.gpr[3] = CELL_ENOENT;
                return;
            }
        }
        const int fd = s.rt->allocFd();
        found = &files[fd];
        *found = std::move(f);
        s.mem->w32(fdOut, static_cast<uint32_t>(fd));
    } else {
        if (flags & 0x200u) {
            found->data.clear();
            found->hostPath.clear();
            found->hostSize = 0;
        }
        found->pos = 0;
        const int fd = s.rt->allocFd();
        Runtime::GuestFile copy = *found;
        files[fd] = std::move(copy);
        s.mem->w32(fdOut, static_cast<uint32_t>(fd));
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellFsClose(PpuState& s) {
    auto& files = s.rt->files();
    auto it = files.find(static_cast<int>(s.gpr[3]));
    if (it == files.end()) {
        s.gpr[3] = CELL_EBADF;
        return;
    }
    files.erase(it);
    s.gpr[3] = CELL_OK;
}
void hle_cellFsRead(PpuState& s) {
    // (fd, buf, nbytes, u64* nread)
    auto& files = s.rt->files();
    auto it = files.find(static_cast<int>(s.gpr[3]));
    if (it == files.end() || it->second.isDir) {
        s.gpr[3] = CELL_EBADF;
        return;
    }
    Runtime::GuestFile& f = it->second;
    const uint64_t total = f.hostPath.empty() ? static_cast<uint64_t>(f.data.size()) : f.hostSize;
    const uint64_t n = std::min<uint64_t>(s.gpr[5], total > f.pos ? total - f.pos : 0);
    if (n > 0 && !f.hostPath.empty()) {
        std::ifstream in(f.hostPath, std::ios::binary);
        if (!in) {
            s.gpr[3] = CELL_EBADF;
            return;
        }
        in.seekg(static_cast<std::streamoff>(f.pos));
        std::vector<char> buf(static_cast<size_t>(std::min<uint64_t>(n, 1u << 20)));
        uint64_t done = 0;
        while (done < n) {
            const size_t chunk = static_cast<size_t>(std::min<uint64_t>(buf.size(), n - done));
            in.read(buf.data(), static_cast<std::streamsize>(chunk));
            const size_t got = static_cast<size_t>(in.gcount());
            for (size_t i = 0; i < got; i++) {
                s.mem->w8(s.gpr[4] + done + i, static_cast<uint8_t>(buf[i]));
            }
            done += got;
            if (got < chunk) break;
        }
        f.pos += done;
        if (s.gpr[6]) s.mem->w64(s.gpr[6], done);
        s.gpr[3] = CELL_OK;
        return;
    }
    for (uint64_t i = 0; i < n; i++) s.mem->w8(s.gpr[4] + i, f.data[static_cast<size_t>(f.pos + i)]);
    f.pos += n;
    if (s.gpr[6]) s.mem->w64(s.gpr[6], n);
    s.gpr[3] = CELL_OK;
}
void hle_cellFsWrite(PpuState& s) {
    // (fd, buf, nbytes, u64* nwrite)
    auto& files = s.rt->files();
    auto it = files.find(static_cast<int>(s.gpr[3]));
    if (it == files.end() || it->second.isDir) {
        s.gpr[3] = CELL_EBADF;
        return;
    }
    Runtime::GuestFile& f = it->second;
    if (!f.hostPath.empty()) {
        // Writing a host file: pull its content into RAM first.
        std::vector<uint8_t> disk;
        loadHostFile(f.path, disk);
        f.data = std::move(disk);
        f.hostPath.clear();
        f.hostSize = 0;
    }
    const uint64_t n = s.gpr[5];
    if (f.pos + n > f.data.size()) f.data.resize(static_cast<size_t>(f.pos + n));
    for (uint64_t i = 0; i < n; i++) f.data[static_cast<size_t>(f.pos + i)] = s.mem->r8(s.gpr[4] + i);
    f.pos += n;
    if (s.gpr[6]) s.mem->w64(s.gpr[6], n);
    s.gpr[3] = CELL_OK;
}
void hle_cellFsLseek(PpuState& s) {
    // (fd, s64 offset, whence, u64* pos)
    auto& files = s.rt->files();
    auto it = files.find(static_cast<int>(s.gpr[3]));
    if (it == files.end() || it->second.isDir) {
        s.gpr[3] = CELL_EBADF;
        return;
    }
    Runtime::GuestFile& f = it->second;
    const int64_t off = static_cast<int64_t>(s.gpr[4]);
    const uint32_t whence = static_cast<uint32_t>(s.gpr[5]);
    const uint64_t total = f.hostPath.empty() ? static_cast<uint64_t>(f.data.size()) : f.hostSize;
    int64_t base = 0;
    if (whence == 1) base = static_cast<int64_t>(f.pos);
    else if (whence == 2) base = static_cast<int64_t>(total);
    int64_t np = base + off;
    if (np < 0) np = 0;
    f.pos = static_cast<uint64_t>(np);
    if (s.gpr[6]) s.mem->w64(s.gpr[6], f.pos);
    s.gpr[3] = CELL_OK;
}
void hle_cellFsStat(PpuState& s) {
    // (path, CellFsStat*)
    const std::string path = guestCString(s, s.gpr[3]);
    for (auto& kv : s.rt->files()) {
        if (kv.second.path == path && !kv.second.isDir) {
            writeStat(s, s.gpr[4], kv.second);
            s.gpr[3] = CELL_OK;
            return;
        }
    }
    if (s.rt->dirs().count(path)) {
        Runtime::GuestFile d;
        d.isDir = true;
        d.path = path;
        writeStat(s, s.gpr[4], d);
        s.gpr[3] = CELL_OK;
        return;
    }
    {
        bool isDir = false;
        uint64_t size = 0;
        int64_t mtime = 0;
        if (hostStat(path, isDir, size, mtime)) {
            writeStatSize(s, s.gpr[4], isDir, size, mtime);
            s.gpr[3] = CELL_OK;
            return;
        }
    }
    if (s.gpr[4]) {
        for (int i = 0; i < 64; i++) s.mem->w8(s.gpr[4] + static_cast<uint64_t>(i), 0);
    }
    {
        static std::set<std::string> seen;
        if (seen.insert(path).second) {
            char b[260]; std::snprintf(b, sizeof b, "HLE cellFsStat ENOENT path='%s' lr=%llX", path.c_str(), (unsigned long long)s.lr);
            s.rt->log(b);
        }
    }
    s.gpr[3] = CELL_ENOENT;
}
void hle_cellFsFstat(PpuState& s) {
    auto& files = s.rt->files();
    auto it = files.find(static_cast<int>(s.gpr[3]));
    if (it == files.end()) {
        s.gpr[3] = CELL_EBADF;
        return;
    }
    writeStat(s, s.gpr[4], it->second);
    s.gpr[3] = CELL_OK;
}
void hle_cellFsMkdir(PpuState& s) {
    const std::string path = guestCString(s, s.gpr[3]);
    if (!path.empty()) s.rt->dirs().insert(path);
    s.gpr[3] = CELL_OK;
}
struct GuestDirState {
    std::vector<std::pair<std::string, bool>> entries;
    size_t pos = 0;
};
std::map<int, GuestDirState> g_guestDirs;

void hle_cellFsOpendir(PpuState& s) {
    // (path, u32* fd)
    const std::string path = guestCString(s, s.gpr[3]);
    if (path.empty() || s.gpr[4] == 0) {
        s.gpr[3] = CELL_EINVAL;
        return;
    }
    const int fd = s.rt->allocFd();
    Runtime::GuestFile d;
    d.path = path;
    d.isDir = true;
    s.rt->files()[fd] = std::move(d);
    GuestDirState state;
    if (!hostDirListing(path, state.entries)) {
        // Guest-only directory: keep an empty listing.
    }
    g_guestDirs[fd] = std::move(state);
    s.mem->w32(s.gpr[4], static_cast<uint32_t>(fd));
    s.gpr[3] = CELL_OK;
}
void hle_cellFsReaddir(PpuState& s) {
    // (fd, CellFsDirent*, u64* nread): returns one entry per call.
    // CellFsDirent = { u8 d_type; u8 d_namlen; char d_name[256]; } (258 bytes).
    auto it = g_guestDirs.find(static_cast<int>(s.gpr[3]));
    uint64_t nread = 0;
    if (it != g_guestDirs.end() && it->second.pos < it->second.entries.size()) {
        const auto& e = it->second.entries[it->second.pos++];
        const uint64_t buf = s.gpr[4];
        if (buf != 0 && buf + 258 <= s.mem->size()) {
            for (int i = 0; i < 258; i++) s.mem->w8(buf + static_cast<uint64_t>(i), 0);
            const std::string& name = e.first;
            const size_t n = std::min<size_t>(name.size(), 255);
            for (size_t i = 0; i < n; i++) s.mem->w8(buf + 2 + i, static_cast<uint8_t>(name[i]));
            s.mem->w8(buf + 0, e.second ? 1 : 2);  // CELL_FS_TYPE_DIRECTORY / REGULAR
            s.mem->w8(buf + 1, static_cast<uint8_t>(n));
            nread = 258;
        }
    }
    if (s.gpr[5]) s.mem->w64(s.gpr[5], nread);
    s.gpr[3] = CELL_OK;
}
void hle_cellFsClosedir(PpuState& s) {
    g_guestDirs.erase(static_cast<int>(s.gpr[3]));
    s.rt->files().erase(static_cast<int>(s.gpr[3]));
    s.gpr[3] = CELL_OK;
}
void hle_cellFsUnlink(PpuState& s) {
    const std::string path = guestCString(s, s.gpr[3]);
    auto& files = s.rt->files();
    for (auto it = files.begin(); it != files.end();) {
        if (it->second.path == path && !it->second.isDir) it = files.erase(it);
        else ++it;
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellFsRename(PpuState& s) {
    const std::string from = guestCString(s, s.gpr[3]);
    const std::string to = guestCString(s, s.gpr[4]);
    for (auto& kv : s.rt->files()) {
        if (kv.second.path == from) kv.second.path = to;
    }
    s.gpr[3] = CELL_OK;
}
void hle_cellFsRmdir(PpuState& s) {
    s.rt->dirs().erase(guestCString(s, s.gpr[3]));
    s.gpr[3] = CELL_OK;
}
void hle_cellFsFsync(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellFsGetFreeSize(PpuState& s) {
    // (path, u32* block_size, u64* block_count)
    if (s.gpr[4]) s.mem->w32(s.gpr[4], 32768);
    if (s.gpr[5]) s.mem->w64(s.gpr[5], 100000);
    s.gpr[3] = CELL_OK;
}
void hle_cellFsUtime(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellFsSdataOpen(PpuState& s) { s.gpr[3] = CELL_ENOENT; }
void hle_cellFsSdataOpenByFd(PpuState& s) { s.gpr[3] = CELL_ENOENT; }

// ---- sysPrxForUser ---------------------------------------------------------

void hle_sys_time_get_system_time(PpuState& s) {
    if (s.gpr[3]) s.mem->w64(s.gpr[3], s.rt->ticks());
    s.gpr[3] = CELL_OK;
}
void hle_sys_memory_allocate(PpuState& s) {
    // (size, flags, u32* alloc_addr)
    const uint64_t size = (s.gpr[3] + 0xFFFF) & ~0xFFFFull;
    uint64_t addr = s.rt->allocGuestMemory(size);
    if (s.gpr[5]) s.mem->w32(s.gpr[5], static_cast<uint32_t>(addr));
    s.gpr[3] = addr == 0 ? 1 : 0;
}
void hle_sys_initialize_tls(PpuState& s) {
    // (u64 main_thread_id, u32 tls_seg_addr, u32 tls_seg_size, u32 tls_mem_size)
    // Allocate the TLS block and point r13 at its thread pointer. The system
    // area before r13 (0x7000 bytes) is part of the same allocation, because
    // code addresses per-thread data with negative offsets from r13.
    if (s.gpr[13] != 0) {
        s.gpr[3] = CELL_OK;
        return;
    }
    const uint64_t seg = s.gpr[4];
    const uint64_t segSize = s.gpr[5] & 0xFFFFFFFFu;
    const uint64_t memSize = s.gpr[6] & 0xFFFFFFFFu;
    const uint64_t tlsSize = std::max<uint64_t>(memSize, segSize) + 0x30;
    const uint64_t total = (tlsSize + 0x7000 + 0xFFFF) & ~0xFFFFull;
    const uint64_t base = s.rt->allocGuestMemory(total);
    if (base == 0) {
        s.rt->log("HLE sys_initialize_tls: out of memory");
        s.gpr[3] = CELL_ENOMEM;
        return;
    }
    const uint64_t tp = base + 0x7000 + 0x30;
    for (uint64_t i = 0; i < total; i++) s.mem->w8(base + i, 0);
    for (uint64_t i = 0; i < segSize; i++) {
        s.mem->w8(tp + i, seg > 0 ? s.mem->r8(seg + i) : 0);
    }
    s.gpr[13] = tp;
    char b[160];
    std::snprintf(b, sizeof b, "HLE sys_initialize_tls: tls=0x%llX size=0x%llX mem=0x%llX -> r13=0x%llX",
                  static_cast<unsigned long long>(seg), static_cast<unsigned long long>(segSize),
                  static_cast<unsigned long long>(memSize), static_cast<unsigned long long>(tp));
    s.rt->log(b);
    s.gpr[3] = CELL_OK;
}
void hle_sys_ppu_thread_create(PpuState& s) {
    // (u64* id, entry, arg, prio, stackSize, flags, name)
    std::string name;
    const uint64_t namePtr = s.gpr[9];
    if (namePtr) {
        for (int i = 0; i < 32; i++) {
            uint8_t c = s.mem->r8(namePtr + i);
            if (!c) break;
            name.push_back(static_cast<char>(c));
        }
    }
    const uint64_t id = s.rt->createThread(s.gpr[4], s.gpr[5], s.gpr[6], s.gpr[7], s.gpr[8], name);
    if (id == 0) { s.gpr[3] = CELL_ENOMEM; return; }
    if (s.gpr[3]) s.mem->w64(s.gpr[3], id);
    s.gpr[3] = CELL_OK;
}
void hle_sys_ppu_thread_exit(PpuState& s) { s.rt->exitCurrentThread(static_cast<int>(s.gpr[3] & 0xFFFFFFFF)); }
void hle_sys_ppu_thread_get_id(PpuState& s) {
    if (s.gpr[3]) s.mem->w64(s.gpr[3], s.rt->currentThreadId());
    s.gpr[3] = CELL_OK;
}
void hle_sys_ppu_thread_once(PpuState& s) {
    // (once_t* once, void (*init)(void)): run init once.
    if (s.gpr[3] && s.mem->r32(s.gpr[3]) == 0) {
        s.mem->w32(s.gpr[3], 1);
        if (s.gpr[4]) s.dispatch(s.gpr[4]);
    }
    s.gpr[3] = CELL_OK;
}
void hle_sys_process_exit(PpuState& s) { s.rt->halt(static_cast<int>(s.gpr[3] & 0xFF)); }
void hle_sys_process_is_stack(PpuState& s) {
    s.gpr[3] = ((s.gpr[3] >> 28) == 0xD) ? 1 : 0;
}
void hle_sys_process_atexitspawn(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_sys_lwmutex_create(PpuState& s) {
    // (sys_lwmutex_t* lwmutex, const sys_lwmutex_attribute_t* attr)
    static uint32_t nextId = 1;
    const uint64_t lw = s.gpr[3];
    const uint64_t attr = s.gpr[4];
    const uint32_t protocol = attr ? s.mem->r32(attr + 0) : 1;
    const uint32_t recursive = attr ? s.mem->r32(attr + 4) : 0x20;
    if (lw) {
        s.mem->w32(lw + 0, 0xFFFFFFFFu); // owner = lwmutex_free
        s.mem->w32(lw + 4, 0);           // waiter
        s.mem->w32(lw + 8, recursive | protocol);
        s.mem->w32(lw + 12, 0);          // recursive_count
        s.mem->w32(lw + 16, 0x95000000u + nextId++); // sleep_queue
        s.mem->w32(lw + 20, 0);
    }
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwmutex_lock(PpuState& s) {
    s.rt->lwmutexLock(s.gpr[3]);
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwmutex_trylock(PpuState& s) { hle_sys_lwmutex_lock(s); }
void hle_sys_lwmutex_unlock(PpuState& s) {
    s.rt->lwmutexUnlock(s.gpr[3]);
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwmutex_destroy(PpuState& s) {
    const uint64_t lw = s.gpr[3];
    if (lw) s.mem->w32(lw + 0, 0xFFFFFFFEu);
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwcond_create(PpuState& s) {
    // (sys_lwcond_t* lwcond, sys_lwmutex_t* lwmutex, const sys_lwcond_attribute_t* attr)
    static uint32_t nextId = 1;
    const uint64_t lwc = s.gpr[3];
    const uint64_t lwm = s.gpr[4];
    if (lwc) {
        s.mem->w32(lwc + 0, static_cast<uint32_t>(lwm));
        s.mem->w32(lwc + 4, 0x97000000u + nextId++);
    }
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwcond_wait(PpuState& s) {
    // (sys_lwcond_t* lwcond, u64 timeout_us)
    s.rt->lwcondWait(s.gpr[3], s.gpr[4]);
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwcond_signal(PpuState& s) {
    s.rt->lwcondSignal(s.gpr[3], false);
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwcond_signal_all(PpuState& s) {
    s.rt->lwcondSignal(s.gpr[3], true);
    s.gpr[3] = CELL_OK;
}
void hle_sys_lwcond_destroy(PpuState& s) {
    const uint64_t lwc = s.gpr[3];
    if (lwc) s.mem->w32(lwc + 4, 0xFFFFFFFEu);
    s.gpr[3] = CELL_OK;
}
void hle_sys_mmapper_allocate_memory(PpuState& s) {
    // (u32 size, u64 flags, u32* mem_id) - return a fake id and keep the
    // flat guest memory in use.
    const uint64_t size = (s.gpr[3] + 0xFFFF) & ~0xFFFFull;
    const uint64_t addr = s.rt->allocGuestMemory(size);
    if (addr == 0) {
        s.gpr[3] = CELL_ENOMEM;
        return;
    }
    if (s.gpr[5]) s.mem->w32(s.gpr[5], static_cast<uint32_t>(addr >> 16));
    s.gpr[3] = CELL_OK;
}
void hle_sys_mmapper_map_memory(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_sys_prx_load_module(PpuState& s) {
    // returns a positive module id (not_an_error)
    s.gpr[3] = 1;
}
void hle_sys_prx_register_library(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_sys_prx_exitspawn_with_level(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_sys_spu_image_close(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_sys_spu_printf_finalize(PpuState& s) { s.gpr[3] = CELL_OK; }

// ---- cellSpurs -------------------------------------------------------------
// PPU-side SPURS calls are serviced by the Spurs host layer: attributes,
// SPURS and taskset creation, SPU task loading, event flags and lock-free
// queues. Job chains stay explicitly unsupported (ENOSYS).

static void hle_spursUnsupported(PpuState& s) {
    static Spurs spurs;
    const std::string name = s.hleName ? s.hleName : "cellSpurs";
    if (spurs.handle(name, s)) return;
    char b[300];
    std::snprintf(b, sizeof b, "HLE unsupported: %s -> ENOSYS", name.c_str());
    s.rt->log(b);
    s.gpr[3] = CELL_ENOSYS;
}

// ---- cellAudio -------------------------------------------------------------

void hle_cellAudioInit(PpuState& s) { s.rt->log("HLE cellAudioInit"); s.gpr[3] = CELL_OK; }
void hle_cellAudioQuit(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellAudioPortOpen(PpuState& s) {
    // (CellAudioPortParam* param, u32* portNum)
    if (s.gpr[4]) s.mem->w32(s.gpr[4], 0);
    s.gpr[3] = CELL_OK;
}
void hle_cellAudioPortStart(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellAudioPortStop(PpuState& s) { s.gpr[3] = CELL_OK; }
void hle_cellAudioGetPortConfig(PpuState& s) { s.gpr[3] = CELL_OK; }

struct Builtin {
    const char* name;
    HleFn fn;
};

const Builtin* builtins(size_t& n) {
    static const Builtin kBuiltins[] = {
        // cellSysutil
        {"cellSysutilRegisterCallback", hle_cellSysutilRegisterCallback},
        {"cellSysutilUnregisterCallback", hle_cellSysutilUnregisterCallback},
        {"cellSysutilCheckCallback", hle_cellSysutilCheckCallback},
        {"cellSysutilGetSystemParamInt", hle_cellSysutilGetSystemParamInt},
        {"cellSysutilGetSystemParamString", hle_cellSysutilGetSystemParamString},
        {"cellSysutilExit", hle_cellSysutilExit},
        {"cellVideoOutConfigure", hle_cellVideoOutConfigure},
        {"cellVideoOutGetDeviceInfo", hle_cellVideoOutGetDeviceInfo},
        {"cellVideoOutGetNumberOfDevice", hle_cellVideoOutGetNumberOfDevice},
        {"cellVideoOutGetResolution", hle_cellVideoOutGetResolution},
        {"cellVideoOutGetResolutionAvailability", hle_cellVideoOutGetResolutionAvailability},
        {"cellAudioOutConfigure", hle_cellAudioOutConfigure},
        {"cellAudioOutGetDeviceInfo", hle_cellAudioOutGetDeviceInfo},
        {"cellAudioOutGetNumberOfDevice", hle_cellAudioOutGetNumberOfDevice},
        {"cellAudioOutGetState", hle_cellAudioOutGetState},
        {"cellAudioOutGetSoundAvailability", hle_cellAudioOutGetSoundAvailability},
        {"cellAudioOutGetConfiguration", hle_cellAudioOutGetConfiguration},
        {"cellSaveDataAutoSave2", hle_cellSaveDataAutoSave2},
        {"cellSaveDataAutoLoad2", hle_cellSaveDataAutoLoad2},
        {"cellSaveDataDelete2", hle_cellSaveDataDelete2},
        {"cellSysCacheMount", hle_cellSysCacheMount},
        {"cellStorageDataImport", hle_cellStorageDataImport},
        {"cellMsgDialogOpen2", hle_cellMsgDialogOpen2},
        {"cellMsgDialogAbort", hle_cellMsgDialogAbort},
        {"cellOskDialogLoadAsync", hle_cellOskDialogLoadAsync},
        {"cellOskDialogUnloadAsync", hle_cellOskDialogUnloadAsync},
        {"cellOskDialogAbort", hle_cellOskDialogAbort},
        {"cellOskDialogSetKeyLayoutOption", hle_cellOskDialogSetKeyLayoutOption},
        {"cellOskDialogSetInitialKeyLayout", hle_cellOskDialogSetInitialKeyLayout},
        {"cellOskDialogSetDeviceMask", hle_cellOskDialogSetDeviceMask},
        // cellGcmSys
        {"cellGcmInit", hle_cellGcmInit},
        {"_cellGcmInitBody", hle_cellGcmInitBody},
        {"cellGcmCallback", hle_cellGcmCallback},
        {"cellGcmGetControlRegister", hle_cellGcmGetControlRegister},
        {"cellGcmSetClearColor", hle_cellGcmSetClearColor},
        {"cellGcmSetClearSurface", hle_cellGcmSetClearSurface},
        {"cellGcmSetFlip", hle_cellGcmSetFlip},
        {"cellGcmSetFlipImmediate", hle_cellGcmSetFlipImmediate},
        {"cellGcmSetWaitFlip", hle_cellGcmSetWaitFlip},
        {"cellGcmFlush", hle_cellGcmFlush},
        {"cellGcmSetDisplayBuffer", hle_cellGcmSetDisplayBuffer},
        {"cellGcmSetFlipMode", hle_cellGcmSetFlipMode},
        {"cellGcmSetFlipHandler", hle_cellGcmSetFlipHandler},
        {"cellGcmSetVBlankHandler", hle_cellGcmSetVBlankHandler},
        {"cellGcmSetUserHandler", hle_cellGcmSetUserHandler},
        {"cellGcmSetGraphicsHandler", hle_cellGcmSetGraphicsHandler},
        {"cellGcmAddressToOffset", hle_cellGcmAddressToOffset},
        {"cellGcmMapMainMemory", hle_cellGcmMapMainMemory},
        {"cellGcmGetConfiguration", hle_cellGcmGetConfiguration},
        {"cellGcmGetLabelAddress", hle_cellGcmGetLabelAddress},
        {"cellGcmGetTimeStamp", hle_cellGcmGetTimeStamp},
        {"cellGcmSetPrepareFlip", hle_cellGcmSetFlip},
        {"cellGcmBindTile", hle_cellGcmOk},
        {"cellGcmUnbindTile", hle_cellGcmOk},
        {"cellGcmSetTileInfo", hle_cellGcmOk},
        {"cellGcmBindZcull", hle_cellGcmOk},
        {"cellGcmUnbindZcull", hle_cellGcmOk},
        {"cellGcmSortRemapEaIoAddress", hle_cellGcmOk},
        {"cellGcmUnmapIoAddress", hle_cellGcmOk},
        {"cellGcmSetDefaultFifoSize", hle_cellGcmOk},
        {"cellGcmGetDefaultCommandWordSize", hle_cellGcmGetDefaultCommandWordSize},
        {"cellGcmGetDefaultSegmentWordSize", hle_cellGcmGetDefaultSegmentWordSize},
        {"cellGcmGetTiledPitchSize", hle_cellGcmGetTiledPitchSize},
        {"cellGcmFunc15", hle_cellGcmOk},
        // cellPad / sys_io
        {"cellPadInit", hle_cellPadInit},
        {"cellPadEnd", hle_cellPadEnd},
        {"cellPadGetData", hle_cellPadGetData},
        {"cellPadGetInfo2", hle_cellPadGetInfo2},
        {"cellPadSetPortSetting", hle_cellPadOk},
        {"cellPadSetActDirect", hle_cellPadOk},
        // sys_fs
        {"cellFsOpen", hle_cellFsOpen},
        {"cellFsClose", hle_cellFsClose},
        {"cellFsRead", hle_cellFsRead},
        {"cellFsWrite", hle_cellFsWrite},
        {"cellFsLseek", hle_cellFsLseek},
        {"cellFsStat", hle_cellFsStat},
        {"cellFsFstat", hle_cellFsFstat},
        {"cellFsMkdir", hle_cellFsMkdir},
        {"cellFsOpendir", hle_cellFsOpendir},
        {"cellFsReaddir", hle_cellFsReaddir},
        {"cellFsClosedir", hle_cellFsClosedir},
        {"cellFsUnlink", hle_cellFsUnlink},
        {"cellFsRename", hle_cellFsRename},
        {"cellFsRmdir", hle_cellFsRmdir},
        {"cellFsFsync", hle_cellFsFsync},
        {"cellFsGetFreeSize", hle_cellFsGetFreeSize},
        {"cellFsUtime", hle_cellFsUtime},
        {"cellFsSdataOpen", hle_cellFsSdataOpen},
        {"cellFsSdataOpenByFd", hle_cellFsSdataOpenByFd},
        // sysPrxForUser
        {"sys_time_get_system_time", hle_sys_time_get_system_time},
        {"sys_memory_allocate", hle_sys_memory_allocate},
        {"sys_initialize_tls", hle_sys_initialize_tls},
        {"sys_ppu_thread_create", hle_sys_ppu_thread_create},
        {"sys_ppu_thread_exit", hle_sys_ppu_thread_exit},
        {"sys_ppu_thread_get_id", hle_sys_ppu_thread_get_id},
        {"sys_ppu_thread_once", hle_sys_ppu_thread_once},
        {"sys_process_exit", hle_sys_process_exit},
        {"sys_process_is_stack", hle_sys_process_is_stack},
        {"_sys_process_atexitspawn", hle_sys_process_atexitspawn},
        {"_sys_process_at_Exitspawn", hle_sys_process_atexitspawn},
        {"sys_lwmutex_create", hle_sys_lwmutex_create},
        {"sys_lwmutex_lock", hle_sys_lwmutex_lock},
        {"sys_lwmutex_trylock", hle_sys_lwmutex_trylock},
        {"sys_lwmutex_unlock", hle_sys_lwmutex_unlock},
        {"sys_lwmutex_destroy", hle_sys_lwmutex_destroy},
        {"sys_lwcond_create", hle_sys_lwcond_create},
        {"sys_lwcond_wait", hle_sys_lwcond_wait},
        {"sys_lwcond_signal", hle_sys_lwcond_signal},
        {"sys_lwcond_signal_all", hle_sys_lwcond_signal_all},
        {"sys_lwcond_destroy", hle_sys_lwcond_destroy},
        {"sys_mmapper_allocate_memory", hle_sys_mmapper_allocate_memory},
        {"sys_mmapper_map_memory", hle_sys_mmapper_map_memory},
        {"sys_prx_load_module", hle_sys_prx_load_module},
        {"sys_prx_load_module_by_fd", hle_sys_prx_load_module},
        {"sys_prx_load_module_on_memcontainer", hle_sys_prx_load_module},
        {"sys_prx_load_module_on_memcontainer_by_fd", hle_sys_prx_load_module},
        {"sys_prx_register_library", hle_sys_prx_register_library},
        {"sys_prx_exitspawn_with_level", hle_sys_prx_exitspawn_with_level},
        {"sys_spu_image_close", hle_sys_spu_image_close},
        {"_sys_spu_printf_finalize", hle_sys_spu_printf_finalize},
        // cellSpurs
        {"_cellSpursAttributeInitialize", hle_spursUnsupported},
        {"cellSpursInitializeWithAttribute", hle_spursUnsupported},
        {"cellSpursFinalize", hle_spursUnsupported},
        {"cellSpursAttributeSetNamePrefix", hle_spursUnsupported},
        {"cellSpursAttributeEnableSpuPrintfIfAvailable", hle_spursUnsupported},
        {"cellSpursAttributeSetSpuThreadGroupType", hle_spursUnsupported},
        {"cellSpursAttributeSetName", hle_spursUnsupported},
        {"cellSpursGetNumSpuThread", hle_spursUnsupported},
        {"_cellSpursTasksetAttributeInitialize", hle_spursUnsupported},
        {"cellSpursTasksetAttributeSetName", hle_spursUnsupported},
        {"cellSpursTasksetAttributeSetTasksetSize", hle_spursUnsupported},
        {"cellSpursTasksetAttributeEnableSpuPrintfIfAvailable", hle_spursUnsupported},
        {"cellSpursCreateTasksetWithAttribute", hle_spursUnsupported},
        {"cellSpursCreateTaskset", hle_spursUnsupported},
        {"cellSpursShutdownTaskset", hle_spursUnsupported},
        {"cellSpursJoinTaskset", hle_spursUnsupported},
        {"cellSpursCreateTask", hle_spursUnsupported},
        {"cellSpursSendSignal", hle_spursUnsupported},
        {"cellSpursEventFlagWait", hle_spursUnsupported},
        {"cellSpursEventFlagTryWait", hle_spursUnsupported},
        {"cellSpursEventFlagSet", hle_spursUnsupported},
        {"cellSpursEventFlagClear", hle_spursUnsupported},
        {"_cellSpursEventFlagInitialize", hle_spursUnsupported},
        {"cellSpursEventFlagInitialize", hle_spursUnsupported},
        {"cellSpursEventFlagGetDirection", hle_spursUnsupported},
        {"cellSpursEventFlagGetClearMode", hle_spursUnsupported},
        {"cellSpursEventFlagGetTasksetAddress", hle_spursUnsupported},
        {"cellSpursEventFlagAttachLv2EventQueue", hle_spursUnsupported},
        {"cellSpursEventFlagDetachLv2EventQueue", hle_spursUnsupported},
        {"cellSpursAttachLv2EventQueue", hle_spursUnsupported},
        {"cellSpursDetachLv2EventQueue", hle_spursUnsupported},
        {"_cellSpursLFQueueInitialize", hle_spursUnsupported},
        {"cellSpursLFQueueInitialize", hle_spursUnsupported},
        {"cellSpursLFQueueAttachLv2EventQueue", hle_spursUnsupported},
        {"cellSpursLFQueueDetachLv2EventQueue", hle_spursUnsupported},
        {"_cellSpursLFQueuePushBody", hle_spursUnsupported},
        {"cellSpursLFQueuePushBody", hle_spursUnsupported},
        {"_cellSpursLFQueuePopBody", hle_spursUnsupported},
        {"cellSpursLFQueuePopBody", hle_spursUnsupported},
        {"_cellSpursSendSignal", hle_spursUnsupported},
        {"_cellSpursJobChainAttributeInitialize", hle_spursUnsupported},
        {"cellSpursJobChainAttributeSetName", hle_spursUnsupported},
        {"cellSpursCreateJobChainWithAttribute", hle_spursUnsupported},
        {"cellSpursRunJobChain", hle_spursUnsupported},
        // cellAudio
        {"cellAudioInit", hle_cellAudioInit},
        {"cellAudioQuit", hle_cellAudioQuit},
        {"cellAudioPortOpen", hle_cellAudioPortOpen},
        {"cellAudioPortStart", hle_cellAudioPortStart},
        {"cellAudioPortStop", hle_cellAudioPortStop},
        {"cellAudioGetPortConfig", hle_cellAudioGetPortConfig},
    };
    n = sizeof(kBuiltins) / sizeof(kBuiltins[0]);
    return kBuiltins;
}

}  // namespace

HleFn Hle::handlerByName(const std::string& name) {
    size_t n = 0;
    const Builtin* b = builtins(n);
    for (size_t i = 0; i < n; i++) {
        if (name == b[i].name) return b[i].fn;
    }
    return nullptr;
}

const std::vector<std::string>& Hle::builtinNames() {
    static std::vector<std::string> names = [] {
        std::vector<std::string> out;
        size_t n = 0;
        const Builtin* b = builtins(n);
        for (size_t i = 0; i < n; i++) out.push_back(b[i].name);
        return out;
    }();
    return names;
}

void Hle::registerNid(uint32_t nid, const std::string& name, HleFn fn) {
    map_[nid] = Entry{name, fn};
    for (const std::string& h : handlers_) {
        if (h == name) return;
    }
    handlers_.push_back(name);
}

std::vector<std::pair<uint32_t, std::string>> Hle::entries() const {
    std::vector<std::pair<uint32_t, std::string>> out;
    out.reserve(map_.size());
    for (const auto& kv : map_) out.push_back({kv.first, kv.second.name});
    std::sort(out.begin(), out.end());
    return out;
}

bool Hle::lookup(uint32_t nid, std::string& name, HleFn& fn) const {
    auto it = map_.find(nid);
    if (it == map_.end()) return false;
    name = it->second.name;
    fn = it->second.fn;
    return true;
}

bool Hle::loadNidFile(const std::string& path, int& mapped, int& skipped, std::string& err) {
    std::ifstream in(path);
    if (!in) {
        err = "cannot open NID table " + path;
        return false;
    }
    mapped = 0;
    skipped = 0;
    std::string line;
    int lineNo = 0;
    while (std::getline(in, line)) {
        lineNo++;
        const size_t hash = line.find('#');
        if (hash != std::string::npos) line.erase(hash);
        std::istringstream ss(line);
        std::string a, b;
        if (!(ss >> a >> b)) continue;
        std::string name;
        uint32_t nid = 0;
        auto parseNid = [](const std::string& t, uint32_t& out) {
            char* end = nullptr;
            unsigned long v = std::strtoul(t.c_str(), &end, 16);
            if (end == t.c_str() || *end != '\0') return false;
            out = static_cast<uint32_t>(v);
            return true;
        };
        if (parseNid(a, nid)) {
            name = b;
        } else if (parseNid(b, nid)) {
            name = a;
        } else {
            skipped++;
            continue;
        }
        // Known function names without a dedicated handler are registered as
        // generic stubs (fn = nullptr): the import still binds and logs its
        // name instead of failing with an unresolved NID.
        HleFn fn = handlerByName(name);
        registerNid(nid, name, fn);
        mapped++;
    }
    (void)lineNo;
    return true;
}

void Hle::registerDefaults() {
    // Test-harness NIDs used by the synthetic fixture. They are intentionally
    // distinct from real firmware NIDs; real NIDs come from the nids file.
    registerNid(0x70000001u, "cellGcmInit", handlerByName("cellGcmInit"));
    registerNid(0x70000002u, "cellGcmSetClearColor", handlerByName("cellGcmSetClearColor"));
    registerNid(0x70000003u, "cellGcmSetClearSurface", handlerByName("cellGcmSetClearSurface"));
    registerNid(0x70000004u, "cellGcmSetFlip", handlerByName("cellGcmSetFlip"));
    registerNid(0x70000005u, "cellGcmSetWaitFlip", handlerByName("cellGcmSetWaitFlip"));
    registerNid(0x70000006u, "cellPadInit", handlerByName("cellPadInit"));
    registerNid(0x70000007u, "cellPadGetData", handlerByName("cellPadGetData"));
    registerNid(0x70000008u, "cellSysutilGetSystemParamInt", handlerByName("cellSysutilGetSystemParamInt"));
}

}  // namespace port
