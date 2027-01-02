// PS3 ELF64 (big-endian, PowerPC64 / Cell PPU) reader.
// Reads metadata and raw bytes only. No decryption, no key handling.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace port {

struct ElfSegment {
    uint32_t type = 0;
    uint32_t flags = 0;   // PF_X=1, PF_W=2, PF_R=4
    uint64_t offset = 0;
    uint64_t vaddr = 0;
    uint64_t paddr = 0;
    uint64_t filesz = 0;
    uint64_t memsz = 0;
    uint64_t align = 0;

    bool isLoad() const { return type == 1; }
    bool isExec() const { return isLoad() && (flags & 1u) != 0; }
};

struct ElfSection {
    std::string name;
    uint32_t type = 0;
    uint64_t flags = 0;
    uint64_t addr = 0;
    uint64_t offset = 0;
    uint64_t size = 0;
    uint32_t link = 0;
    uint32_t info = 0;
    uint64_t addralign = 0;
    uint64_t entsize = 0;
};

struct ElfSymbol {
    std::string name;
    uint64_t value = 0;
    uint64_t size = 0;
    uint8_t info = 0;
    uint8_t other = 0;
    uint16_t shndx = 0;

    bool defined() const { return shndx != 0; }
    uint8_t type() const { return static_cast<uint8_t>(info & 0x0F); }
    uint8_t bind() const { return static_cast<uint8_t>(info >> 4); }
};

struct ElfReloc {
    std::string section;
    uint64_t offset = 0;
    uint32_t symbol = 0;
    uint32_t type = 0;
    int64_t addend = 0;
};

// One imported PS3 function: the NID, its library and the address of the
// 4-byte slot that holds the function descriptor pointer at runtime.
struct Ps3Import {
    std::string library;
    uint32_t nid = 0;
    uint64_t slotAddr = 0;
};

class Ps3Elf {
public:
    bool loadFile(const std::string& path, std::string& err);
    bool loadBytes(std::vector<uint8_t> bytes, std::string& err);

    uint16_t eType = 0;
    uint16_t eMachine = 0;
    uint64_t entry = 0;
    uint64_t entryCode = 0;  // entry point code address (descriptor resolved if ELFv1)
    uint64_t toc = 0;        // r2 value from the entry descriptor (0 if none)
    std::vector<ElfSegment> segments;
    std::vector<ElfSection> sections;
    std::vector<ElfSymbol> symbols;
    std::vector<ElfReloc> relocs;
    std::vector<Ps3Import> imports;  // parsed PS3 libent/libstub import tables

    const ElfSection* section(const std::string& name) const;
    const std::vector<uint8_t>& raw() const { return bytes_; }

    // Copy n bytes from the file image at guest address addr (PT_LOAD file bytes).
    bool readBytes(uint64_t addr, void* dst, size_t n) const;
    // Read one big-endian 32-bit instruction word.
    bool readWord(uint64_t addr, uint32_t& out) const;
    // True if [addr, addr+len) lies inside the file bytes of an executable segment.
    bool isExec(uint64_t addr, uint64_t len) const;
    // End address of the executable segment that contains addr (0 if none).
    uint64_t execEnd(uint64_t addr) const;
    // Highest vaddr + memsz over all PT_LOAD segments.
    uint64_t dataEnd() const;

private:
    void parseImportTables();
    std::vector<uint8_t> bytes_;
};

}  // namespace port
