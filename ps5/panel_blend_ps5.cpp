/*
 * bayo3-ps5-recomp — True Alpha-Blended Vulkan Overlay Pass for PS5 HUD & Umbran Menu.
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Replaces vkCmdBlitImage in settings_panel_record() with a lightweight LOAD_OP_LOAD
 * graphics render pass using standard SRC_ALPHA / ONE_MINUS_SRC_ALPHA blending so
 * chamfered corners, soft Umbran aura glow, and translucent obsidian glass composite
 * cleanly over the live game frame with zero black rectangular corners.
 */
#include <cstdint>
#include <vector>

#include "panel_blend_ps5_spv.h"
#include "vk_gen.h"

namespace nx::nvn {

using namespace nx::vk;

namespace {

struct PanelSlot {
    VkImage img = VK_NULL_HANDLE;
    VkFormat fmt = VK_FORMAT_UNDEFINED;
    uint32_t w = 0;
    uint32_t h = 0;
    VkImageView view = VK_NULL_HANDLE;
    VkDescriptorSet dset = VK_NULL_HANDLE;
};

struct PanelBlendState {
    bool ready = false;
    bool failed = false;
    VkDevice dev = VK_NULL_HANDLE;
    VkFormat sc_fmt = VK_FORMAT_UNDEFINED;
    VkExtent2D sc_ext{0, 0};

    VkRenderPass rp = VK_NULL_HANDLE;
    VkDescriptorSetLayout dsl = VK_NULL_HANDLE;
    VkPipelineLayout pl = VK_NULL_HANDLE;
    VkShaderModule vs = VK_NULL_HANDLE;
    VkShaderModule fs = VK_NULL_HANDLE;
    VkPipeline pipe = VK_NULL_HANDLE;
    VkSampler sampler = VK_NULL_HANDLE;
    VkDescriptorPool dpool = VK_NULL_HANDLE;
    PanelSlot slots[2]{};

