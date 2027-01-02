#pragma once
#include <stdexcept>
#include <string>

namespace port {

struct RuntimeError : std::runtime_error {
    explicit RuntimeError(const std::string& m) : std::runtime_error(m) {}
};

// Thrown by the test-harness halt syscall to stop execution cleanly.
struct HaltException {
    int code = 0;
};

}  // namespace port
