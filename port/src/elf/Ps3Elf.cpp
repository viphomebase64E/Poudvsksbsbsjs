#include "elf/Ps3Elf.h"

#include <cstring>
#include <fstream>

namespace port {
namespace {

uint16_t be16(const uint8_t* p) {
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]);
}

uint32_t be32(const uint8_t* p) {
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | static_cast<uint32_t>(p[3]);
}

uint64_t be64(const uint8_t* p) {
    return (static_cast<uint64_t>(be32(p)) << 32) | be32(p + 4);
}

constexpr uint16_t EM_PPC64 = 21;
constexpr uint32_t SHT_SYMTAB = 2;
constexpr uint32_t SHT_RELA = 4;
constexpr uint32_t SHT_REL = 9;
constexpr uint32_t SHT_DYNSYM = 11;

}  // namespace

bool Ps3Elf::loadFile(const std::string& path, std::string& err) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        err = "cannot open file: " + path;
        return false;
    }
    std::vector<uint8_t> data((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    if (data.empty()) {
        err = "file is empty: " + path;
        return false;
    }
    return loadBytes(std::move(data), err);
}

bool Ps3Elf::loadBytes(std::vector<uint8_t> bytes, std::string& err) {
    bytes_ = std::move(bytes);
    segments.clear();
    sections.clear();
    symbols.clear();
    relocs.clear();
    imports.clear();
    eType = 0;
    eMachine = 0;
    entry = 0;
    entryCode = 0;
    toc = 0;

    const uint8_t* b = bytes_.data();
    const uint64_t size = bytes_.size();
    if (size < 64) {
        err = "file too small for an ELF64 header";
        return false;
    }
    if (b[0] != 0x7F || b[1] != 'E' || b[2] != 'L' || b[3] != 'F') {
        err = "not an ELF file (magic 7F 'ELF' not found)";
        return false;
    }
    if (b[4] != 2) {
        err = "not ELF64 (this project targets PS3 PPU ELF64)";
        return false;
    }
    if (b[5] != 2) {
        err = "not big-endian (PS3 PPU ELF must be ELFDATA2MSB)";
        return false;
    }
    eType = be16(b + 16);
    eMachine = be16(b + 18);
    entry = be64(b + 24);
    if (eMachine != EM_PPC64) {
        err = "not PowerPC64 (e_machine=" + std::to_string(eMachine) + ", expected 21)";
        return false;
    }

    const uint64_t phoff = be64(b + 32);
    const uint64_t shoff = be64(b + 40);
    const uint16_t phentsize = be16(b + 54);
    const uint16_t phnum = be16(b + 56);
    const uint16_t shentsize = be16(b + 58);
    const uint16_t shnum = be16(b + 60);
    const uint16_t shstrndx = be16(b + 62);

    if (phnum > 0) {
        if (phentsize < 56 || phoff + static_cast<uint64_t>(phnum) * phentsize > size) {
            err = "program header table is outside the file";
            return false;
        }
        for (uint16_t i = 0; i < phnum; i++) {
            const uint8_t* p = b + phoff + static_cast<uint64_t>(i) * phentsize;
            ElfSegment s;
            s.type = be32(p + 0);
            s.flags = be32(p + 4);
            s.offset = be64(p + 8);
            s.vaddr = be64(p + 16);
            s.paddr = be64(p + 24);
            s.filesz = be64(p + 32);
            s.memsz = be64(p + 40);
            s.align = be64(p + 48);
            if (s.isLoad() && (s.offset > size || s.filesz > size - s.offset)) {
                err = "PT_LOAD segment " + std::to_string(i) + " extends past end of file";
                return false;
            }
            segments.push_back(s);
        }
    }

    if (shnum > 0) {
        if (shentsize < 64 || shoff + static_cast<uint64_t>(shnum) * shentsize > size) {
            err = "section header table is outside the file";
            return false;
        }
        sections.reserve(shnum);
        for (uint16_t i = 0; i < shnum; i++) {
            const uint8_t* p = b + shoff + static_cast<uint64_t>(i) * shentsize;
            ElfSection s;
            s.type = be32(p + 4);
            s.flags = be64(p + 8);
            s.addr = be64(p + 16);
            s.offset = be64(p + 24);
            s.size = be64(p + 32);
            s.link = be32(p + 40);
            s.info = be32(p + 44);
            s.addralign = be64(p + 48);
            s.entsize = be64(p + 56);
            sections.push_back(s);
        }
        // Section names live in the shstrtab section.
        for (uint16_t i = 0; i < shnum; i++) {
            ElfSection& s = sections[i];
            const uint8_t* p = b + shoff + static_cast<uint64_t>(i) * shentsize;
            const uint32_t nameOff = be32(p + 0);
            if (shstrndx < sections.size()) {
                const ElfSection& str = sections[shstrndx];
                if (nameOff < str.size && str.offset + nameOff < size) {
                    const char* p0 = reinterpret_cast<const char*>(b + str.offset + nameOff);
                    size_t maxLen = static_cast<size_t>(str.size - nameOff);
                    size_t len = 0;
                    while (len < maxLen && p0[len] != '\0') len++;
                    s.name.assign(p0, len);
                }
            }
        }

        auto cstr = [&](uint32_t off, uint64_t strOff, uint64_t strSize) -> std::string {
            if (off >= strSize || strOff + off >= size) return std::string();
            const char* p0 = reinterpret_cast<const char*>(b + strOff + off);
            size_t maxLen = static_cast<size_t>(strSize - off);
            size_t len = 0;
            while (len < maxLen && p0[len] != '\0') len++;
            return std::string(p0, len);
        };

        // Symbols from SHT_SYMTAB / SHT_DYNSYM (Elf64_Sym is 24 bytes, big-endian).
        for (const ElfSection& s : sections) {
            if (s.type != SHT_SYMTAB && s.type != SHT_DYNSYM) continue;
            if (s.entsize < 24 || s.offset > size || s.size > size - s.offset) continue;
            if (s.link >= sections.size()) continue;
            const ElfSection& str = sections[s.link];
            uint64_t count = s.size / s.entsize;
            for (uint64_t i = 0; i < count; i++) {
                const uint8_t* p = b + s.offset + i * s.entsize;
                ElfSymbol sym;
                sym.name = cstr(be32(p + 0), str.offset, str.size);
                sym.info = p[4];
                sym.other = p[5];
                sym.shndx = be16(p + 6);
                sym.value = be64(p + 8);
                sym.size = be64(p + 16);
                symbols.push_back(sym);
            }
        }

        // Relocations from SHT_RELA / SHT_REL.
        for (const ElfSection& s : sections) {
            if (s.type != SHT_RELA && s.type != SHT_REL) continue;
            if (s.offset > size || s.size > size - s.offset) continue;
            bool rela = s.type == SHT_RELA;
            uint64_t minEnt = rela ? 24 : 16;
            uint64_t ent = s.entsize ? s.entsize : minEnt;
            if (ent < minEnt) continue;
            uint64_t count = s.size / ent;
            for (uint64_t i = 0; i < count; i++) {
                const uint8_t* p = b + s.offset + i * ent;
                ElfReloc r;
                r.section = s.name;
                r.offset = be64(p + 0);
                uint64_t info = be64(p + 8);
                r.symbol = static_cast<uint32_t>(info >> 32);
                r.type = static_cast<uint32_t>(info & 0xFFFFFFFFu);
                r.addend = rela ? static_cast<int64_t>(be64(p + 16)) : 0;
                relocs.push_back(r);
            }
        }
    }
    // ELFv1 entry: e_entry can point to a function descriptor {code, TOC, env}.
    // In that case execution starts at descriptor[0] and r2 = descriptor[1].
    entryCode = entry;
    toc = 0;
    if (entry != 0 && !isExec(entry, 4)) {
        uint8_t desc[16];
        if (readBytes(entry, desc, sizeof desc)) {
            uint64_t code = be64(desc);
            uint64_t t = be64(desc + 8);
            if (isExec(code, 4)) {
                entryCode = code;
                toc = t;
            }
        }
    }
    if (entryCode == entry && entry != 0 && !isExec(entry, 4)) {
        // Some PS3 executables use 8-byte descriptors {u32 code, u32 TOC}.
        uint8_t d8[8];
        if (readBytes(entry, d8, sizeof d8)) {
            uint64_t code = be32(d8);
            if (isExec(code, 4)) {
                entryCode = code;
                toc = be32(d8 + 4);
            }
        }
    }
    parseImportTables();
    return true;
}

// PS3 user-space imports live in an array of library entries (libent, 44 bytes
// for struct size 0x2C). Each entry holds the library name, the function count,
// the NID table and the address table (slot per imported function).
void Ps3Elf::parseImportTables() {
    imports.clear();
    auto inFile = [this](uint64_t addr, size_t n) -> bool {
        for (const ElfSegment& s : segments) {
            if (!s.isLoad() || n > s.filesz) continue;
            if (addr >= s.vaddr && addr - s.vaddr <= s.filesz - n) return true;
        }
        return false;
    };
    auto readGuest32 = [this](uint64_t addr, uint32_t& out) -> bool {
        uint8_t w[4];
        if (!readBytes(addr, w, 4)) return false;
        out = be32(w);
        return true;
    };
    auto readGuestString = [this](uint64_t addr, std::string& out) -> bool {
        out.clear();
        for (size_t i = 0; i < 64; i++) {
            uint8_t c = 0;
            if (!readBytes(addr + i, &c, 1)) return false;
            if (c == 0) return !out.empty();
            if (c < 0x20 || c > 0x7E) return false;
            out.push_back(static_cast<char>(c));
        }
        return false;
    };
    struct Libent {
        std::string name;
        uint32_t count = 0;
        uint64_t nidTable = 0;
        uint64_t slotTable = 0;
    };
    auto parseLibent = [&](uint64_t addr, Libent& e) -> bool {
        uint8_t b[44];
        if (!readBytes(addr, b, sizeof b)) return false;
        if (b[0] != 0x2C) return false;  // struct size
        if (be16(b + 2) != 1) return false;  // version
        const uint32_t count = be16(b + 6);
        if (count == 0 || count > 512) return false;
        const uint64_t namePtr = be32(b + 16);
        const uint64_t nidPtr = be32(b + 20);
        const uint64_t slotPtr = be32(b + 24);
        if (namePtr == 0 || nidPtr == 0 || slotPtr == 0) return false;
        if (!inFile(nidPtr, static_cast<size_t>(count) * 4)) return false;
        if (!inFile(slotPtr, static_cast<size_t>(count) * 4)) return false;
        if (!readGuestString(namePtr, e.name)) return false;
        e.count = count;
        e.nidTable = nidPtr;
        e.slotTable = slotPtr;
        return true;
    };

    std::vector<Libent> best;
    for (const ElfSegment& s : segments) {
        if (!s.isLoad() || s.filesz == 0) continue;
        for (uint64_t a = s.vaddr; a + 44 <= s.vaddr + s.filesz; a += 4) {
            uint8_t first = 0;
            if (!readBytes(a, &first, 1) || first != 0x2C) continue;
            std::vector<Libent> chain;
            uint64_t cur = a;
            for (int guard = 0; guard < 64; guard++) {
                Libent e;
                if (!parseLibent(cur, e)) break;
                chain.push_back(e);
                cur += 44;
            }
            if (chain.size() > best.size()) best = std::move(chain);
        }
    }
    for (const Libent& e : best) {
        for (uint32_t i = 0; i < e.count; i++) {
            uint32_t nid = 0, slot = 0;
            if (!readGuest32(e.nidTable + static_cast<uint64_t>(i) * 4, nid)) continue;
            if (!readGuest32(e.slotTable + static_cast<uint64_t>(i) * 4, slot)) continue;
            (void)slot;  // table value = initial stub address; the slot itself is patched
            imports.push_back(Ps3Import{e.name, nid, e.slotTable + static_cast<uint64_t>(i) * 4});
        }
    }
}

const ElfSection* Ps3Elf::section(const std::string& name) const {
    for (const ElfSection& s : sections) {
        if (s.name == name) return &s;
    }
    return nullptr;
}

bool Ps3Elf::readBytes(uint64_t addr, void* dst, size_t n) const {
    for (const ElfSegment& s : segments) {
        if (!s.isLoad() || n > s.filesz) continue;
        if (addr >= s.vaddr && addr - s.vaddr <= s.filesz - n) {
            uint64_t off = s.offset + (addr - s.vaddr);
            if (off > bytes_.size() || n > bytes_.size() - off) return false;
            std::memcpy(dst, bytes_.data() + off, n);
            return true;
        }
    }
    return false;
}

bool Ps3Elf::readWord(uint64_t addr, uint32_t& out) const {
    uint8_t w[4];
    if (!readBytes(addr, w, 4)) return false;
    out = be32(w);
    return true;
}

bool Ps3Elf::isExec(uint64_t addr, uint64_t len) const {
    for (const ElfSegment& s : segments) {
        if (!s.isExec() || len > s.filesz) continue;
        if (addr >= s.vaddr && addr - s.vaddr <= s.filesz - len) return true;
    }
    return false;
}

uint64_t Ps3Elf::execEnd(uint64_t addr) const {
    for (const ElfSegment& s : segments) {
        if (!s.isExec()) continue;
        if (addr >= s.vaddr && addr < s.vaddr + s.filesz) return s.vaddr + s.filesz;
    }
    return 0;
}

uint64_t Ps3Elf::dataEnd() const {
    uint64_t end = 0;
    for (const ElfSegment& s : segments) {
        if (!s.isLoad()) continue;
        uint64_t e = s.vaddr + s.memsz;
        if (e > end) end = e;
    }
    return end;
}

}  // namespace port
