#include "runtime/Fiber.h"

#if defined(__ANDROID__)

#if defined(__aarch64__)

extern "C" void port_fiber_swap(void** fromSp, void* toSp);
extern "C" void port_fiber_start();

__asm__(
    ".text\n"
    ".global port_fiber_swap\n"
    ".type port_fiber_swap,%function\n"
    "port_fiber_swap:\n"
    "  sub sp, sp, #160\n"
    "  stp x19, x20, [sp, #0]\n"
    "  stp x21, x22, [sp, #16]\n"
    "  stp x23, x24, [sp, #32]\n"
    "  stp x25, x26, [sp, #48]\n"
    "  stp x27, x28, [sp, #64]\n"
    "  stp x29, x30, [sp, #80]\n"
    "  stp d8, d9, [sp, #96]\n"
    "  stp d10, d11, [sp, #112]\n"
    "  stp d12, d13, [sp, #128]\n"
    "  stp d14, d15, [sp, #144]\n"
    "  mov x2, sp\n"
    "  str x2, [x0]\n"
    "  mov sp, x1\n"
    "  ldp x19, x20, [sp, #0]\n"
    "  ldp x21, x22, [sp, #16]\n"
    "  ldp x23, x24, [sp, #32]\n"
    "  ldp x25, x26, [sp, #48]\n"
    "  ldp x27, x28, [sp, #64]\n"
    "  ldp x29, x30, [sp, #80]\n"
    "  ldp d8, d9, [sp, #96]\n"
    "  ldp d10, d11, [sp, #112]\n"
    "  ldp d12, d13, [sp, #128]\n"
    "  ldp d14, d15, [sp, #144]\n"
    "  add sp, sp, #160\n"
    "  ret\n"
    ".global port_fiber_start\n"
    ".type port_fiber_start,%function\n"
    "port_fiber_start:\n"
    "  mov x0, x20\n"
    "  blr x19\n"
    "  brk #0\n"
    ".previous\n");

void fiberInit(FiberCtx& ctx, void (*fn)(void*), void* arg, void* stack, size_t stackSize) {
    uintptr_t top = (reinterpret_cast<uintptr_t>(stack) + stackSize) & ~uintptr_t(15);
    uint64_t* frame = reinterpret_cast<uint64_t*>(top - 160);
    for (int i = 0; i < 20; i++) frame[i] = 0;
    frame[0] = reinterpret_cast<uint64_t>(fn);                 // x19
    frame[1] = reinterpret_cast<uint64_t>(arg);                // x20
    frame[11] = reinterpret_cast<uint64_t>(&port_fiber_start); // x30 (lr)
    ctx.sp = frame;
}

void fiberSwitch(FiberCtx& from, FiberCtx& to) {
    port_fiber_swap(&from.sp, to.sp);
}

#else  // non-aarch64 Android fallback (should not be used by this build)
#error "Android build is arm64-v8a only"
#endif

#else  // desktop: ucontext

static void fiberTrampoline(unsigned lo, unsigned hi) {
    uintptr_t p = (static_cast<uintptr_t>(hi) << 32) | lo;
    FiberCtx* c = reinterpret_cast<FiberCtx*>(p);
    c->fn(c->arg);
}

void fiberInit(FiberCtx& ctx, void (*fn)(void*), void* arg, void* stack, size_t stackSize) {
    ctx.fn = fn;
    ctx.arg = arg;
    getcontext(&ctx.uc);
    ctx.uc.uc_stack.ss_sp = stack;
    ctx.uc.uc_stack.ss_size = stackSize;
    ctx.uc.uc_link = nullptr;
    uintptr_t p = reinterpret_cast<uintptr_t>(&ctx);
    makecontext(&ctx.uc, reinterpret_cast<void (*)()>(fiberTrampoline), 2,
                static_cast<uint32_t>(p), static_cast<uint32_t>(p >> 32));
}

void fiberSwitch(FiberCtx& from, FiberCtx& to) {
    swapcontext(&from.uc, &to.uc);
}

#endif
