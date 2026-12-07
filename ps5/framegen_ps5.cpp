/*
 * bayo3-ps5-recomp — PS5 RDNA 2 Coherent 2-Pass Motion-Compensated 2x Frame Generation.
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 *   - Pass 1 (240x135 RG16F): 8x8 block 16-tap hierarchical diamond motion estimation
 *     (eliminates per-pixel speckle noise on fast limbs and slashes).
 *   - Pass 2 (1920x1080 RGBA8): 5-tap spatially smoothed MV lookup + bidirectional warp
 *     with color-consistency disocclusion guard (zero speckle, zero ghosting, crisp HUD).
 */
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

#include "framegen_ps5_spv.h"
#include "platform.h"
#include "vk_gen.h"

namespace nx::plat {
extern std::atomic<int> g_ps5_framegen_mode;
void ps5_hud_note_fg_frame();
void log_line(const char *line);
}  // namespace nx::plat

namespace nx::nvn {

using namespace nx::vk;

namespace {

struct FgPush {
    float inv_w;
    float inv_h;
    float alpha;
    float cut_thresh;
};

struct Ps5FrameGenState {
    bool initialized = false;
    bool failed = false;
    bool prev_valid = false;
    bool logged_active = false;
    VkDevice dev = VK_NULL_HANDLE;
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t mv_w = 0;
    uint32_t mv_h = 0;

    VkImage prev_img = VK_NULL_HANDLE;
    VkImage curr_img = VK_NULL_HANDLE;
    VkImage mv_img = VK_NULL_HANDLE;
    VkImage out_img = VK_NULL_HANDLE;
    VkDeviceMemory prev_mem = VK_NULL_HANDLE;
    VkDeviceMemory curr_mem = VK_NULL_HANDLE;
    VkDeviceMemory mv_mem = VK_NULL_HANDLE;
    VkDeviceMemory out_mem = VK_NULL_HANDLE;
    VkImageView prev_view = VK_NULL_HANDLE;
    VkImageView curr_view = VK_NULL_HANDLE;
    VkImageView mv_view = VK_NULL_HANDLE;
    VkImageView out_view = VK_NULL_HANDLE;
    VkSampler sampler = VK_NULL_HANDLE;

    VkDescriptorSetLayout dsl_mv = VK_NULL_HANDLE;
    VkDescriptorSetLayout dsl_warp = VK_NULL_HANDLE;
    VkPipelineLayout pl_mv = VK_NULL_HANDLE;
    VkPipelineLayout pl_warp = VK_NULL_HANDLE;
    VkShaderModule sm_mv = VK_NULL_HANDLE;
    VkShaderModule sm_warp = VK_NULL_HANDLE;
    VkPipeline pipe_mv = VK_NULL_HANDLE;
    VkPipeline pipe_warp = VK_NULL_HANDLE;
    VkDescriptorPool dpool = VK_NULL_HANDLE;
    VkDescriptorSet dset_mv = VK_NULL_HANDLE;
    VkDescriptorSet dset_warp = VK_NULL_HANDLE;

    VkCommandPool cmd_pool = VK_NULL_HANDLE;
    VkCommandBuffer cb = VK_NULL_HANDLE;
    VkSemaphore acq_sem = VK_NULL_HANDLE;
    VkSemaphore ren_sem = VK_NULL_HANDLE;
    VkFence fence = VK_NULL_HANDLE;

