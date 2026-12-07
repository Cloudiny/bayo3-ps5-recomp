/*
 * bayo3-ps5-recomp — PS5 VK_KHR_display WSI bridge for Bayonetta 3 NVN->Vulkan runtime.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <vector>

#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>

#include "port_plat_ps5.h"

extern "C" PFN_vkVoidFunction vk_icdGetInstanceProcAddr(VkInstance instance, const char *pName);

namespace nx::plat {

namespace {

uint32_t g_display_w = 1920;
uint32_t g_display_h = 1080;
uint32_t g_display_hz = 60;

uint32_t round_mhz_to_hz(uint32_t rate_mhz) {
    /* Golden Rule §13.A.2: round mHz so 59940 -> 60 and 119880 -> 120 */
    return (rate_mhz + 500u) / 1000u;
}

}  // namespace

void ps5_wsi_get_extent(uint32_t &w, uint32_t &h) {
    w = g_display_w;
    h = g_display_h;
}

uint32_t ps5_wsi_get_refresh_hz() {
    return g_display_hz;
}

void *vulkan_get_instance_proc_addr() {
    return reinterpret_cast<void *>(&vk_icdGetInstanceProcAddr);
}

const char *vulkan_surface_extension() {
    return VK_KHR_DISPLAY_EXTENSION_NAME;
}

