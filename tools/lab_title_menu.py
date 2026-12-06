"""Keep interactive title screens accessible in the single-screen layout."""

from coherent_pica_fast import once


def title_menu_header(source):
    source = once(source, 'namespace pica {', 'namespace sm3dl { enum class TitlePanel; }\n\nnamespace pica {')
    return once(source, 'SceneInfo scene_info();', '''SceneInfo scene_info();
sm3dl::TitlePanel title_panel();
std::string title_menu_texture_report();''')


def title_menu_pica(source):
    source = once(source, '#include "course_touch.h"',
                  '#include "course_touch.h"\n#include "title_menu.h"\n#include "hd_texture_pack.h"')
    source = once(source, 'void count_draw(bool is_3d) {', '''#include "title_menu_scan.inc"

void count_draw(bool is_3d) {
    // Both LCDs share the 400-column render target in this game. The
    // viewport, unlike the framebuffer size, identifies the lower pass.
    if (!is_3d && f24(regs[VIEWPORT_HEIGHT]) == 160 && f24(regs[VIEWPORT_WIDTH]) == 120)
        title_menu_scan.observe();''')
    source = once(source, '        course_touch_scan.publish();', '        course_touch_scan.publish();\n        title_menu_scan.publish();')
    return once(source, 'SceneInfo scene_info() {', '''sm3dl::TitlePanel title_panel() {
    const auto panel = title_menu_scan.panel.load(std::memory_order_relaxed);
    if (panel == sm3dl::TitlePanel::None && !gpu::active() &&
        course_touch_scan.native_pause.load(std::memory_order_relaxed)) return sm3dl::TitlePanel::NativePause;
    return panel;
}

std::string title_menu_texture_report() {
    std::lock_guard lk(scene_lock);
    return title_menu_scan.report;
}

SceneInfo scene_info() {''')


def title_menu_gpu(source):
    source = once(source, '#include "course_hud.h"', '#include "course_hud.h"\n#include "title_menu.h"')
    source = once(source, '    bool pause_sprite = false, hide_pause_title = false;',
                  '    bool pause_sprite = false, hide_pause_title = false, title_sprite = false;')
    source = once(source, '#include "course_hud_gpu.inc"',
                  '#include "course_hud_gpu.inc"\n#include "title_prompt_gpu.inc"')
    source = once(source, '        cur.pause_sprite = false;',
                  '        cur.pause_sprite = false;\n        cur.title_sprite = title_prompt_sprite(cur);')
    source = once(source, '    if (vbuf) draw_course_pause(cmd, vbuf);',
                  '    if (vbuf) draw_course_pause(cmd, vbuf);\n    if (vbuf) draw_title_prompt(cmd, vbuf, ibuf);')
    source = once(source, '    if (land_bottom) publish_course_hud();',
                  '    if (land_bottom) {\n        publish_course_hud();\n        publish_title_prompt();\n    }')
    return once(source, 'void enable_course_hud(bool enabled, bool centered_pause) {', '''void enable_title_prompt(bool enabled) {
    title_prompt_enabled.store(enabled, std::memory_order_relaxed);
}

SDL_GPUTexture *title_prompt_frame() {
    return title_prompt_latest.load(std::memory_order_acquire);
}

void enable_course_hud(bool enabled, bool centered_pause) {''')


