// Host runner for a lifted module: loads the ELF, registers lifted functions,
// loads the optional NID table, runs the entry and prints the RSX report.
// usage: host_runner <EBOOT.elf> [print64_addr ...]
// The NID table path comes from $PS3PORT_NIDS, or <elf dir>/nids.txt.
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <filesystem>
#include <string>

#include "lifted.h"
#include "runtime/Runtime.h"

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: host_runner <EBOOT.elf> [print64_addr ...]\n");
        return 64;
    }
    port::Runtime rt;
    std::string err;
    if (!rt.loadElf(argv[1], err)) {
        std::fprintf(stderr, "load error: %s\n", err.c_str());
        return 2;
    }
    port::NullRenderer renderer;
    rt.setRenderer(&renderer);
    std::string nids = std::getenv("PS3PORT_NIDS") ? std::getenv("PS3PORT_NIDS") : "";
    {
        std::string elfDir = argv[1];
        const size_t slash = elfDir.find_last_of('/');
        elfDir = slash == std::string::npos ? std::string(".") : elfDir.substr(0, slash);
        std::error_code ec;
        if (nids.empty() && std::filesystem::exists(elfDir + "/nids.txt", ec)) nids = elfDir + "/nids.txt";
        if (nids.empty() && std::filesystem::exists("hle/nids.txt", ec)) nids = "hle/nids.txt";
    }
    if (!nids.empty()) {
        int mapped = 0, skipped = 0;
        if (rt.loadNidTable(nids, mapped, skipped, err)) {
            std::printf("nids: mapped=%d skipped=%d (%s)\n", mapped, skipped, nids.c_str());
        } else {
            std::fprintf(stderr, "nids warning: %s\n", err.c_str());
        }
    }
    std::printf("elf imports: %zu NIDs in %s\n", rt.imports().size(), argv[1]);
    port_lifted::registerFunctions(rt);
    rt.setEntry(port_lifted::kEntry);
    int rc = rt.run();
    std::printf("halt=%d\n", rc);
    std::printf("bound imports: %zu\n", rt.boundImportCount());
    std::printf("%s\n", rt.rsx().report().c_str());
    std::printf("renderer: clears=%d presents=%d lastColor=0x%08X\n", renderer.clears(), renderer.presents(),
                renderer.lastColor());
    {
        const std::string log = rt.logText();
        size_t start = 0;
        std::vector<std::string> lines;
        while (start < log.size()) {
            size_t nl = log.find('\n', start);
            if (nl == std::string::npos) nl = log.size();
            lines.push_back(log.substr(start, nl - start));
            start = nl + 1;
        }
        const size_t first = lines.size() > 30 ? lines.size() - 30 : 0;
        for (size_t i = first; i < lines.size(); i++) std::printf("log: %s\n", lines[i].c_str());
    }
    for (int i = 2; i < argc; i++) {
        uint64_t addr = std::strtoull(argv[i], nullptr, 0);
        try {
            std::printf("mem[0x%llX]=0x%016llX\n", static_cast<unsigned long long>(addr),
                        static_cast<unsigned long long>(rt.mem().r64(addr)));
        } catch (const std::exception& e) {
            std::printf("mem[0x%llX]=ERROR %s\n", static_cast<unsigned long long>(addr), e.what());
        }
    }
    return 0;
}