int vulkan_create_surface(void *instance_ptr, void * /*native_window*/, uint64_t *surface_out, void *gipa_ptr) {
    if (!instance_ptr || !surface_out) {
        return static_cast<int>(VK_ERROR_INITIALIZATION_FAILED);
    }
    auto instance = reinterpret_cast<VkInstance>(instance_ptr);
    auto gipa = gipa_ptr ? reinterpret_cast<PFN_vkGetInstanceProcAddr>(gipa_ptr)
                         : &vk_icdGetInstanceProcAddr;

    auto pfn_enum_pd = reinterpret_cast<PFN_vkEnumeratePhysicalDevices>(
        gipa(instance, "vkEnumeratePhysicalDevices"));
    auto pfn_get_displays = reinterpret_cast<PFN_vkGetPhysicalDeviceDisplayPropertiesKHR>(
        gipa(instance, "vkGetPhysicalDeviceDisplayPropertiesKHR"));
    auto pfn_get_modes = reinterpret_cast<PFN_vkGetDisplayModePropertiesKHR>(
        gipa(instance, "vkGetDisplayModePropertiesKHR"));
    auto pfn_get_planes = reinterpret_cast<PFN_vkGetPhysicalDeviceDisplayPlanePropertiesKHR>(
        gipa(instance, "vkGetPhysicalDeviceDisplayPlanePropertiesKHR"));
    auto pfn_create_surface = reinterpret_cast<PFN_vkCreateDisplayPlaneSurfaceKHR>(
        gipa(instance, "vkCreateDisplayPlaneSurfaceKHR"));

    if (!pfn_enum_pd || !pfn_get_displays || !pfn_get_modes || !pfn_get_planes || !pfn_create_surface) {
        return static_cast<int>(VK_ERROR_EXTENSION_NOT_PRESENT);
    }

    uint32_t pd_count = 0;
    VkResult vr = pfn_enum_pd(instance, &pd_count, nullptr);
    if (vr != VK_SUCCESS || pd_count == 0) {
        return static_cast<int>(VK_ERROR_INITIALIZATION_FAILED);
    }
    std::vector<VkPhysicalDevice> pds(pd_count);
    vr = pfn_enum_pd(instance, &pd_count, pds.data());
    if (vr != VK_SUCCESS) {
        return static_cast<int>(vr);
    }
    VkPhysicalDevice pd = pds[0];

    uint32_t disp_count = 0;
    vr = pfn_get_displays(pd, &disp_count, nullptr);
    if (vr != VK_SUCCESS || disp_count == 0) {
        return static_cast<int>(VK_ERROR_INITIALIZATION_FAILED);
    }
    std::vector<VkDisplayPropertiesKHR> disps(disp_count);
    pfn_get_displays(pd, &disp_count, disps.data());
    VkDisplayKHR display = disps[0].display;

    uint32_t mode_count = 0;
    vr = pfn_get_modes(pd, display, &mode_count, nullptr);
    if (vr != VK_SUCCESS || mode_count == 0) {
        return static_cast<int>(VK_ERROR_INITIALIZATION_FAILED);
    }
    std::vector<VkDisplayModePropertiesKHR> modes(mode_count);
    pfn_get_modes(pd, display, &mode_count, modes.data());

    /* Prefer 119.88/120 Hz if requested via BAYO3_120HZ=1, else 1440p/4K/1080p 60 Hz */
    const char *env_120 = std::getenv("BAYO3_120HZ");
    const bool want_120 = env_120 && env_120[0] == '1';
    const char *env_res = std::getenv("BAYO3_DISPLAY_HEIGHT");
    const uint32_t want_h = (env_res && std::atoi(env_res) >= 720) ? static_cast<uint32_t>(std::atoi(env_res)) : 1440u;

    const VkDisplayModePropertiesKHR *best = &modes[0];
    int best_score = -1;
    for (const auto &m : modes) {
        const uint32_t hz = round_mhz_to_hz(m.parameters.refreshRate);
        const uint32_t mh = m.parameters.visibleRegion.height;
        int score = 0;
        if (want_h == 2160u) {
            if (mh == 2160u) score += 100;
            else if (mh == 1440u) score += 80;
            else if (mh == 1080u) score += 60;
        } else if (want_h == 1440u) {
            if (mh == 1440u) score += 100;
            else if (mh == 2160u) score += 80;
            else if (mh == 1080u) score += 60;
        } else if (want_h == 1080u) {
            if (mh == 1080u) score += 100;
            else if (mh == 2160u) score += 80;
            else if (mh == 1440u) score += 40;
        } else {
            if (mh == want_h) score += 100;
            else if (mh == 1080u) score += 60;
        }
        if (want_120 && hz >= 119u) score += 50;
        else if (!want_120 && hz >= 59u && hz <= 61u) score += 50;
        else if (hz >= 59u) score += 20;
        if (score > best_score) {
            best_score = score;
            best = &m;
        }
    }

    uint32_t plane_count = 0;
    pfn_get_planes(pd, &plane_count, nullptr);
    uint32_t plane_idx = 0;
    uint32_t plane_stack = 0;
    if (plane_count > 0) {
        std::vector<VkDisplayPlanePropertiesKHR> planes(plane_count);
        pfn_get_planes(pd, &plane_count, planes.data());
        for (uint32_t i = 0; i < plane_count; ++i) {
            if (planes[i].currentDisplay == VK_NULL_HANDLE || planes[i].currentDisplay == display) {
                plane_idx = i;
                plane_stack = planes[i].currentStackIndex;
                break;
            }
        }
    }

    VkDisplaySurfaceCreateInfoKHR ci{};
    ci.sType = VK_STRUCTURE_TYPE_DISPLAY_SURFACE_CREATE_INFO_KHR;
    ci.displayMode = best->displayMode;
    ci.planeIndex = plane_idx;
    ci.planeStackIndex = plane_stack;
    ci.transform = VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    ci.globalAlpha = 1.0f;
    ci.alphaMode = VK_DISPLAY_PLANE_ALPHA_OPAQUE_BIT_KHR;
    ci.imageExtent = best->parameters.visibleRegion;

    VkSurfaceKHR surf = VK_NULL_HANDLE;
    vr = pfn_create_surface(instance, &ci, nullptr, &surf);
    if (vr == VK_SUCCESS) {
        g_display_w = best->parameters.visibleRegion.width;
        g_display_h = best->parameters.visibleRegion.height;
        g_display_hz = round_mhz_to_hz(best->parameters.refreshRate);
        *surface_out = reinterpret_cast<uint64_t>(surf);
    }
    return static_cast<int>(vr);
}

}  // namespace nx::plat
