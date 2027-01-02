// ps3port CLI: PS3 PPU ELF analysis and static lifting to C++.
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "elf/Ps3Elf.h"
#include "hle/Hle.h"
#include "ppu/PpuLift.h"

using namespace port;

namespace {

std::string hex(uint64_t v) {
    char b[32];
    std::snprintf(b, sizeof b, "0x%llX", static_cast<unsigned long long>(v));
    return b;
}

void usage() {
    std::fprintf(stderr,
                 "ps3port - PS3 PPU static recompilation tools\n"
                 "usage:\n"
                 "  ps3port analyze <file.elf>\n"
                 "  ps3port lift <file.elf> -o <outdir> [--nids <nids.txt>]\n"
                 "  ps3port version\n");
}

int cmdAnalyze(const std::string& path) {
    Ps3Elf elf;
    std::string err;
    if (!elf.loadFile(path, err)) {
        std::fprintf(stderr, "error: %s\n", err.c_str());
        return 1;
    }
    std::printf("== PS3 ELF analysis ==\n");
    std::printf("file: %s\n", path.c_str());
    std::printf("class: ELF64 big-endian, PPC64 (Cell PPU), type=%s, entry=%s\n",
                elf.eType == 2 ? "EXEC" : (elf.eType == 3 ? "DYN" : "other"), hex(elf.entry).c_str());
    std::printf("segments (%zu):\n", elf.segments.size());
    for (const ElfSegment& s : elf.segments) {
        std::printf("  type=%u flags=%u(R%s%s%s) off=%s vaddr=%s filesz=%s memsz=%s\n", s.type, s.flags,
                    (s.flags & 4) ? "R" : "-", (s.flags & 2) ? "W" : "-", (s.flags & 1) ? "X" : "-",
                    hex(s.offset).c_str(), hex(s.vaddr).c_str(), hex(s.filesz).c_str(), hex(s.memsz).c_str());
    }
    std::printf("sections (%zu):\n", elf.sections.size());
    for (const ElfSection& s : elf.sections) {
        if (s.name.empty() && s.size == 0) continue;
        std::printf("  %-24s type=%2u addr=%s size=%s\n", s.name.c_str(), s.type, hex(s.addr).c_str(),
                    hex(s.size).c_str());
    }

    int definedFuncs = 0;
    std::vector<std::string> imports;
    for (const ElfSymbol& s : elf.symbols) {
        if (s.name.empty()) continue;
        if (!s.defined()) imports.push_back(s.name);
        else if (s.type() == 2) definedFuncs++;
    }
    std::printf("symbols: %zu total, %d STT_FUNC, %zu undefined/import names\n", elf.symbols.size(), definedFuncs,
                imports.size());
    for (size_t i = 0; i < imports.size() && i < 30; i++) std::printf("  import: %s\n", imports[i].c_str());
    if (imports.size() > 30) std::printf("  ... %zu more\n", imports.size() - 30);

    std::map<uint32_t, int> relocTypes;
    for (const ElfReloc& r : elf.relocs) relocTypes[r.type]++;
    std::printf("relocations: %zu\n", elf.relocs.size());
    for (const auto& kv : relocTypes) std::printf("  type %u x%d\n", kv.first, kv.second);

    std::vector<std::string> notes;
    std::vector<uint32_t> funcs = discoverFunctions(elf, notes);
    for (const std::string& n : notes) std::printf("note: %s\n", n.c_str());
    std::printf("functions discovered: %zu\n", funcs.size());

    int scSites = 0;
    for (const ElfSegment& s : elf.segments) {
        if (!s.isExec()) continue;
        for (uint64_t a = s.vaddr; a + 4 <= s.vaddr + s.filesz; a += 4) {
            uint32_t w = 0;
            if (!elf.readWord(a, w)) break;
            if (w == 0x44000002u) scSites++;
        }
    }
    std::printf("syscall/import call sites (sc): %d\n", scSites);
    std::printf("built-in HLE handlers (%zu):", Hle::builtinNames().size());
    for (const std::string& n : Hle::builtinNames()) std::printf(" %s", n.c_str());
    std::printf("\n");

    LiftStats st = analyzeFunctions(elf, funcs);
    std::printf("functions:\n");
    for (const FunctionStats& f : st.perFunction) {
        std::printf("  %s  insns=%d supported=%d unsupported=%d\n", hex(f.start).c_str(), f.total, f.supported,
                    f.unsupported);
    }
    std::printf("instructions: total=%d supported=%d unsupported=%d (%.1f%% supported)\n", st.total, st.supported,
                st.unsupported, st.total ? (100.0 * st.supported / st.total) : 0.0);
    if (!st.families.empty()) {
        std::printf("unsupported families (top 20):\n");
        std::vector<std::pair<int, std::string>> v;
        for (const auto& kv : st.families) v.push_back({kv.second, kv.first});
        std::sort(v.begin(), v.end(), [](const auto& a, const auto& b) {
            return a.first != b.first ? a.first > b.first : a.second < b.second;
        });
        for (size_t i = 0; i < v.size() && i < 20; i++) {
            std::printf("  %-14s x%d\n", v[i].second.c_str(), v[i].first);
        }
        std::printf("unsupported samples:\n");
        for (const UnsupportedSample& s : st.samples) {
            std::printf("  %s  raw=0x%08X  %s\n", hex(s.addr).c_str(), s.raw, s.family.c_str());
        }
    }
    return 0;
}

int cmdLift(const std::string& path, const std::string& outdir, const std::string& nidsPath) {
    Ps3Elf elf;
    std::string err;
    if (!elf.loadFile(path, err)) {
        std::fprintf(stderr, "error: %s\n", err.c_str());
        return 1;
    }
    std::vector<std::pair<uint32_t, std::string>> nids;
    if (!nidsPath.empty()) {
        Hle hle;
        int mapped = 0, skipped = 0;
        if (!hle.loadNidFile(nidsPath, mapped, skipped, err)) {
            std::fprintf(stderr, "error: %s\n", err.c_str());
            return 1;
        }
        nids = hle.entries();
        std::printf("nids: %d mapped, %d skipped (unknown handler name or bad line)\n", mapped, skipped);
    }
    std::vector<std::string> notes;
    std::vector<uint32_t> funcs = discoverFunctions(elf, notes);
    LiftStats st = analyzeFunctions(elf, funcs);
    std::printf("functions: %zu, instructions: %d, supported: %d, unsupported: %d\n", funcs.size(), st.total,
                st.supported, st.unsupported);
    if (st.unsupported > 0) {
        std::printf("warning: %d unsupported instruction(s); they become runtime traps in the lifted code\n",
                    st.unsupported);
        for (const UnsupportedSample& s : st.samples) {
            std::printf("  %s  raw=0x%08X  %s\n", hex(s.addr).c_str(), s.raw, s.family.c_str());
        }
    }
    std::string cpp, partsH, h;
    std::vector<std::pair<std::string, std::string>> parts;
    if (!liftModule(elf, funcs, nids, cpp, partsH, parts, h, err)) {
        std::fprintf(stderr, "error: %s\n", err.c_str());
        return 1;
    }
    std::error_code ec;
    std::filesystem::create_directories(outdir, ec);
    if (ec) {
        std::fprintf(stderr, "error: cannot create output directory %s: %s\n", outdir.c_str(), ec.message().c_str());
        return 1;
    }
    // Remove stale part files from an earlier lift of a different input.
    for (const auto& entry : std::filesystem::directory_iterator(outdir, ec)) {
        const std::string name = entry.path().filename().string();
        if (name.rfind("lifted_p", 0) == 0 && name.size() > 4 && name.substr(name.size() - 4) == ".cpp") {
            std::error_code rmec;
            std::filesystem::remove(entry.path(), rmec);
        }
    }
    std::ofstream cppOut(std::filesystem::path(outdir) / "lifted.cpp", std::ios::binary);
    std::ofstream partsHOut(std::filesystem::path(outdir) / "lifted_parts.h", std::ios::binary);
    std::ofstream hOut(std::filesystem::path(outdir) / "lifted.h", std::ios::binary);
    if (!cppOut || !partsHOut || !hOut) {
        std::fprintf(stderr, "error: cannot write lifted.cpp / lifted.h into %s\n", outdir.c_str());
        return 1;
    }
    cppOut << cpp;
    partsHOut << partsH;
    hOut << h;
    for (const auto& p : parts) {
        std::ofstream pOut(std::filesystem::path(outdir) / p.first, std::ios::binary);
        if (!pOut) {
            std::fprintf(stderr, "error: cannot write %s into %s\n", p.first.c_str(), outdir.c_str());
            return 1;
        }
        pOut << p.second;
    }
    std::printf("wrote %s/lifted.cpp, %s/lifted_parts.h and %zu part file(s)\n", outdir.c_str(), outdir.c_str(),
                parts.size());
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        usage();
        return 64;
    }
    std::string cmd = argv[1];
    if (cmd == "version") {
        std::printf("ps3port 0.2.0 (ELF analysis, PPC64/FPU/VMX lifting to C++, HLE, RSX, Android)\n");
        return 0;
    }
    if (cmd == "analyze" && argc == 3) return cmdAnalyze(argv[2]);
    if (cmd == "lift" && argc == 5 && std::string(argv[3]) == "-o") return cmdLift(argv[2], argv[4], "");
    if (cmd == "lift" && argc == 7 && std::string(argv[3]) == "-o" && std::string(argv[5]) == "--nids") {
        return cmdLift(argv[2], argv[4], argv[6]);
    }
    usage();
    return 64;
}
