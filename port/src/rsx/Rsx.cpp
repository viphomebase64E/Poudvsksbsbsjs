#include "rsx/Rsx.h"

#include <cstdio>

#include "runtime/GuestMemory.h"
#include "runtime/PpuState.h"
#include "runtime/RuntimeError.h"

namespace port {

namespace {

std::string hex32(uint32_t v) {
    char b[16];
    std::snprintf(b, sizeof b, "0x%08X", v);
    return b;
}

}  // namespace

void Rsx::initFifo(uint64_t controlAddr, uint64_t fifoAddr, uint32_t fifoSize) {
    controlAddr_ = controlAddr;
    fifoAddr_ = fifoAddr;
    fifoSize_ = fifoSize & ~3u;
    put_ = 0;
    get_ = 0;
}

void Rsx::writeWord(PpuState& s, uint32_t w) {
    const uint32_t index = put_ % (fifoSize_ / 4);
    s.mem->w32(fifoAddr_ + static_cast<uint64_t>(index) * 4, w);
    put_++;
}

bool Rsx::pushRaw(PpuState& s, const uint32_t* words, uint32_t count) {
    if (!fifoReady()) return false;
    const uint32_t capacity = fifoSize_ / 4;
    if (count > capacity || put_ - get_ + count > capacity) return false;
    for (uint32_t i = 0; i < count; i++) writeWord(s, words[i]);
    return true;
}

bool Rsx::pushMethods(PpuState& s, const std::vector<std::pair<uint32_t, std::vector<uint32_t>>>& calls) {
    if (!fifoReady()) return false;
    uint32_t total = 0;
    for (const auto& c : calls) total += 1 + static_cast<uint32_t>(c.second.size());
    const uint32_t capacity = fifoSize_ / 4;
    if (total > capacity || put_ - get_ + total > capacity) return false;
    for (const auto& c : calls) {
        const uint32_t n = static_cast<uint32_t>(c.second.size());
        // NV packet header: method in bits 2..14, count in bits 18..30, type 0 in bit 31.
        writeWord(s, ((n & 0x1FFFu) << 18) | ((c.first & 0x1FFFu) << 2));
        for (uint32_t a : c.second) writeWord(s, a);
    }
    return true;
}

void Rsx::execMethod(PpuState& s, uint32_t method, uint32_t count, const uint32_t* args) {
    (void)s;
    switch (method) {
        case NV4097_SET_COLOR_CLEAR_VALUE:
            if (count >= 1) {
                stats_.lastClearColor = args[0];
            }
            return;
        case NV4097_CLEAR_SURFACE:
            if (count >= 1) stats_.lastClearFlags = args[0];
            stats_.clearSurfaces++;
            if (renderer_) renderer_->clear(stats_.lastClearColor, stats_.lastClearFlags);
            return;
        case NV4097_SET_BEGIN_END:
            if (count >= 1) primitive_ = args[0];
            return;
        case NV4097_DRAW_ARRAYS:
            if (count >= 1) {
                const uint32_t first = args[0] & 0x00FFFFFFu;
                const uint32_t cnt = (args[0] >> 24) + 1;
                stats_.drawArrays++;
                if (renderer_) renderer_->drawArrays(primitive_, first, cnt);
            }
            return;
        case NV4097_DRAW_INDEX_ARRAY:
            if (count >= 1) {
                const uint32_t first = args[0] & 0x00FFFFFFu;
                const uint32_t cnt = (args[0] >> 24) + 1;
                stats_.drawIndexed++;
                if (renderer_) renderer_->drawIndexed(primitive_, first, cnt);
            }
            return;
        case NV4097_SET_VERTEX_DATA_BASE_OFFSET:
        case NV4097_SET_VERTEX_DATA_ARRAY_OFFSET:
        case NV4097_SET_VERTEX_DATA_ARRAY_FORMAT:
        case NV4097_SET_INDEX_ARRAY_ADDRESS:
        case NV4097_SET_INDEX_ARRAY_DMA:
        case NV4097_SET_TEXTURE_OFFSET:
        case NV4097_SET_TEXTURE_FORMAT:
        case NV4097_SET_TEXTURE_ADDRESS:
        case NV4097_SET_TEXTURE_CONTROL0:
        case NV4097_SET_TEXTURE_CONTROL1:
        case NV4097_SET_TEXTURE_FILTER:
        case NV4097_SET_TEXTURE_IMAGE_RECT:
            stats_.stateSets++;
            return;
        case RSX_FLIP:
            stats_.flips++;
            if (renderer_) renderer_->present();
            return;
        default:
            stats_.unknownMethods++;
            if (stats_.unknownSamples.size() < 16) stats_.unknownSamples.push_back(method);
            return;
    }
}

void Rsx::process(PpuState& s) {
    if (!fifoReady()) return;
    const uint32_t capacity = fifoSize_ / 4;
    uint32_t args[64];
    while (get_ < put_) {
        const uint32_t index = get_ % capacity;
        const uint32_t header = s.mem->r32(fifoAddr_ + static_cast<uint64_t>(index) * 4);
        get_++;
        const uint32_t type = header >> 31;
        if (type == 0) {
            const uint32_t count = (header >> 18) & 0x1FFFu;
            const uint32_t method = (header >> 2) & 0x1FFFu;
            stats_.packets++;
            if (count > put_ - get_) {
                throw RuntimeError("RSX FIFO: packet truncated at method " + hex32(method));
            }
            const uint32_t take = count > 64 ? 64 : count;
            for (uint32_t i = 0; i < take; i++) {
                const uint32_t ai = get_ % capacity;
                args[i] = s.mem->r32(fifoAddr_ + static_cast<uint64_t>(ai) * 4);
                get_++;
            }
            // Skip extra arguments of long packets.
            for (uint32_t i = take; i < count; i++) get_++;
            execMethod(s, method, take, args);
        } else if (type == 2) {
            // Jump packet: bits 0..28 hold the new GET offset in words.
            const uint32_t target = (header >> 2) & 0x1FFFFFFFu;
            get_ = target % capacity;
            if (get_ >= put_) break;
        } else {
            stats_.unknownMethods++;
            if (stats_.unknownSamples.size() < 16) stats_.unknownSamples.push_back(0x80000000u | header);
        }
    }
    // Keep FIFO indices monotonic so the game's control-register reads observe
    // progress; sync the control block with the drained state.
    if (controlAddr_ != 0) {
        try {
            s.mem->w32(controlAddr_ + 0, put_);
            s.mem->w32(controlAddr_ + 4, get_);
            s.mem->w32(controlAddr_ + 8, 0xFFFFFFFFu);
        } catch (...) {
        }
    }
}

std::string Rsx::report() const {
    char buf[256];
    std::snprintf(buf, sizeof buf,
                  "rsx: packets=%d flips=%d clears=%d draws=%d indexed=%d state=%d unknown=%d lastColor=0x%08X flags=0x%X renderer=%s",
                  stats_.packets, stats_.flips, stats_.clearSurfaces, stats_.drawArrays, stats_.drawIndexed, stats_.stateSets, stats_.unknownMethods,
                  stats_.lastClearColor, stats_.lastClearFlags,
                  renderer_ ? renderer_->name() : "none");
    std::string out = buf;
    if (!stats_.unknownSamples.empty()) {
        out += " unknown[0]=" + hex32(stats_.unknownSamples[0]);
    }
    return out;
}

}  // namespace port
