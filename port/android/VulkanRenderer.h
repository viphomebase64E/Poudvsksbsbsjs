// Vulkan renderer for the Android build (stage 6).
//
// The renderer creates a swap chain on the ANativeWindow supplied by the
// Android SurfaceView and presents a clear frame for each decoded RSX flip.
// Draw calls (shaders, textures, meshes) are not implemented yet.
#pragma once

#include <atomic>
#include <cstdint>
#include <string>

#include "rsx/Rsx.h"

struct ANativeWindow;

namespace port {

class VulkanRenderer : public Renderer {
public:
    VulkanRenderer();
    ~VulkanRenderer() override;

    // Binds a window and creates instance/device/swap chain. Returns false
    // with error() set when Vulkan is unavailable on the device.
    bool init(ANativeWindow* window, uint32_t width, uint32_t height);
    void shutdown();

    bool ready() const override;
    const char* name() const override { return "vulkan"; }
    void clear(uint32_t argb, uint32_t flags) override;
    void present() override;

    // Graphics settings. The frame limit and vsync take effect on the next
    // presented frame; the render scale is used when the swap chain is created.
    void setFpsLimit(int fps) { fpsLimit_ = fps < 0 ? 0 : fps; }
    void setScalePercent(int percent) { scale_ = percent <= 0 ? 1.0f : (percent > 100 ? 1.0f : percent / 100.0f); }
    void setVsync(bool on) { vsync_ = on; }
    // Frames presented per second over the last measurement window.
    float fps() const { return fps_.load(); }

    const std::string& error() const { return error_; }

private:
    struct Impl;
    Impl* impl_ = nullptr;
    std::string error_;
    int fpsLimit_ = 0;
    float scale_ = 1.0f;
    bool vsync_ = true;
    std::atomic<float> fps_{0.0f};
};

}  // namespace port
