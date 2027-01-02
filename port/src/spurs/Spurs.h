// SPURS (Cell SPU Runtime System) host layer.
//
// PPU-side SPURS calls (attribute setup, SPURS/taskset creation, SPU task
// creation, event flags and lock-free queues) are serviced here. The taskset
// and queue objects live in guest memory so the PPU code and the SPU task read
// the real shared-memory layout; SPU tasks are loaded from the embedded SPU
// ELF and run by the SPU interpreter (src/spu/Spu.cpp).
#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <string>

#include "spu/Spu.h"

namespace port {

struct PpuState;

class Spurs {
public:
    // Handles one cellSpurs* import. Returns true when the name was handled;
    // the return value is written to r3.
    bool handle(const std::string& name, PpuState& s);
    // Runs every SPU task that is ready (called after signals/queue pushes).
    void pump(PpuState& s);

    // Sets the task's bit in the taskset's signalled bitset (guest memory and
    // the task's LS mirror) and wakes the task if it is parked.
    void signalTask(PpuState& s, uint32_t tasksetEa, uint32_t taskId);
    // Consumes a pending signal (guest taskset bit and LS mirror). Returns
    // true when the bit was set.
    bool consumeSignal(PpuState& s, uint32_t tasksetEa, uint32_t taskId);
    void logLine(PpuState& s, const std::string& line);

    // Read-only views for host tests and diagnostics.
    const SpuState* taskSpu(uint32_t tasksetEa, uint32_t taskId) const;
    std::string taskStatus(uint32_t tasksetEa, uint32_t taskId) const;

private:
    struct Task {
        bool used = false;
        uint32_t id = 0;
        uint32_t tasksetEa = 0;
        uint32_t elfEa = 0;
        uint32_t arg[4] = {};
        std::unique_ptr<SpuState> spu;
        bool everRan = false;
        std::string lastStatus;
    };
    struct Taskset {
        bool used = false;
        uint32_t spursEa = 0;
        uint32_t nextId = 0;
        std::map<uint32_t, Task> tasks;
    };
    struct EventFlag {
        bool used = false;
        uint32_t tasksetEa = 0;
        uint32_t clearMode = 0;
        uint32_t direction = 0;
        uint32_t rtId = 0;  // runtime LV2 event flag used for PPU blocking
    };
    struct LfQueue {
        bool used = false;
        uint32_t owner = 0;
        uint32_t buffer = 0;
        uint32_t size = 0;
        uint32_t depth = 0;
        uint32_t direction = 0;
        uint32_t pushCount = 0;
        uint32_t popCount = 0;
    };

    std::map<uint32_t, uint32_t> spurs_;  // spursEa -> nSpus
    std::map<uint32_t, Taskset> tasksets_;
    std::map<uint32_t, EventFlag> flags_;
    std::map<uint32_t, LfQueue> queues_;

    void runTask(PpuState& s, Taskset& ts, Task& t);
};

}  // namespace port
