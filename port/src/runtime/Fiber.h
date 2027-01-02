// Cooperative fiber context. Uses ucontext on desktop hosts and a small
// AArch64 context switch on Android, where ucontext is not available.
#pragma once

#include <cstddef>
#include <cstdint>

#if defined(__ANDROID__)
struct FiberCtx {
    void* sp = nullptr;
};
#else
#include <ucontext.h>
struct FiberCtx {
    ucontext_t uc{};
    void (*fn)(void*) = nullptr;
    void* arg = nullptr;
};
#endif

// Prepares `ctx` to start `fn(arg)` on the given stack (stackSize bytes).
void fiberInit(FiberCtx& ctx, void (*fn)(void*), void* arg, void* stack, size_t stackSize);

// Saves the current fiber into `from` and resumes `to`.
void fiberSwitch(FiberCtx& from, FiberCtx& to);
