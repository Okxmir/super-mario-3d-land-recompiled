#pragma once

#include <array>
#include <cstdint>

struct SDL_GPUTexture;

namespace pica::gpu {
inline constexpr int TITLE_PROMPT_SCALE = 2;
void enable_title_prompt(bool enabled);
SDL_GPUTexture *title_prompt_frame();
}

namespace sm3dl {
enum class TitlePanel { None, Prompt, Menu, NativePause };

struct TitleRect { float x, y, w, h; };
struct TitlePlacement { TitleRect source, dest; };

constexpr TitlePlacement title_panel_placement(TitlePanel panel, float width, float height) {
    if (panel == TitlePanel::NativePause) {
        // A software backend has no translucent GPU sprite pass. Show the
        // native lower LCD instead, so all buttons and touch hitboxes survive.
        return {{0, 0, 320, 240}, {(width - 256) / 2, (height - 192) / 2, 256, 192}};
    }
    if (panel == TitlePanel::Menu)
        return {{0, 0, 320, 240}, {(width - 320) / 2, 0, 320, height}};
    // Native window around the localized prompt. Keep it clear of the logo
    // and copyright. Vulkan replays only the sprites into this window.
    return {{0, 96, 320, 48}, {10, 8, 192, 28.8f}};
}

struct TitleMenuTexture { uint32_t dimensions; uint64_t signature; unsigned tag; };
inline constexpr unsigned title_backdrop = 1, title_controls = 2, file_buttons = 4, file_footer = 8;

// Match independent, non-text elements of each native panel. The localized
// prompt and file labels themselves use different texture atlases by language.
inline constexpr std::array title_menu_textures{
    TitleMenuTexture{(64u << 16) | 64u, 0xb5af6497658ca2feull, title_backdrop},
    TitleMenuTexture{(32u << 16) | 64u, 0x88d0de48ff75302full, title_controls},
    TitleMenuTexture{(16u << 16) | 64u, 0xe1b1be737630f4d5ull, file_buttons},
    TitleMenuTexture{(16u << 16) | 64u, 0xbac3e7d5d8969b91ull, file_buttons},
    TitleMenuTexture{(8u << 16) | 32u, 0xbb125597c42264aaull, file_footer},
};

constexpr TitlePanel title_panel_from_tags(unsigned tags) {
    if ((tags & (file_buttons | file_footer)) == (file_buttons | file_footer)) return TitlePanel::Menu;
    if ((tags & (title_backdrop | title_controls)) == (title_backdrop | title_controls)) return TitlePanel::Prompt;
    return TitlePanel::None;
}
} // namespace sm3dl
