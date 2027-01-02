#include "runtime/GuestMemory.h"

#include <cstdio>
#include <cstring>

#include "runtime/RuntimeError.h"

namespace port {

void GuestMemory::init(uint64_t size) {
    mem_.assign(static_cast<size_t>(size), 0);
}

bool GuestMemory::mapCopy(uint64_t addr, const uint8_t* data, size_t len, std::string& err) {
    if (addr > mem_.size() || len > mem_.size() - static_cast<size_t>(addr)) {
        err = "segment at 0x" + std::to_string(addr) + " does not fit into guest memory";
        return false;
    }
    if (len > 0) {
        std::memcpy(mem_.data() + static_cast<size_t>(addr), data, len);
    }
    return true;
}

const uint8_t* GuestMemory::check(uint64_t addr, size_t n) const {
    if (addr > mem_.size() || n > mem_.size() - static_cast<size_t>(addr)) {
        char buf[128];
        std::snprintf(buf, sizeof buf, "guest memory access out of range: addr=0x%llX size=%zu (mem=0x%zX)",
                      static_cast<unsigned long long>(addr), n, mem_.size());
        throw RuntimeError(buf);
    }
    return mem_.data() + static_cast<size_t>(addr);
}

uint8_t* GuestMemory::check(uint64_t addr, size_t n) {
    return const_cast<uint8_t*>(static_cast<const GuestMemory*>(this)->check(addr, n));
}

uint8_t GuestMemory::r8(uint64_t addr) const {
    return *check(addr, 1);
}

uint16_t GuestMemory::r16(uint64_t addr) const {
    const uint8_t* p = check(addr, 2);
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]);
}

uint32_t GuestMemory::r32(uint64_t addr) const {
    const uint8_t* p = check(addr, 4);
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | static_cast<uint32_t>(p[3]);
}

uint64_t GuestMemory::r64(uint64_t addr) const {
    const uint8_t* p = check(addr, 8);
    uint64_t v = 0;
    for (int i = 0; i < 8; i++) v = (v << 8) | p[i];
    return v;
}

void GuestMemory::w8(uint64_t addr, uint8_t v) {
    *check(addr, 1) = v;
}

void GuestMemory::w16(uint64_t addr, uint16_t v) {
    uint8_t* p = check(addr, 2);
    p[0] = static_cast<uint8_t>(v >> 8);
    p[1] = static_cast<uint8_t>(v);
}

void GuestMemory::w32(uint64_t addr, uint32_t v) {
    uint8_t* p = check(addr, 4);
    p[0] = static_cast<uint8_t>(v >> 24);
    p[1] = static_cast<uint8_t>(v >> 16);
    p[2] = static_cast<uint8_t>(v >> 8);
    p[3] = static_cast<uint8_t>(v);
}

void GuestMemory::w64(uint64_t addr, uint64_t v) {
    uint8_t* p = check(addr, 8);
    for (int i = 0; i < 8; i++) p[i] = static_cast<uint8_t>(v >> (56 - 8 * i));
}

void GuestMemory::rvec(uint64_t addr, uint8_t* out) const {
    const uint8_t* p = check(addr, 16);
    std::memcpy(out, p, 16);
}

void GuestMemory::wvec(uint64_t addr, const uint8_t* in) {
    uint8_t* p = check(addr, 16);
    std::memcpy(p, in, 16);
}

}  // namespace port
