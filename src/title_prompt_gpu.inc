// The native title prompt is drawn as transparent sprites over a separate
// checkerboard. Replay the sprites, not the opaque final LCD image.
namespace {

std::atomic<bool> title_prompt_enabled{false};
std::atomic<SDL_GPUTexture *> title_prompt_latest{nullptr};
SDL_GPUTexture *title_prompt_targets[3]{};
int title_prompt_slot = 0;
bool title_prompt_drawn = false;
bool title_prompt_queued = false;

bool title_prompt_sprite(const DrawRec &d) {
    if (!title_prompt_enabled.load(std::memory_order_relaxed) ||
        d.viewport.h != frontend::BOTTOM_WIDTH * d.color->scale ||
        d.viewport.w != frontend::SCREEN_HEIGHT * d.color->scale ||
        d.count < 3 || d.count > 120 || regs[BLEND_FUNC] != 0x76760000 || !(regs[TEX_CONFIG] & 1) ||
        pica::title_panel() != sm3dl::TitlePanel::Prompt)
        return false;
    sm3dl::CourseHudBounds bounds;
    for (uint32_t i = d.first; i < d.first + d.count; ++i) {
        const auto &p = vertices[i].pos;
        if (!(p[3] > 0)) return false;
        bounds.add(p[0], p[1], p[3]);
    }
    // The prompt uses large glyphs in its own row. The small Move/Jump
    // labels can occupy the same row under the native checkerboard.
    static const bool trace = std::getenv("SM3DL_LAB_TITLE_SPRITES") != nullptr;
    const bool selected = bounds.top >= 91 && bounds.bottom <= 149 &&
                          bounds.left < bounds.right && bounds.bottom - bounds.top >= 27;
    static unsigned logged = 0;
    if (trace && logged++ < 60)
        LOG("title sprite %s: %ux%u, n=%u/%u, rect %.1f,%.1f - %.1f,%.1f", selected ? "yes" : "no",
            regs[TEX0_DIM] >> 16, regs[TEX0_DIM] & 0xffff, d.count, d.index_count,
            bounds.left, bounds.top, bounds.right, bounds.bottom);
    if (selected) title_prompt_queued = true;
    return selected;
}

void draw_title_prompt(SDL_GPUCommandBuffer *cmd, SDL_GPUBuffer *vbuf, SDL_GPUBuffer *ibuf) {
    if (!title_prompt_queued) return;
    title_prompt_queued = false;
    if (std::none_of(batch.begin(), batch.end(), [](const DrawRec &draw) { return draw.title_sprite; })) return;
    auto *&target = title_prompt_targets[title_prompt_slot];
    if (!target) target = make_texture(frontend::SCREEN_HEIGHT * TITLE_PROMPT_SCALE,
                                       frontend::BOTTOM_WIDTH * TITLE_PROMPT_SCALE,
                                       SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM,
                                       SDL_GPU_TEXTUREUSAGE_COLOR_TARGET | SDL_GPU_TEXTUREUSAGE_SAMPLER);
    if (!target) return;
    auto *pass = begin_course_overlay(cmd, vbuf, target, title_prompt_drawn);
    if (ibuf) {
        const SDL_GPUBufferBinding ib{ibuf, 0};
        SDL_BindGPUIndexBuffer(pass, &ib, SDL_GPU_INDEXELEMENTSIZE_16BIT);
    }
    for (const auto &draw : batch) {
        if (!draw.title_sprite) continue;
        if (!draw.index_count) {
            draw_course_sprite(pass, cmd, draw, draw.first);
        } else {
            const SDL_GPUTextureSamplerBinding tex[4] = {
                {draw.tex[0], draw.samp[0]}, {draw.tex[1], draw.samp[1]}, {draw.tex[2], draw.samp[2]},
                {draw.light_table ? draw.light_table : lut_tex, nearest_clamp}};
            SDL_BindGPUFragmentSamplers(pass, 0, tex, 4);
            SDL_PushGPUVertexUniformData(cmd, 0, draw.depth_map, sizeof draw.depth_map);
            SDL_PushGPUFragmentUniformData(cmd, 0, &draw.fu, sizeof draw.fu);
            SDL_DrawGPUIndexedPrimitives(pass, draw.index_count, 1, draw.index_first, int32_t(draw.first), 0);
        }
    }
    SDL_EndGPURenderPass(pass);
    title_prompt_drawn = true;
}

void publish_title_prompt() {
    title_prompt_latest.store(title_prompt_drawn ? title_prompt_targets[title_prompt_slot] : nullptr,
                              std::memory_order_release);
    if (title_prompt_drawn) title_prompt_slot = (title_prompt_slot + 1) % 3;
    title_prompt_drawn = false;
    title_prompt_queued = false;
}

} // namespace