    uint64_t last_real_ns = 0;
    uint64_t fg_frames_presented = 0;
};

Ps5FrameGenState g_fg;

uint32_t find_device_local_mem_type(VkPhysicalDevice phys, uint32_t bits) {
    VkPhysicalDeviceMemoryProperties mp{};
    p_vkGetPhysicalDeviceMemoryProperties(phys, &mp);
    for (uint32_t i = 0; i < mp.memoryTypeCount; ++i) {
        if ((bits & (1u << i)) && (mp.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) {
            return i;
        }
    }
    for (uint32_t i = 0; i < mp.memoryTypeCount; ++i) {
        if (bits & (1u << i)) return i;
    }
    return UINT32_MAX;
}

bool make_fg_image(VkPhysicalDevice phys, VkDevice dev, uint32_t w, uint32_t h, VkFormat fmt,
                   VkImage &img, VkDeviceMemory &mem, VkImageView &view) {
    VkImageCreateInfo ici{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
    ici.imageType = VK_IMAGE_TYPE_2D;
    ici.format = fmt;
    ici.extent = {w, h, 1};
    ici.mipLevels = 1;
    ici.arrayLayers = 1;
    ici.samples = VK_SAMPLE_COUNT_1_BIT;
    ici.tiling = VK_IMAGE_TILING_OPTIMAL;
    ici.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_STORAGE_BIT;
    ici.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    ici.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    if (p_vkCreateImage(dev, &ici, nullptr, &img) != VK_SUCCESS) return false;

    VkMemoryRequirements req{};
    p_vkGetImageMemoryRequirements(dev, img, &req);
    uint32_t mt = find_device_local_mem_type(phys, req.memoryTypeBits);
    if (mt == UINT32_MAX) return false;

    VkMemoryAllocateInfo mai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
    mai.allocationSize = req.size;
    mai.memoryTypeIndex = mt;
    if (p_vkAllocateMemory(dev, &mai, nullptr, &mem) != VK_SUCCESS) return false;
    if (p_vkBindImageMemory(dev, img, mem, 0) != VK_SUCCESS) return false;

    VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
    vci.image = img;
    vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
    vci.format = fmt;
    vci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    return p_vkCreateImageView(dev, &vci, nullptr, &view) == VK_SUCCESS;
}

void barrier_img(VkCommandBuffer cb, VkImage img, VkImageLayout old_l, VkImageLayout new_l) {
    VkImageMemoryBarrier b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
    b.srcAccessMask = VK_ACCESS_MEMORY_WRITE_BIT | VK_ACCESS_MEMORY_READ_BIT;
    b.dstAccessMask = VK_ACCESS_MEMORY_WRITE_BIT | VK_ACCESS_MEMORY_READ_BIT;
    b.oldLayout = old_l;
    b.newLayout = new_l;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = img;
    b.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    p_vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                           0, 0, nullptr, 0, nullptr, 1, &b);
}

void destroy_fg() {
    if (!g_fg.dev) return;
    VkDevice d = g_fg.dev;
    auto kill_img = [&](VkImage &i, VkDeviceMemory &m, VkImageView &v) {
        if (v) p_vkDestroyImageView(d, v, nullptr), v = VK_NULL_HANDLE;
        if (i) p_vkDestroyImage(d, i, nullptr), i = VK_NULL_HANDLE;
        if (m) p_vkFreeMemory(d, m, nullptr), m = VK_NULL_HANDLE;
    };
    kill_img(g_fg.prev_img, g_fg.prev_mem, g_fg.prev_view);
    kill_img(g_fg.curr_img, g_fg.curr_mem, g_fg.curr_view);
    kill_img(g_fg.mv_img, g_fg.mv_mem, g_fg.mv_view);
    kill_img(g_fg.out_img, g_fg.out_mem, g_fg.out_view);
    if (g_fg.sampler) p_vkDestroySampler(d, g_fg.sampler, nullptr), g_fg.sampler = VK_NULL_HANDLE;
    if (g_fg.pipe_mv) p_vkDestroyPipeline(d, g_fg.pipe_mv, nullptr), g_fg.pipe_mv = VK_NULL_HANDLE;
    if (g_fg.pipe_warp) p_vkDestroyPipeline(d, g_fg.pipe_warp, nullptr), g_fg.pipe_warp = VK_NULL_HANDLE;
    if (g_fg.sm_mv) p_vkDestroyShaderModule(d, g_fg.sm_mv, nullptr), g_fg.sm_mv = VK_NULL_HANDLE;
    if (g_fg.sm_warp) p_vkDestroyShaderModule(d, g_fg.sm_warp, nullptr), g_fg.sm_warp = VK_NULL_HANDLE;
    if (g_fg.pl_mv) p_vkDestroyPipelineLayout(d, g_fg.pl_mv, nullptr), g_fg.pl_mv = VK_NULL_HANDLE;
    if (g_fg.pl_warp) p_vkDestroyPipelineLayout(d, g_fg.pl_warp, nullptr), g_fg.pl_warp = VK_NULL_HANDLE;
    if (g_fg.dpool) p_vkDestroyDescriptorPool(d, g_fg.dpool, nullptr), g_fg.dpool = VK_NULL_HANDLE;
    if (g_fg.dsl_mv) p_vkDestroyDescriptorSetLayout(d, g_fg.dsl_mv, nullptr), g_fg.dsl_mv = VK_NULL_HANDLE;
    if (g_fg.dsl_warp) p_vkDestroyDescriptorSetLayout(d, g_fg.dsl_warp, nullptr), g_fg.dsl_warp = VK_NULL_HANDLE;
    if (g_fg.fence) p_vkDestroyFence(d, g_fg.fence, nullptr), g_fg.fence = VK_NULL_HANDLE;
    if (g_fg.acq_sem) p_vkDestroySemaphore(d, g_fg.acq_sem, nullptr), g_fg.acq_sem = VK_NULL_HANDLE;
    if (g_fg.ren_sem) p_vkDestroySemaphore(d, g_fg.ren_sem, nullptr), g_fg.ren_sem = VK_NULL_HANDLE;
    if (g_fg.cmd_pool) p_vkDestroyCommandPool(d, g_fg.cmd_pool, nullptr), g_fg.cmd_pool = VK_NULL_HANDLE;
    g_fg.cb = VK_NULL_HANDLE;
    g_fg.dset_mv = VK_NULL_HANDLE;
    g_fg.dset_warp = VK_NULL_HANDLE;
    g_fg.initialized = false;
    g_fg.prev_valid = false;
    g_fg.width = 0;
    g_fg.height = 0;
}

bool make_compute_pipe(VkDevice dev, VkPipelineLayout pl, const uint32_t *spv, size_t spv_bytes,
                       VkShaderModule &sm, VkPipeline &pipe) {
    VkShaderModuleCreateInfo smci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
    smci.codeSize = spv_bytes;
    smci.pCode = spv;
    if (p_vkCreateShaderModule(dev, &smci, nullptr, &sm) != VK_SUCCESS) return false;
    VkComputePipelineCreateInfo cpci{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
    cpci.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    cpci.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
    cpci.stage.module = sm;
    cpci.stage.pName = "main";
    cpci.layout = pl;
    return p_vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &cpci, nullptr, &pipe) == VK_SUCCESS;
}

bool init_fg(VkPhysicalDevice phys, VkDevice dev, uint32_t qfam, uint32_t w, uint32_t h) {
    if (g_fg.initialized && g_fg.dev == dev && g_fg.width == w && g_fg.height == h) return true;
    destroy_fg();
    g_fg.dev = dev;
    g_fg.width = w;
    g_fg.height = h;
    g_fg.mv_w = std::max(1u, (w + 7u) / 8u);
    g_fg.mv_h = std::max(1u, (h + 7u) / 8u);

    if (!make_fg_image(phys, dev, w, h, VK_FORMAT_R8G8B8A8_UNORM, g_fg.prev_img, g_fg.prev_mem, g_fg.prev_view) ||
        !make_fg_image(phys, dev, w, h, VK_FORMAT_R8G8B8A8_UNORM, g_fg.curr_img, g_fg.curr_mem, g_fg.curr_view) ||
        !make_fg_image(phys, dev, g_fg.mv_w, g_fg.mv_h, VK_FORMAT_R16G16_SFLOAT, g_fg.mv_img, g_fg.mv_mem, g_fg.mv_view) ||
        !make_fg_image(phys, dev, w, h, VK_FORMAT_R8G8B8A8_UNORM, g_fg.out_img, g_fg.out_mem, g_fg.out_view)) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }

    VkSamplerCreateInfo sci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
    sci.magFilter = VK_FILTER_LINEAR;
    sci.minFilter = VK_FILTER_LINEAR;
    sci.addressModeU = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sci.addressModeV = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    if (p_vkCreateSampler(dev, &sci, nullptr, &g_fg.sampler) != VK_SUCCESS) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }

