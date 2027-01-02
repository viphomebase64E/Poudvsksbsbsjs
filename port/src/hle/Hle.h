// High-level emulation (HLE) of PS3 user-space libraries.
//
// Imported PS3 functions are called through `sc` with r11 holding the 32-bit
// NID of the function. Exact NIDs differ between firmware versions and are
// listed in a text file (name <TAB> nid) that the runtime loads at start:
//   port/hle/nids.txt, <elf dir>/nids.txt or $PS3PORT_NIDS.
// Handlers are implemented by name, so adding a NID never needs a rebuild.
#pragma once

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace port {

struct PpuState;

using HleFn = void (*)(PpuState&);

class Hle {
public:
    // Adds or replaces the NID -> handler mapping.
    void registerNid(uint32_t nid, const std::string& name, HleFn fn);
    bool lookup(uint32_t nid, std::string& name, HleFn& fn) const;
    // Loads "name nid" or "nid name" lines. Unknown handler names are skipped
    // and reported in `skipped`.
    bool loadNidFile(const std::string& path, int& mapped, int& skipped, std::string& err);

    size_t size() const { return map_.size(); }
    // All NID mappings as (nid, handler name); used by `ps3port lift --nids`.
    std::vector<std::pair<uint32_t, std::string>> entries() const;
    const std::vector<std::string>& registeredHandlers() const { return handlers_; }

    // Built-in handler by name (nullptr if this build has no such handler).
    static HleFn handlerByName(const std::string& name);
    // Names of all built-in handlers.
    static const std::vector<std::string>& builtinNames();
    // Registers the built-in NIDs that do not depend on the nids file.
    void registerDefaults();

private:
    struct Entry {
        std::string name;
        HleFn fn;
    };
    std::unordered_map<uint32_t, Entry> map_;
    std::vector<std::string> handlers_;
};

}  // namespace port
