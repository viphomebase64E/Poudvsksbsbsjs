// Guest address space of the recompiled program (flat, big-endian).
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace port {

class GuestMemory {
public:
    void init(uint64_t size);
    bool mapCopy(uint64_t addr, const uint8_t* data, size_t len, std::string& err);
    uint64_t size() const { return mem_.size(); }

    // Bounds-checked access. Throws RuntimeError on an out-of-range access.
    uint8_t r8(uint64_t addr) const;
    uint16_t r16(uint64_t addr) const;
    uint32_t r32(uint64_t addr) const;
    uint64_t r64(uint64_t addr) const;
    void w8(uint64_t addr, uint8_t v);
    void w16(uint64_t addr, uint16_t v);
    void w32(uint64_t addr, uint32_t v);
    void w64(uint64_t addr, uint64_t v);
    // Raw 16-byte copy for AltiVec lvx/stvx.
    void rvec(uint64_t addr, uint8_t* out) const;
    void wvec(uint64_t addr, const uint8_t* in);

private:
    const uint8_t* check(uint64_t addr, size_t n) const;
    uint8_t* check(uint64_t addr, size_t n);
    std::vector<uint8_t> mem_;
};

}  // namespace port