    /* Pass 1 layout: prev, curr -> mv_img */
    VkDescriptorSetLayoutBinding b_mv[3] = {
        {0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr},
        {1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr},
        {2, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr},
    };
    VkDescriptorSetLayoutCreateInfo dsl_mv_ci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
    dsl_mv_ci.bindingCount = 3;
    dsl_mv_ci.pBindings = b_mv;

    /* Pass 2 layout: prev, curr, mv_img -> out_img */
    VkDescriptorSetLayoutBinding b_warp[4] = {
        {0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr},
        {1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr},
        {2, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr},
        {3, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr},
    };
    VkDescriptorSetLayoutCreateInfo dsl_warp_ci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
    dsl_warp_ci.bindingCount = 4;
    dsl_warp_ci.pBindings = b_warp;

    if (p_vkCreateDescriptorSetLayout(dev, &dsl_mv_ci, nullptr, &g_fg.dsl_mv) != VK_SUCCESS ||
        p_vkCreateDescriptorSetLayout(dev, &dsl_warp_ci, nullptr, &g_fg.dsl_warp) != VK_SUCCESS) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }

    VkPushConstantRange pcr{VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(FgPush)};
    VkPipelineLayoutCreateInfo pl_mv_ci{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
    pl_mv_ci.setLayoutCount = 1;
    pl_mv_ci.pSetLayouts = &g_fg.dsl_mv;
    pl_mv_ci.pushConstantRangeCount = 1;
    pl_mv_ci.pPushConstantRanges = &pcr;

    VkPipelineLayoutCreateInfo pl_warp_ci{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
    pl_warp_ci.setLayoutCount = 1;
    pl_warp_ci.pSetLayouts = &g_fg.dsl_warp;
    pl_warp_ci.pushConstantRangeCount = 1;
    pl_warp_ci.pPushConstantRanges = &pcr;

    if (p_vkCreatePipelineLayout(dev, &pl_mv_ci, nullptr, &g_fg.pl_mv) != VK_SUCCESS ||
        p_vkCreatePipelineLayout(dev, &pl_warp_ci, nullptr, &g_fg.pl_warp) != VK_SUCCESS ||
        !make_compute_pipe(dev, g_fg.pl_mv, kBayo3Ps5FgMvSpv, sizeof(kBayo3Ps5FgMvSpv), g_fg.sm_mv, g_fg.pipe_mv) ||
        !make_compute_pipe(dev, g_fg.pl_warp, kBayo3Ps5FgWarpSpv, sizeof(kBayo3Ps5FgWarpSpv), g_fg.sm_warp, g_fg.pipe_warp)) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }

    VkDescriptorPoolSize ps[2] = {
        {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 6},
        {VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 2},
    };
    VkDescriptorPoolCreateInfo dpci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
    dpci.maxSets = 2;
    dpci.poolSizeCount = 2;
    dpci.pPoolSizes = ps;
    if (p_vkCreateDescriptorPool(dev, &dpci, nullptr, &g_fg.dpool) != VK_SUCCESS) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }

