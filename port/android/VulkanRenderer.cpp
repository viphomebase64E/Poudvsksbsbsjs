#include "VulkanRenderer.h"

#ifdef __ANDROID__

#include <android/native_window.h>
#ifndef VK_USE_PLATFORM_ANDROID_KHR
#define VK_USE_PLATFORM_ANDROID_KHR 1
#endif
#include <vulkan/vulkan.h>
#include <vulkan/vulkan_android.h>

#include <chrono>
#include <cstdio>
#include <cstring>
#include <thread>
#include <vector>

namespace port {

namespace {

#define VK_TRY(expr)                                                    \
    do {                                                                \
        VkResult _r = (expr);                                           \
        if (_r != VK_SUCCESS) {                                         \
            char _b[128];                                               \
            std::snprintf(_b, sizeof _b, "%s failed (VkResult=%d)", #expr, static_cast<int>(_r)); \
            error_ = _b;                                                \
            return false;                                               \
        }                                                               \
    } while (0)

}  // namespace

struct VulkanRenderer::Impl {
    ANativeWindow* window = nullptr;
    uint32_t width = 0;
    uint32_t height = 0;
    VkInstance instance = VK_NULL_HANDLE;
    VkSurfaceKHR surface = VK_NULL_HANDLE;
    VkPhysicalDevice phys = VK_NULL_HANDLE;
    VkDevice device = VK_NULL_HANDLE;
    uint32_t queueFamily = 0;
    VkQueue queue = VK_NULL_HANDLE;
    VkSwapchainKHR swapchain = VK_NULL_HANDLE;
    std::vector<VkImage> images;
    std::vector<VkImageView> views;
    std::vector<VkFramebuffer> framebuffers;
    VkFormat format = VK_FORMAT_B8G8R8A8_UNORM;
    VkRenderPass renderPass = VK_NULL_HANDLE;
    VkCommandPool cmdPool = VK_NULL_HANDLE;
    VkCommandBuffer cmd = VK_NULL_HANDLE;
    VkSemaphore semAvailable = VK_NULL_HANDLE;
    VkSemaphore semFinished = VK_NULL_HANDLE;
    VkFence fence = VK_NULL_HANDLE;
    bool hasClear = false;
    uint32_t clearColor = 0xFF000000u;
    uint32_t clearFlags = 0;
    std::chrono::steady_clock::time_point lastPresent{};
    std::chrono::steady_clock::time_point fpsWindowStart = std::chrono::steady_clock::now();
    uint32_t fpsFrames = 0;
};

VulkanRenderer::VulkanRenderer() = default;

VulkanRenderer::~VulkanRenderer() {
    shutdown();
    delete impl_;
    impl_ = nullptr;
}

bool VulkanRenderer::ready() const {
    return impl_ != nullptr && impl_->device != VK_NULL_HANDLE && impl_->swapchain != VK_NULL_HANDLE;
}

void VulkanRenderer::clear(uint32_t argb, uint32_t flags) {
    if (!impl_) return;
    impl_->clearColor = argb;
    impl_->clearFlags = flags;
    impl_->hasClear = true;
}

bool VulkanRenderer::init(ANativeWindow* window, uint32_t width, uint32_t height) {
    shutdown();
    if (!impl_) impl_ = new Impl();
    Impl& d = *impl_;
    d.window = window;
    d.width = width > 0 ? width : 1280;
    d.height = height > 0 ? height : 720;
    if (window == nullptr) {
        error_ = "no Android window";
        return false;
    }

    // ---- instance + surface -------------------------------------------------
    const char* exts[] = {"VK_KHR_surface", "VK_KHR_android_surface"};
    VkApplicationInfo app{};
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "contrastcore";
    app.apiVersion = VK_API_VERSION_1_0;
    VkInstanceCreateInfo ici{};
    ici.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ici.pApplicationInfo = &app;
    ici.enabledExtensionCount = 2;
    ici.ppEnabledExtensionNames = exts;
    VK_TRY(vkCreateInstance(&ici, nullptr, &d.instance));

    VkAndroidSurfaceCreateInfoKHR sci{};
    sci.sType = VK_STRUCTURE_TYPE_ANDROID_SURFACE_CREATE_INFO_KHR;
    sci.window = window;
    VK_TRY(vkCreateAndroidSurfaceKHR(d.instance, &sci, nullptr, &d.surface));

    // ---- physical device + queue --------------------------------------------
    uint32_t count = 0;
    VK_TRY(vkEnumeratePhysicalDevices(d.instance, &count, nullptr));
    if (count == 0) {
        error_ = "no Vulkan physical device";
        return false;
    }
    std::vector<VkPhysicalDevice> phys(count);
    VK_TRY(vkEnumeratePhysicalDevices(d.instance, &count, phys.data()));
    d.phys = phys[0];
    for (VkPhysicalDevice p : phys) {
        uint32_t qc = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(p, &qc, nullptr);
        std::vector<VkQueueFamilyProperties> qp(qc);
        vkGetPhysicalDeviceQueueFamilyProperties(p, &qc, qp.data());
        bool found = false;
        for (uint32_t i = 0; i < qc; i++) {
            VkBool32 present = VK_FALSE;
            vkGetPhysicalDeviceSurfaceSupportKHR(p, i, d.surface, &present);
            if ((qp[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) && present) {
                d.phys = p;
                d.queueFamily = i;
                found = true;
                break;
            }
        }
        if (found) break;
    }
    float prio = 1.0f;
    VkDeviceQueueCreateInfo qci{};
    qci.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
    qci.queueFamilyIndex = d.queueFamily;
    qci.queueCount = 1;
    qci.pQueuePriorities = &prio;
    const char* devExts[] = {"VK_KHR_swapchain"};
    VkDeviceCreateInfo dci{};
    dci.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    dci.queueCreateInfoCount = 1;
    dci.pQueueCreateInfos = &qci;
    dci.enabledExtensionCount = 1;
    dci.ppEnabledExtensionNames = devExts;
    VK_TRY(vkCreateDevice(d.phys, &dci, nullptr, &d.device));
    vkGetDeviceQueue(d.device, d.queueFamily, 0, &d.queue);

    // ---- swap chain ----------------------------------------------------------
    VkSurfaceCapabilitiesKHR caps{};
    VK_TRY(vkGetPhysicalDeviceSurfaceCapabilitiesKHR(d.phys, d.surface, &caps));
    uint32_t fc = 0;
    vkGetPhysicalDeviceSurfaceFormatsKHR(d.phys, d.surface, &fc, nullptr);
    std::vector<VkSurfaceFormatKHR> formats(fc);
    vkGetPhysicalDeviceSurfaceFormatsKHR(d.phys, d.surface, &fc, formats.data());
    VkSurfaceFormatKHR chosen = formats.empty() ? VkSurfaceFormatKHR{VK_FORMAT_B8G8R8A8_UNORM, VK_COLOR_SPACE_SRGB_NONLINEAR_KHR}
                                                : formats[0];
    for (const auto& f : formats) {
        if (f.format == VK_FORMAT_B8G8R8A8_UNORM || f.format == VK_FORMAT_R8G8B8A8_UNORM) {
            chosen = f;
            break;
        }
    }
    d.format = chosen.format;
    VkExtent2D extent = caps.currentExtent;
    if (extent.width == 0xFFFFFFFFu || extent.height == 0xFFFFFFFFu) {
        extent.width = d.width < caps.minImageExtent.width ? caps.minImageExtent.width
                      : (d.width > caps.maxImageExtent.width ? caps.maxImageExtent.width : d.width);
        extent.height = d.height < caps.minImageExtent.height ? caps.minImageExtent.height
                        : (d.height > caps.maxImageExtent.height ? caps.maxImageExtent.height : d.height);
    }
    d.width = extent.width;
    d.height = extent.height;
    uint32_t imageCount = caps.minImageCount + 1;
    if (caps.maxImageCount > 0 && imageCount > caps.maxImageCount) imageCount = caps.maxImageCount;
    VkSwapchainCreateInfoKHR swci{};
    swci.sType = VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR;
    swci.surface = d.surface;
    swci.minImageCount = imageCount;
    swci.imageFormat = chosen.format;
    swci.imageColorSpace = chosen.colorSpace;
    swci.imageExtent = extent;
    swci.imageArrayLayers = 1;
    swci.imageUsage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
    swci.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
    swci.preTransform = caps.currentTransform;
    swci.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
    swci.presentMode = VK_PRESENT_MODE_FIFO_KHR;
    if (!vsync_) {
        // VSync off: use immediate/mailbox when the device offers it.
        uint32_t pmc = 0;
        vkGetPhysicalDeviceSurfacePresentModesKHR(d.phys, d.surface, &pmc, nullptr);
        std::vector<VkPresentModeKHR> modes(pmc);
        vkGetPhysicalDeviceSurfacePresentModesKHR(d.phys, d.surface, &pmc, modes.data());
        for (VkPresentModeKHR m : modes) {
            if (m == VK_PRESENT_MODE_IMMEDIATE_KHR) { swci.presentMode = m; break; }
            if (m == VK_PRESENT_MODE_MAILBOX_KHR) swci.presentMode = m;
        }
    }
    swci.clipped = VK_TRUE;
    VK_TRY(vkCreateSwapchainKHR(d.device, &swci, nullptr, &d.swapchain));

    vkGetSwapchainImagesKHR(d.device, d.swapchain, &imageCount, nullptr);
    d.images.resize(imageCount);
    vkGetSwapchainImagesKHR(d.device, d.swapchain, &imageCount, d.images.data());

    // ---- render pass (single color attachment, clear only) ------------------
    VkAttachmentDescription att{};
    att.format = d.format;
    att.samples = VK_SAMPLE_COUNT_1_BIT;
    att.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
    att.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    att.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    att.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    att.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    att.finalLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
    VkAttachmentReference ref{};
    ref.attachment = 0;
    ref.layout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
    VkSubpassDescription sub{};
    sub.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sub.colorAttachmentCount = 1;
    sub.pColorAttachments = &ref;
    VkRenderPassCreateInfo rpci{};
    rpci.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO;
    rpci.attachmentCount = 1;
    rpci.pAttachments = &att;
    rpci.subpassCount = 1;
    rpci.pSubpasses = &sub;
    VK_TRY(vkCreateRenderPass(d.device, &rpci, nullptr, &d.renderPass));

    d.views.resize(imageCount);
    d.framebuffers.resize(imageCount);
    for (uint32_t i = 0; i < imageCount; i++) {
        VkImageViewCreateInfo vci{};
        vci.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO;
        vci.image = d.images[i];
        vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vci.format = d.format;
        vci.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        vci.subresourceRange.levelCount = 1;
        vci.subresourceRange.layerCount = 1;
        VK_TRY(vkCreateImageView(d.device, &vci, nullptr, &d.views[i]));
        VkFramebufferCreateInfo fci{};
        fci.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO;
        fci.renderPass = d.renderPass;
        fci.attachmentCount = 1;
        fci.pAttachments = &d.views[i];
        fci.width = d.width;
        fci.height = d.height;
        fci.layers = 1;
        VK_TRY(vkCreateFramebuffer(d.device, &fci, nullptr, &d.framebuffers[i]));
    }

    // ---- command pool, command buffer, sync objects --------------------------
    VkCommandPoolCreateInfo cpci{};
    cpci.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
    cpci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    cpci.queueFamilyIndex = d.queueFamily;
    VK_TRY(vkCreateCommandPool(d.device, &cpci, nullptr, &d.cmdPool));
    VkCommandBufferAllocateInfo cbai{};
    cbai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
    cbai.commandPool = d.cmdPool;
    cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cbai.commandBufferCount = 1;
    VK_TRY(vkAllocateCommandBuffers(d.device, &cbai, &d.cmd));
    VkSemaphoreCreateInfo sci2{};
    sci2.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO;
    VK_TRY(vkCreateSemaphore(d.device, &sci2, nullptr, &d.semAvailable));
    VK_TRY(vkCreateSemaphore(d.device, &sci2, nullptr, &d.semFinished));
    VkFenceCreateInfo fci2{};
    fci2.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
    fci2.flags = VK_FENCE_CREATE_SIGNALED_BIT;
    VK_TRY(vkCreateFence(d.device, &fci2, nullptr, &d.fence));
    error_.clear();
    return true;
}

void VulkanRenderer::shutdown() {
    if (!impl_) return;
    Impl& d = *impl_;
    if (d.device != VK_NULL_HANDLE) {
        vkDeviceWaitIdle(d.device);
        if (d.fence) vkDestroyFence(d.device, d.fence, nullptr);
        if (d.semFinished) vkDestroySemaphore(d.device, d.semFinished, nullptr);
        if (d.semAvailable) vkDestroySemaphore(d.device, d.semAvailable, nullptr);
        if (d.cmdPool) vkDestroyCommandPool(d.device, d.cmdPool, nullptr);
        for (VkFramebuffer fb : d.framebuffers) vkDestroyFramebuffer(d.device, fb, nullptr);
        for (VkImageView v : d.views) vkDestroyImageView(d.device, v, nullptr);
        if (d.renderPass) vkDestroyRenderPass(d.device, d.renderPass, nullptr);
        if (d.swapchain) vkDestroySwapchainKHR(d.device, d.swapchain, nullptr);
        vkDestroyDevice(d.device, nullptr);
    }
    if (d.surface != VK_NULL_HANDLE && d.instance != VK_NULL_HANDLE) {
        vkDestroySurfaceKHR(d.instance, d.surface, nullptr);
    }
    if (d.instance != VK_NULL_HANDLE) vkDestroyInstance(d.instance, nullptr);
    d = Impl{};
}

void VulkanRenderer::present() {
    if (!ready()) return;
    Impl& d = *impl_;
    vkWaitForFences(d.device, 1, &d.fence, VK_TRUE, UINT64_MAX);
    vkResetFences(d.device, 1, &d.fence);
    uint32_t idx = 0;
    VkResult r = vkAcquireNextImageKHR(d.device, d.swapchain, UINT64_MAX, d.semAvailable, VK_NULL_HANDLE, &idx);
    if (r != VK_SUCCESS && r != VK_SUBOPTIMAL_KHR) return;

    vkResetCommandBuffer(d.cmd, 0);
    VkCommandBufferBeginInfo bi{};
    bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    vkBeginCommandBuffer(d.cmd, &bi);
    VkClearValue cv{};
    const uint32_t c = d.clearColor;
    cv.color.float32[0] = ((c >> 16) & 0xFFu) / 255.0f;
    cv.color.float32[1] = ((c >> 8) & 0xFFu) / 255.0f;
    cv.color.float32[2] = (c & 0xFFu) / 255.0f;
    cv.color.float32[3] = ((c >> 24) & 0xFFu) / 255.0f;
    VkRenderPassBeginInfo rp{};
    rp.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO;
    rp.renderPass = d.renderPass;
    rp.framebuffer = d.framebuffers[idx];
    rp.renderArea.extent = VkExtent2D{d.width, d.height};
    rp.clearValueCount = 1;
    rp.pClearValues = &cv;
    vkCmdBeginRenderPass(d.cmd, &rp, VK_SUBPASS_CONTENTS_INLINE);
    vkCmdEndRenderPass(d.cmd);
    vkEndCommandBuffer(d.cmd);

    VkPipelineStageFlags waitStage = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    VkSubmitInfo si{};
    si.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    si.waitSemaphoreCount = 1;
    si.pWaitSemaphores = &d.semAvailable;
    si.pWaitDstStageMask = &waitStage;
    si.commandBufferCount = 1;
    si.pCommandBuffers = &d.cmd;
    si.signalSemaphoreCount = 1;
    si.pSignalSemaphores = &d.semFinished;
    if (vkQueueSubmit(d.queue, 1, &si, d.fence) != VK_SUCCESS) return;

    VkPresentInfoKHR pi{};
    pi.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR;
    pi.waitSemaphoreCount = 1;
    pi.pWaitSemaphores = &d.semFinished;
    pi.swapchainCount = 1;
    pi.pSwapchains = &d.swapchain;
    pi.pImageIndices = &idx;
    vkQueuePresentKHR(d.queue, &pi);
    vkQueueWaitIdle(d.queue);

    // Frame limiter: keep a minimum period between presented frames.
    if (fpsLimit_ > 0) {
        const auto period = std::chrono::nanoseconds(1000000000LL / fpsLimit_);
        auto now = std::chrono::steady_clock::now();
        if (d.lastPresent.time_since_epoch().count() != 0) {
            const auto due = d.lastPresent + period;
            if (due > now) {
                std::this_thread::sleep_until(due);
                now = std::chrono::steady_clock::now();
            }
        }
        d.lastPresent = now;
    }

    // FPS measurement over ~0.5 s windows.
    d.fpsFrames++;
    auto now2 = std::chrono::steady_clock::now();
    double dt = std::chrono::duration<double>(now2 - d.fpsWindowStart).count();
    if (dt >= 0.5) {
        fps_.store(static_cast<float>(d.fpsFrames / dt));
        d.fpsFrames = 0;
        d.fpsWindowStart = now2;
    }
}

}  // namespace port

#else  // !__ANDROID__

namespace port {

struct VulkanRenderer::Impl {};

VulkanRenderer::VulkanRenderer() = default;
VulkanRenderer::~VulkanRenderer() = default;
bool VulkanRenderer::init(ANativeWindow*, uint32_t, uint32_t) {
    error_ = "Vulkan renderer is built only for Android";
    return false;
}
void VulkanRenderer::shutdown() {}
bool VulkanRenderer::ready() const { return false; }
void VulkanRenderer::clear(uint32_t, uint32_t) {}
void VulkanRenderer::present() {}

}  // namespace port

#endif