    std::vector<VkImage> sc_imgs;
    std::vector<VkImageView> sc_views;
    std::vector<VkFramebuffer> sc_fbs;
};

PanelBlendState g_pb;

void destroy_sc_targets() {
    if (!g_pb.dev) return;
    for (auto fb : g_pb.sc_fbs)
        if (fb) p_vkDestroyFramebuffer(g_pb.dev, fb, nullptr);
    for (auto v : g_pb.sc_views)
        if (v) p_vkDestroyImageView(g_pb.dev, v, nullptr);
    g_pb.sc_fbs.clear();
    g_pb.sc_views.clear();
    g_pb.sc_imgs.clear();
}

void destroy_all() {
    if (!g_pb.dev) return;
    VkDevice d = g_pb.dev;
    destroy_sc_targets();
    for (auto &slot : g_pb.slots) {
        if (slot.view) p_vkDestroyImageView(d, slot.view, nullptr);
        slot = PanelSlot{};
    }
    if (g_pb.pipe) p_vkDestroyPipeline(d, g_pb.pipe, nullptr), g_pb.pipe = VK_NULL_HANDLE;
    if (g_pb.vs) p_vkDestroyShaderModule(d, g_pb.vs, nullptr), g_pb.vs = VK_NULL_HANDLE;
    if (g_pb.fs) p_vkDestroyShaderModule(d, g_pb.fs, nullptr), g_pb.fs = VK_NULL_HANDLE;
    if (g_pb.pl) p_vkDestroyPipelineLayout(d, g_pb.pl, nullptr), g_pb.pl = VK_NULL_HANDLE;
    if (g_pb.dpool) p_vkDestroyDescriptorPool(d, g_pb.dpool, nullptr), g_pb.dpool = VK_NULL_HANDLE;
    if (g_pb.dsl) p_vkDestroyDescriptorSetLayout(d, g_pb.dsl, nullptr), g_pb.dsl = VK_NULL_HANDLE;
    if (g_pb.sampler) p_vkDestroySampler(d, g_pb.sampler, nullptr), g_pb.sampler = VK_NULL_HANDLE;
    if (g_pb.rp) p_vkDestroyRenderPass(d, g_pb.rp, nullptr), g_pb.rp = VK_NULL_HANDLE;
    g_pb.ready = false;
}

bool ensure_pipeline(VkDevice dev, VkFormat sc_fmt) {
    if (g_pb.ready && g_pb.dev == dev && g_pb.sc_fmt == sc_fmt) return true;
    destroy_all();
    g_pb.dev = dev;
    g_pb.sc_fmt = sc_fmt;

    VkAttachmentDescription att{};
    att.format = sc_fmt;
    att.samples = VK_SAMPLE_COUNT_1_BIT;
    att.loadOp = VK_ATTACHMENT_LOAD_OP_LOAD;
    att.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    att.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    att.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    att.initialLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
    att.finalLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;

    VkAttachmentReference ref{0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription sp{};
    sp.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sp.colorAttachmentCount = 1;
    sp.pColorAttachments = &ref;

    VkRenderPassCreateInfo rpci{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
    rpci.attachmentCount = 1;
    rpci.pAttachments = &att;
    rpci.subpassCount = 1;
    rpci.pSubpasses = &sp;
    if (p_vkCreateRenderPass(dev, &rpci, nullptr, &g_pb.rp) != VK_SUCCESS) {
        g_pb.failed = true;
        return false;
    }

    VkSamplerCreateInfo sci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
    sci.magFilter = VK_FILTER_LINEAR;
    sci.minFilter = VK_FILTER_LINEAR;
    sci.addressModeU = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sci.addressModeV = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    if (p_vkCreateSampler(dev, &sci, nullptr, &g_pb.sampler) != VK_SUCCESS) {
        destroy_all();
        g_pb.failed = true;
        return false;
    }

    VkDescriptorSetLayoutBinding b{0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_FRAGMENT_BIT, nullptr};
    VkDescriptorSetLayoutCreateInfo dslci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
    dslci.bindingCount = 1;
    dslci.pBindings = &b;
    if (p_vkCreateDescriptorSetLayout(dev, &dslci, nullptr, &g_pb.dsl) != VK_SUCCESS) {
        destroy_all();
        g_pb.failed = true;
        return false;
    }

    VkPipelineLayoutCreateInfo plci{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
    plci.setLayoutCount = 1;
    plci.pSetLayouts = &g_pb.dsl;
    if (p_vkCreatePipelineLayout(dev, &plci, nullptr, &g_pb.pl) != VK_SUCCESS) {
        destroy_all();
        g_pb.failed = true;
        return false;
    }

    VkShaderModuleCreateInfo vci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
    vci.codeSize = sizeof(kBayo3Ps5PanelVertSpv);
    vci.pCode = kBayo3Ps5PanelVertSpv;
    VkShaderModuleCreateInfo fci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
    fci.codeSize = sizeof(kBayo3Ps5PanelFragSpv);
    fci.pCode = kBayo3Ps5PanelFragSpv;
    if (p_vkCreateShaderModule(dev, &vci, nullptr, &g_pb.vs) != VK_SUCCESS ||
        p_vkCreateShaderModule(dev, &fci, nullptr, &g_pb.fs) != VK_SUCCESS) {
        destroy_all();
        g_pb.failed = true;
        return false;
    }

    VkPipelineShaderStageCreateInfo stages[2]{};
    stages[0] = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, nullptr, 0, VK_SHADER_STAGE_VERTEX_BIT, g_pb.vs, "main", nullptr};
    stages[1] = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, nullptr, 0, VK_SHADER_STAGE_FRAGMENT_BIT, g_pb.fs, "main", nullptr};

    VkPipelineVertexInputStateCreateInfo vi{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
    VkPipelineInputAssemblyStateCreateInfo ia{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
    ia.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
    VkPipelineViewportStateCreateInfo vp{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
    vp.viewportCount = 1;
    vp.scissorCount = 1;
    VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
    rs.polygonMode = VK_POLYGON_MODE_FILL;
    rs.cullMode = VK_CULL_MODE_NONE;
    rs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
    rs.lineWidth = 1.0f;
    VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;

    VkPipelineColorBlendAttachmentState cba{};
    cba.blendEnable = VK_TRUE;
    cba.srcColorBlendFactor = VK_BLEND_FACTOR_SRC_ALPHA;
    cba.dstColorBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
    cba.colorBlendOp = VK_BLEND_OP_ADD;
    cba.srcAlphaBlendFactor = VK_BLEND_FACTOR_ONE;
    cba.dstAlphaBlendFactor = VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
    cba.alphaBlendOp = VK_BLEND_OP_ADD;
    cba.colorWriteMask = VK_COLOR_COMPONENT_R_BIT | VK_COLOR_COMPONENT_G_BIT |
                         VK_COLOR_COMPONENT_B_BIT | VK_COLOR_COMPONENT_A_BIT;
    VkPipelineColorBlendStateCreateInfo cbci{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
    cbci.attachmentCount = 1;
    cbci.pAttachments = &cba;

    VkDynamicState dyns[2] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
    VkPipelineDynamicStateCreateInfo dci{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
    dci.dynamicStateCount = 2;
    dci.pDynamicStates = dyns;

    VkGraphicsPipelineCreateInfo gpci{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
    gpci.stageCount = 2;
    gpci.pStages = stages;
    gpci.pVertexInputState = &vi;
    gpci.pInputAssemblyState = &ia;
    gpci.pViewportState = &vp;
    gpci.pRasterizationState = &rs;
    gpci.pMultisampleState = &ms;
    gpci.pColorBlendState = &cbci;
    gpci.pDynamicState = &dci;
    gpci.layout = g_pb.pl;
    gpci.renderPass = g_pb.rp;
    if (p_vkCreateGraphicsPipelines(dev, VK_NULL_HANDLE, 1, &gpci, nullptr, &g_pb.pipe) != VK_SUCCESS) {
        destroy_all();
        g_pb.failed = true;
        return false;
    }

    VkDescriptorPoolSize ps{VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 2};
    VkDescriptorPoolCreateInfo dpci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
    dpci.maxSets = 2;
    dpci.poolSizeCount = 1;
    dpci.pPoolSizes = &ps;
    if (p_vkCreateDescriptorPool(dev, &dpci, nullptr, &g_pb.dpool) != VK_SUCCESS) {
        destroy_all();
        g_pb.failed = true;
        return false;
    }

    VkDescriptorSetLayout dsls[2] = {g_pb.dsl, g_pb.dsl};
    VkDescriptorSet dsets[2] = {VK_NULL_HANDLE, VK_NULL_HANDLE};
    VkDescriptorSetAllocateInfo dsai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
    dsai.descriptorPool = g_pb.dpool;
    dsai.descriptorSetCount = 2;
    dsai.pSetLayouts = dsls;
    if (p_vkAllocateDescriptorSets(dev, &dsai, dsets) != VK_SUCCESS) {
        destroy_all();
        g_pb.failed = true;
        return false;
    }
    g_pb.slots[0].dset = dsets[0];
    g_pb.slots[1].dset = dsets[1];

    g_pb.ready = true;
    return true;
}

VkFramebuffer find_or_make_fb(VkImage dst_img, VkFormat sc_fmt, VkExtent2D ext) {
    if (g_pb.sc_ext.width != ext.width || g_pb.sc_ext.height != ext.height) {
        destroy_sc_targets();
        g_pb.sc_ext = ext;
    }
    for (size_t i = 0; i < g_pb.sc_imgs.size(); ++i) {
        if (g_pb.sc_imgs[i] == dst_img) return g_pb.sc_fbs[i];
    }
    VkImageViewCreateInfo ivci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
    ivci.image = dst_img;
    ivci.viewType = VK_IMAGE_VIEW_TYPE_2D;
    ivci.format = sc_fmt;
    ivci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    VkImageView v = VK_NULL_HANDLE;
    if (p_vkCreateImageView(g_pb.dev, &ivci, nullptr, &v) != VK_SUCCESS) return VK_NULL_HANDLE;

    VkFramebufferCreateInfo fbci{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
    fbci.renderPass = g_pb.rp;
    fbci.attachmentCount = 1;
    fbci.pAttachments = &v;
    fbci.width = ext.width;
    fbci.height = ext.height;
    fbci.layers = 1;
    VkFramebuffer fb = VK_NULL_HANDLE;
    if (p_vkCreateFramebuffer(g_pb.dev, &fbci, nullptr, &fb) != VK_SUCCESS) {
        p_vkDestroyImageView(g_pb.dev, v, nullptr);
        return VK_NULL_HANDLE;
    }
    g_pb.sc_imgs.push_back(dst_img);
    g_pb.sc_views.push_back(v);
    g_pb.sc_fbs.push_back(fb);
    return fb;
}

}  // namespace

bool ps5_panel_alpha_blend_slot(VkDevice dev, VkCommandBuffer cb, VkImage dst_img, VkFormat sc_fmt, VkExtent2D sc_ext,
                                VkImage panel_img, VkFormat panel_fmt, uint32_t panel_w, uint32_t panel_h,
                                int32_t x, int32_t y, int32_t bw, int32_t bh, int slot_idx) {
    if (g_pb.failed || !dev || !cb || !dst_img || !panel_img || bw <= 0 || bh <= 0) return false;
    if (slot_idx < 0 || slot_idx > 1) return false;
    if (!ensure_pipeline(dev, sc_fmt)) return false;

    PanelSlot &slot = g_pb.slots[slot_idx];
    if (slot.img != panel_img || slot.fmt != panel_fmt || slot.w != panel_w || slot.h != panel_h) {
        if (slot.view) {
            p_vkDeviceWaitIdle(dev);
            p_vkDestroyImageView(dev, slot.view, nullptr);
            slot.view = VK_NULL_HANDLE;
        }
        VkImageViewCreateInfo ivci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        ivci.image = panel_img;
        ivci.viewType = VK_IMAGE_VIEW_TYPE_2D;
        ivci.format = panel_fmt;
        ivci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        if (p_vkCreateImageView(dev, &ivci, nullptr, &slot.view) != VK_SUCCESS) return false;
        slot.img = panel_img;
        slot.fmt = panel_fmt;
        slot.w = panel_w;
        slot.h = panel_h;

        VkDescriptorImageInfo di{g_pb.sampler, slot.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkWriteDescriptorSet w{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, slot.dset, 0, 0, 1,
                               VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &di, nullptr, nullptr};
        p_vkUpdateDescriptorSets(dev, 1, &w, 0, nullptr);
    }

    VkFramebuffer fb = find_or_make_fb(dst_img, sc_fmt, sc_ext);
    if (!fb) return false;

    /* Transition panel_img -> SHADER_READ_ONLY_OPTIMAL and dst_img (PRESENT_SRC_KHR) -> COLOR_ATTACHMENT_OPTIMAL */
    VkImageMemoryBarrier bars[2]{};
    bars[0].sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    bars[0].srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT | VK_ACCESS_SHADER_READ_BIT;
    bars[0].dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
    bars[0].oldLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    bars[0].newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    bars[0].srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    bars[0].dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    bars[0].image = panel_img;
    bars[0].subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};

    bars[1].sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    bars[1].srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT | VK_ACCESS_TRANSFER_WRITE_BIT;
    bars[1].dstAccessMask = VK_ACCESS_COLOR_ATTACHMENT_READ_BIT | VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;
    bars[1].oldLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
    bars[1].newLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
    bars[1].srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    bars[1].dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    bars[1].image = dst_img;
    bars[1].subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};

    p_vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_GRAPHICS_BIT,
                           0, 0, nullptr, 0, nullptr, 2, bars);

    VkRenderPassBeginInfo rpbi{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
    rpbi.renderPass = g_pb.rp;
    rpbi.framebuffer = fb;
    rpbi.renderArea = {{0, 0}, sc_ext};
    p_vkCmdBeginRenderPass(cb, &rpbi, VK_SUBPASS_CONTENTS_INLINE);

    p_vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_pb.pipe);
    p_vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_pb.pl, 0, 1, &slot.dset, 0, nullptr);
    VkViewport vp{static_cast<float>(x), static_cast<float>(y), static_cast<float>(bw), static_cast<float>(bh), 0.0f, 1.0f};
    VkRect2D sc{{x < 0 ? 0 : x, y < 0 ? 0 : y}, {static_cast<uint32_t>(bw), static_cast<uint32_t>(bh)}};
    p_vkCmdSetViewport(cb, 0, 1, &vp);
    p_vkCmdSetScissor(cb, 0, 1, &sc);
    p_vkCmdDraw(cb, 3, 1, 0, 0);

    p_vkCmdEndRenderPass(cb);

    /* Restore panel_img layout to TRANSFER_SRC_OPTIMAL so nvn_vk's GpuImage::layout stays in sync */
    VkImageMemoryBarrier restore{};
    restore.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    restore.srcAccessMask = VK_ACCESS_SHADER_READ_BIT;
    restore.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT | VK_ACCESS_TRANSFER_READ_BIT;
    restore.oldLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    restore.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    restore.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    restore.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    restore.image = panel_img;
    restore.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    p_vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                           0, 0, nullptr, 0, nullptr, 1, &restore);
    return true;
}

void ps5_panel_release_slot(int slot_idx) {
    if (!g_pb.dev || slot_idx < 0 || slot_idx > 1) return;
    PanelSlot &slot = g_pb.slots[slot_idx];
    if (slot.view) {
        p_vkDeviceWaitIdle(g_pb.dev);
        p_vkDestroyImageView(g_pb.dev, slot.view, nullptr);
        slot.view = VK_NULL_HANDLE;
    }
    slot.img = VK_NULL_HANDLE;
    slot.fmt = VK_FORMAT_UNDEFINED;
    slot.w = 0;
    slot.h = 0;
}

bool ps5_panel_alpha_blend(VkDevice dev, VkCommandBuffer cb, VkImage dst_img, VkFormat sc_fmt, VkExtent2D sc_ext,
                           VkImage panel_img, VkFormat panel_fmt, uint32_t panel_w, uint32_t panel_h,
                           int32_t x, int32_t y, int32_t bw, int32_t bh) {
    return ps5_panel_alpha_blend_slot(dev, cb, dst_img, sc_fmt, sc_ext,
                                      panel_img, panel_fmt, panel_w, panel_h, x, y, bw, bh, 0);
}

}  // namespace nx::nvn