    VkDescriptorSetLayout layouts[2] = {g_fg.dsl_mv, g_fg.dsl_warp};
    VkDescriptorSet sets[2]{};
    VkDescriptorSetAllocateInfo dsai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
    dsai.descriptorPool = g_fg.dpool;
    dsai.descriptorSetCount = 2;
    dsai.pSetLayouts = layouts;
    if (p_vkAllocateDescriptorSets(dev, &dsai, sets) != VK_SUCCESS) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }
    g_fg.dset_mv = sets[0];
    g_fg.dset_warp = sets[1];

    VkDescriptorImageInfo di_prev{g_fg.sampler, g_fg.prev_view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
    VkDescriptorImageInfo di_curr{g_fg.sampler, g_fg.curr_view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
    VkDescriptorImageInfo di_mv_rw{VK_NULL_HANDLE, g_fg.mv_view, VK_IMAGE_LAYOUT_GENERAL};
    VkDescriptorImageInfo di_mv_ro{g_fg.sampler, g_fg.mv_view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
    VkDescriptorImageInfo di_out{VK_NULL_HANDLE, g_fg.out_view, VK_IMAGE_LAYOUT_GENERAL};

    VkWriteDescriptorSet ws[7]{};
    ws[0] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, g_fg.dset_mv, 0, 0, 1,
             VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &di_prev, nullptr, nullptr};
    ws[1] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, g_fg.dset_mv, 1, 0, 1,
             VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &di_curr, nullptr, nullptr};
    ws[2] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, g_fg.dset_mv, 2, 0, 1,
             VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, &di_mv_rw, nullptr, nullptr};
    ws[3] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, g_fg.dset_warp, 0, 0, 1,
             VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &di_prev, nullptr, nullptr};
    ws[4] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, g_fg.dset_warp, 1, 0, 1,
             VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &di_curr, nullptr, nullptr};
    ws[5] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, g_fg.dset_warp, 2, 0, 1,
             VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &di_mv_ro, nullptr, nullptr};
    ws[6] = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, g_fg.dset_warp, 3, 0, 1,
             VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, &di_out, nullptr, nullptr};
    p_vkUpdateDescriptorSets(dev, 7, ws, 0, nullptr);

    VkCommandPoolCreateInfo cp{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
    cp.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    cp.queueFamilyIndex = qfam;
    if (p_vkCreateCommandPool(dev, &cp, nullptr, &g_fg.cmd_pool) != VK_SUCCESS) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }
    VkCommandBufferAllocateInfo cbai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
    cbai.commandPool = g_fg.cmd_pool;
    cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cbai.commandBufferCount = 1;
    if (p_vkAllocateCommandBuffers(dev, &cbai, &g_fg.cb) != VK_SUCCESS) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }

    VkSemaphoreCreateInfo semci{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
    VkFenceCreateInfo fci{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    if (p_vkCreateSemaphore(dev, &semci, nullptr, &g_fg.acq_sem) != VK_SUCCESS ||
        p_vkCreateSemaphore(dev, &semci, nullptr, &g_fg.ren_sem) != VK_SUCCESS ||
        p_vkCreateFence(dev, &fci, nullptr, &g_fg.fence) != VK_SUCCESS) {
        destroy_fg();
        g_fg.failed = true;
        return false;
    }

    g_fg.initialized = true;
    g_fg.prev_valid = false;
    char msg[160];
    std::snprintf(msg, sizeof(msg), "[bayo3-ps5] FrameGen 2X Coherent 2-Pass RDNA2 ready (%ux%u, MV %ux%u)",
                  w, h, g_fg.mv_w, g_fg.mv_h);
    plat::log_line(msg);
    return true;
}

}  // namespace

