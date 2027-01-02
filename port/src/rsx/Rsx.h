// RSX (PS3 GPU) command decoding and renderer interface.
//
// Guest code talks to the GPU through the GCM FIFO: a ring buffer of NV-style
// method packets. This module decodes those packets and forwards the small
// command set used by the compatibility runtime to a Renderer.
//
// Host builds use NullRenderer. Android builds use VulkanRenderer (see
// VulkanRenderer.cpp), which draws a clear frame and presents it.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace port {

struct PpuState;

// NV4097 method numbers used by the minimal command set.
enum RsxMethod : uint32_t {
    NV4097_CLEAR_SURFACE = 0x0100,
    NV4097_SET_COLOR_CLEAR_VALUE = 0x01D8,
    NV4097_SET_VERTEX_DATA_BASE_OFFSET = 0x1738,
    NV4097_SET_VERTEX_DATA_BASE_INDEX = 0x173C,
    NV4097_SET_VERTEX_DATA_ARRAY_FORMAT = 0x1740,
    NV4097_SET_VERTEX_DATA_ARRAY_OFFSET = 0x1680,
    NV4097_SET_BEGIN_END = 0x1808,
    NV4097_DRAW_ARRAYS = 0x1814,
    NV4097_SET_INDEX_ARRAY_ADDRESS = 0x181C,
    NV4097_SET_INDEX_ARRAY_DMA = 0x1820,
    NV4097_DRAW_INDEX_ARRAY = 0x1824,
    NV4097_SET_TEXTURE_OFFSET = 0x1A00,
    NV4097_SET_TEXTURE_FORMAT = 0x1A04,
    NV4097_SET_TEXTURE_ADDRESS = 0x1A08,
    NV4097_SET_TEXTURE_CONTROL0 = 0x1A0C,
    NV4097_SET_TEXTURE_CONTROL1 = 0x1A10,
    NV4097_SET_TEXTURE_FILTER = 0x1A14,
    NV4097_SET_TEXTURE_IMAGE_RECT = 0x1A18,
    RSX_FLIP = 0x1FF0,
};

struct RsxStats {
    int packets = 0;
    int flips = 0;
    int clearSurfaces = 0;
    int drawArrays = 0;
    int drawIndexed = 0;
    int stateSets = 0;
    int unknownMethods = 0;
    uint32_t lastClearColor = 0;
    uint32_t lastClearFlags = 0;
    std::vector<uint32_t> unknownSamples;
};

// A renderer draws decoded frames. Coordinates are not needed yet: the
// compatibility runtime only issues a full-surface clear before each flip.
class Renderer {
public:
    virtual ~Renderer() = default;
    virtual bool ready() const = 0;
    virtual const char* name() const = 0;
    // args is the A8R8G8B8 clear color, flags the NV4097 clear flags.
    virtual void clear(uint32_t argb, uint32_t flags) = 0;
    // Presents the current frame (swap chain present).
    virtual void present() = 0;
    // Draw helpers. Default no-ops until the Vulkan pipeline is complete.
    virtual void drawArrays(uint32_t primitive, uint32_t first, uint32_t count) { (void)primitive; (void)first; (void)count; }
    virtual void drawIndexed(uint32_t primitive, uint32_t first, uint32_t count) { (void)primitive; (void)first; (void)count; }
};

// Host / headless renderer: records what it was asked to draw.
class NullRenderer : public Renderer {
public:
    bool ready() const override { return true; }
    const char* name() const override { return "null"; }
    void clear(uint32_t argb, uint32_t flags) override {
        clears_++;
        lastColor_ = argb;
        lastFlags_ = flags;
    }
    void present() override { presents_++; }

    int clears() const { return clears_; }
    int presents() const { return presents_; }
    uint32_t lastColor() const { return lastColor_; }
    uint32_t lastFlags() const { return lastFlags_; }

private:
    int clears_ = 0;
    int presents_ = 0;
    uint32_t lastColor_ = 0;
    uint32_t lastFlags_ = 0;
};

class Rsx {
public:
    void setRenderer(Renderer* r) { renderer_ = r; }
    Renderer* renderer() const { return renderer_; }

    // GCM FIFO ring in guest memory. Writes wrap around at the end.
    void initFifo(uint64_t controlAddr, uint64_t fifoAddr, uint32_t fifoSize);
    bool fifoReady() const { return fifoSize_ != 0 && fifoAddr_ != 0; }
    uint64_t controlAddr() const { return controlAddr_; }
    uint64_t fifoAddr() const { return fifoAddr_; }
    uint32_t fifoSize() const { return fifoSize_; }
    uint32_t pendingWords() const { return put_ - get_; }
    uint32_t putIndex() const { return put_; }
    uint32_t getIndex() const { return get_; }

    // Appends method packets (1 method header + args per call) to the FIFO.
    // Returns false if the FIFO is not ready or would overflow.
    bool pushMethods(PpuState& s, const std::vector<std::pair<uint32_t, std::vector<uint32_t>>>& calls);

    // Appends a raw word stream (already formed packets) to the FIFO.
    bool pushRaw(PpuState& s, const uint32_t* words, uint32_t count);

    // Decodes and executes all packets currently in the FIFO.
    void process(PpuState& s);

    const RsxStats& stats() const { return stats_; }
    // Names the first unsupported method so the next missing feature is visible.
    std::string report() const;

private:
    void writeWord(PpuState& s, uint32_t w);
    void execMethod(PpuState& s, uint32_t method, uint32_t count, const uint32_t* args);

    Renderer* renderer_ = nullptr;
    uint64_t controlAddr_ = 0;
    uint64_t fifoAddr_ = 0;
    uint32_t fifoSize_ = 0;
    uint32_t put_ = 0;  // word index in the ring
    uint32_t get_ = 0;
    uint32_t primitive_ = 0;
    RsxStats stats_;
};

}  // namespace port