def title_menu_frontend(source):
    source = once(source, '#include "course_pause_menu.h"', '#include "course_pause_menu.h"\n#include "title_menu.h"')
    source = once(source, '    void tick(int frame, SDL_Renderer *renderer) {',
                  '    template<class Layout>\n    void tick(int frame, SDL_Renderer *renderer, const Layout &layout) {')
    source = once(source, 'if (control) control.tick(top_frames, renderer);',
                  'if (control) control.tick(top_frames, renderer, layout);')
    source = once(source, '            } else if (w == "wait" &&', '''            } else if (w == "tap-layout" && std::sscanf(line.c_str(), "%*s %d %d %d", &a, &b, &c) == 3) {
                float tx, ty;
                if (layout.touch_at(float(a), float(b), tx, ty)) {
                    std::lock_guard lk(lock);
                    held = {}, held.touching = true, held.touch_x = uint16_t(tx), held.touch_y = uint16_t(ty);
                    until = frame + c;
                    LOG("control: tap-layout %d,%d -> %u,%u", a, b, unsigned(held.touch_x), unsigned(held.touch_y));
                } else LOG("control: tap-layout missed %d,%d", a, b);
            } else if (w == "wait" &&''')
    source = once(source, '    Context context = CTX_OTHER;',
                  '    Context context = CTX_OTHER;\n    sm3dl::TitlePanel title_menu = sm3dl::TitlePanel::None;')
    source = once(source, '        shown[big] = true, shown[small] = s.picture_in_picture;', '''        shown[big] = true, shown[small] = s.picture_in_picture;
        if (s.widescreen_layout() && !s.picture_in_picture && title_menu != sm3dl::TitlePanel::None) {
            const auto panel = sm3dl::title_panel_placement(title_menu, w, h);
            src[1] = {panel.source.x, panel.source.y, panel.source.w, panel.source.h};
            rect[1] = {panel.dest.x, panel.dest.y, panel.dest.w, panel.dest.h};
            shown[1] = true;
            first = 0;
            return;
        }''')
    source = once(source, '        Input in;\n        in.buttons = keyboard_buttons', '''        const auto title = s.widescreen_layout() && !s.picture_in_picture
            ? pica::title_panel() : sm3dl::TitlePanel::None;
        if (layout.title_menu != title) {
            layout.title_menu = title;
            layout.update(); // same window canvas: no resize or settings write
        }

        Input in;
        in.buttons = keyboard_buttons''')
    source = once(source, '            if (pause_menu.panel != pica::gpu::CoursePause::None &&',
                  '            if (layout.title_menu == sm3dl::TitlePanel::None &&\n'
                  '                    pause_menu.panel != pica::gpu::CoursePause::None &&')
    source = once(source, '        const auto pause = shown_gpu[0] && s.widescreen_layout() && !s.picture_in_picture',
                  '        const auto pause = layout.title_menu == sm3dl::TitlePanel::None &&\n'
                  '                           shown_gpu[0] && s.widescreen_layout() && !s.picture_in_picture')
    source = once(source, '        pica::gpu::enable_course_hud(s.widescreen_layout(),',
                  '        pica::gpu::enable_title_prompt(s.widescreen_layout() && !s.picture_in_picture);\n'
                  '        pica::gpu::enable_course_hud(s.widescreen_layout(),')
    source = once(source, '            if (!layout.shown[i]) continue;\n            SDL_Texture *t', '''            if (!layout.shown[i]) continue;
            if (i == 1 && layout.title_menu == sm3dl::TitlePanel::Prompt && pica::gpu::active()) {
                using namespace pica::gpu;
                auto *frame = title_prompt_frame();
                auto *prompt = frame ? gpu_texture(frame, SCREEN_HEIGHT * TITLE_PROMPT_SCALE,
                                                    BOTTOM_WIDTH * TITLE_PROMPT_SCALE) : nullptr;
                if (prompt) {
                    const auto &src = layout.src[1], &dest = layout.rect[1];
                    const float k = TITLE_PROMPT_SCALE;
                    const SDL_FRect crop{(SCREEN_HEIGHT - src.y - src.h) * k, src.x * k, src.h * k, src.w * k};
                    const SDL_FRect rotated{dest.x + (dest.w - dest.h) / 2, dest.y + (dest.h - dest.w) / 2,
                                            dest.h, dest.w};
                    SDL_SetTextureBlendMode(prompt, SDL_BLENDMODE_BLEND_PREMULTIPLIED);
                    SDL_SetTextureScaleMode(prompt, SDL_SCALEMODE_LINEAR);
                    SDL_RenderTextureRotated(renderer, prompt, &crop, &rotated, -90, nullptr, SDL_FLIP_NONE);
                }
                continue; // never draw the opaque lower LCD behind the prompt
            }
            SDL_Texture *t''')
    source = once(source, '            if (i == 0 && shown_gpu[0] && s.widescreen_layout() && !s.picture_in_picture) {',
                  '            if (i == 0 && layout.title_menu == sm3dl::TitlePanel::None &&\n'
                  '                shown_gpu[0] && s.widescreen_layout() && !s.picture_in_picture) {')
    source = once(source, '        fatal("F9 did not select the upper screen on its own");', '''        fatal("F9 did not select the upper screen on its own");
    for (const auto panel : {sm3dl::TitlePanel::Prompt, sm3dl::TitlePanel::Menu, sm3dl::TitlePanel::NativePause}) {
        selected.title_menu = panel;
        selected.update();
        const auto &dst = selected.rect[1];
        const auto &src = selected.src[1];
        float menu_x, menu_y;
        if (!selected.shown[1] || selected.first != 0 || selected.h != SCREEN_HEIGHT ||
            std::fabs(dst.w / src.w - dst.h / src.h) > 0.001f ||
            !selected.touch_at(dst.x + dst.w / 2, dst.y + dst.h * .8f, menu_x, menu_y) ||
            std::fabs(menu_x - 160.0f) > .001f || std::fabs(menu_y - (src.y + src.h * .8f)) > .001f ||
            selected.touch_at(dst.x - 1, dst.y + dst.h / 2, menu_x, menu_y))
            fatal("Title menu draw and touch coordinates must share the same geometry");
    }
    selected.title_menu = sm3dl::TitlePanel::None;
    selected.update();''')
    return once(source, '            } else if (w == "shot" &&', '''            } else if (w == "scene" && std::sscanf(line.c_str(), "%*s %63s", arg) == 1) {
                const auto scene = pica::scene_info();
                const auto report = pica::title_menu_texture_report();
                LOG("control: scene %s %d/%d/%d panel=%d layout=%d %s", arg, scene.top_draws, scene.top_3d_draws,
                    scene.bottom_draws, int(pica::title_panel()), int(layout.title_menu), report.c_str());
            } else if (w == "shot" &&''')
