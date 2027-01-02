// Cell PPU (PowerPC64) instruction analysis and static lifting to C++.
#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

#include "elf/Ps3Elf.h"

namespace port {

struct FunctionStats {
    uint32_t start = 0;
    int total = 0;
    int supported = 0;
    int unsupported = 0;
};

struct UnsupportedSample {
    uint64_t addr = 0;
    uint32_t raw = 0;
    std::string family;
};

struct LiftStats {
    int total = 0;
    int supported = 0;
    int unsupported = 0;
    std::map<std::string, int> families;   // unsupported family -> count
    std::vector<UnsupportedSample> samples;
    std::vector<FunctionStats> perFunction;
};

// Opcode family name for reports ("op31_xo266", "op14", ...).
std::string insnFamily(uint32_t raw);
// True if the lifter models this encoding.
bool insnSupported(uint32_t raw);

// Function starts: entry, STT_FUNC symbols, bl targets, .opd descriptors.
std::vector<uint32_t> discoverFunctions(const Ps3Elf& elf, std::vector<std::string>& notes);

// Counts instructions and reports unsupported families.
LiftStats analyzeFunctions(const Ps3Elf& elf, const std::vector<uint32_t>& funcs);

// Emits C++ for all functions + registration table. `nids` are baked into
// registerFunctions() as HLE import mappings (nid -> built-in handler name).
// Function bodies are split into part files (outParts: name -> text) so a
// large EBOOT can be compiled in parallel TUs; outCpp holds registerFunctions()
// and kEntry (always written as lifted.cpp), outPartsH the shared declarations
// (lifted_parts.h).
bool liftModule(const Ps3Elf& elf, const std::vector<uint32_t>& funcs,
                const std::vector<std::pair<uint32_t, std::string>>& nids,
                std::string& outCpp, std::string& outPartsH,
                std::vector<std::pair<std::string, std::string>>& outParts,
                std::string& outH, std::string& err);

}  // namespace port