void ps5_framegen_reset() {
    g_fg.prev_valid = false;
    g_fg.last_real_ns = 0;
}

void ps5_framegen_maybe_present_mid(VkPhysicalDevice phys, VkDevice dev, VkQueue queue, uint32_t qfam,
                                    VkSwapchainKHR swapchain, const std::vector<VkImage> &sc_images,
                                    VkExtent2D sc_extent, VkImage src_img, uint32_t src_w, uint32_t src_h,
                                    VkImageLayout src_layout, const int32_t *crop) {
    if (g_fg.failed || !src_img || !swapchain || sc_images.empty() || sc_extent.width == 0 || sc_extent.height == 0) {
        return;
    }
    if (src_layout == VK_IMAGE_LAYOUT_UNDEFINED) return;

    const int mode = plat::g_ps5_framegen_mode.load(std::memory_order_relaxed);
    if (mode == 0 || plat::settings_panel_open()) {
        g_fg.prev_valid = false;
        g_fg.last_real_ns = plat::monotonic_ns();
        return;
    }

    if (!init_fg(phys, dev, qfam, sc_extent.width, sc_extent.height)) {
        return;
    }

    const uint64_t now_ns = plat::monotonic_ns();
    const uint64_t dt_ns = g_fg.last_real_ns ? (now_ns - g_fg.last_real_ns) : 0;
    g_fg.last_real_ns = now_ns;

    const bool do_interp = g_fg.prev_valid && dt_ns > 20500000ULL && dt_ns < 250000000ULL;

    uint32_t fg_idx = 0;
    bool acquired_mid = false;
    if (do_interp) {
        VkResult ar = p_vkAcquireNextImageKHR(dev, swapchain, 5000000ULL, g_fg.acq_sem, VK_NULL_HANDLE, &fg_idx);
        if (ar == VK_SUCCESS || ar == VK_SUBOPTIMAL_KHR) {
            acquired_mid = true;
        }
    }

    p_vkResetCommandBuffer(g_fg.cb, 0);
    VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    if (p_vkBeginCommandBuffer(g_fg.cb, &bi) != VK_SUCCESS) return;

    /* 1. Copy post-FSR swapchain image -> curr_img (1:1 UNORM, identical gamma & HUD) */
    barrier_img(g_fg.cb, src_img, src_layout, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);
    barrier_img(g_fg.cb, g_fg.curr_img, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);

    VkImageBlit blit_in{};
    blit_in.srcSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
    blit_in.srcOffsets[1] = {static_cast<int32_t>(src_w), static_cast<int32_t>(src_h), 1};
    if (crop && crop[2] > 0 && crop[3] > 0 && crop[0] + crop[2] <= static_cast<int32_t>(src_w) &&
        crop[1] + crop[3] <= static_cast<int32_t>(src_h)) {
        blit_in.srcOffsets[0] = {crop[0], crop[1], 0};
        blit_in.srcOffsets[1] = {crop[0] + crop[2], crop[1] + crop[3], 1};
    }
    blit_in.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
    blit_in.dstOffsets[1] = {static_cast<int32_t>(g_fg.width), static_cast<int32_t>(g_fg.height), 1};
    p_vkCmdBlitImage(g_fg.cb, src_img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, g_fg.curr_img,
                     VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &blit_in, VK_FILTER_NEAREST);
    barrier_img(g_fg.cb, src_img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, src_layout);

    /* 2. Coherent 2-pass RDNA 2 motion-compensated interpolation */
    if (acquired_mid) {
        barrier_img(g_fg.cb, g_fg.curr_img, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
        barrier_img(g_fg.cb, g_fg.mv_img, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_GENERAL);

        FgPush pc{1.0f / static_cast<float>(g_fg.width), 1.0f / static_cast<float>(g_fg.height), 0.5f, 0.20f};

        /* Pass 1: 8x8 tile motion estimation (240x135) */
        p_vkCmdBindPipeline(g_fg.cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pipe_mv);
        p_vkCmdBindDescriptorSets(g_fg.cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pl_mv, 0, 1, &g_fg.dset_mv, 0, nullptr);
        p_vkCmdPushConstants(g_fg.cb, g_fg.pl_mv, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(pc), &pc);
        p_vkCmdDispatch(g_fg.cb, (g_fg.mv_w + 7u) / 8u, (g_fg.mv_h + 7u) / 8u, 1);

        barrier_img(g_fg.cb, g_fg.mv_img, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
        barrier_img(g_fg.cb, g_fg.out_img, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_GENERAL);

        /* Pass 2: spatially smoothed MV warp + disocclusion guard (1920x1080) */
        p_vkCmdBindPipeline(g_fg.cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pipe_warp);
        p_vkCmdBindDescriptorSets(g_fg.cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pl_warp, 0, 1, &g_fg.dset_warp, 0, nullptr);
        p_vkCmdPushConstants(g_fg.cb, g_fg.pl_warp, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(pc), &pc);
        p_vkCmdDispatch(g_fg.cb, (g_fg.width + 7u) / 8u, (g_fg.height + 7u) / 8u, 1);

        barrier_img(g_fg.cb, g_fg.out_img, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);
        barrier_img(g_fg.cb, sc_images[fg_idx], VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);

        VkImageBlit blit_out{};
        blit_out.srcSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        blit_out.srcOffsets[1] = {static_cast<int32_t>(g_fg.width), static_cast<int32_t>(g_fg.height), 1};
        blit_out.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        blit_out.dstOffsets[1] = {static_cast<int32_t>(sc_extent.width), static_cast<int32_t>(sc_extent.height), 1};
        p_vkCmdBlitImage(g_fg.cb, g_fg.out_img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, sc_images[fg_idx],
                         VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &blit_out, VK_FILTER_NEAREST);
        barrier_img(g_fg.cb, sc_images[fg_idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR);

        barrier_img(g_fg.cb, g_fg.curr_img, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);
    } else {
        barrier_img(g_fg.cb, g_fg.curr_img, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);
    }

    /* 3. Copy curr_img -> prev_img */
    barrier_img(g_fg.cb, g_fg.prev_img, g_fg.prev_valid ? VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL : VK_IMAGE_LAYOUT_UNDEFINED,
                VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
    VkImageCopy cp_reg{};
    cp_reg.srcSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
    cp_reg.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
    cp_reg.extent = {g_fg.width, g_fg.height, 1};
    p_vkCmdCopyImage(g_fg.cb, g_fg.curr_img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                     g_fg.prev_img, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &cp_reg);
    barrier_img(g_fg.cb, g_fg.prev_img, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);

    if (p_vkEndCommandBuffer(g_fg.cb) != VK_SUCCESS) return;

    p_vkResetFences(dev, 1, &g_fg.fence);
    VkPipelineStageFlags wait_stage = VK_PIPELINE_STAGE_TRANSFER_BIT;
    VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
    si.commandBufferCount = 1;
    si.pCommandBuffers = &g_fg.cb;
    if (acquired_mid) {
        si.waitSemaphoreCount = 1;
        si.pWaitSemaphores = &g_fg.acq_sem;
        si.pWaitDstStageMask = &wait_stage;
        si.signalSemaphoreCount = 1;
        si.pSignalSemaphores = &g_fg.ren_sem;
    }
    if (p_vkQueueSubmit(queue, 1, &si, g_fg.fence) == VK_SUCCESS) {
        p_vkWaitForFences(dev, 1, &g_fg.fence, VK_TRUE, 100000000ULL);
        g_fg.prev_valid = true;
        if (acquired_mid) {
            VkPresentInfoKHR pi{VK_STRUCTURE_TYPE_PRESENT_INFO_KHR};
            pi.waitSemaphoreCount = 1;
            pi.pWaitSemaphores = &g_fg.ren_sem;
            pi.swapchainCount = 1;
            pi.pSwapchains = &swapchain;
            pi.pImageIndices = &fg_idx;
            (void)p_vkQueuePresentKHR(queue, &pi);
            ++g_fg.fg_frames_presented;
            plat::ps5_hud_note_fg_frame();
            if (!g_fg.logged_active) {
                g_fg.logged_active = true;
                plat::log_line("[bayo3-ps5] FrameGen 2X Coherent 2-Pass active");
            }
        }
    }
}

}  // namespace nx::nvn
