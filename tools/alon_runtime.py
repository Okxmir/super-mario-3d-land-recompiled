"""Use the upstream ARM render phases in the native port."""

import argparse
from pathlib import Path

from coherent_pica_fast import coherent_pica_fast
from coherent_timer import coherent_timer
from lab_widescreen import direct_widescreen_lists
from lab_geometry import dense_indices, geometry_jobs
from lab_indexed_gpu import indexed_gpu, indexed_header, indexed_pica
from lab_lut import lut_gpu, lut_header, lut_pica
from lab_vertex_pairs import paired_vertices
from lab_overlap import overlap_gpu, overlap_gpu_header, overlap_pica
from native_surface_scanout import native_surface_scanout
from lab_lut_versions import lut_versions
from lab_title_menu import title_menu_frontend, title_menu_gpu, title_menu_header, title_menu_pica
from display_options import frontend_options, settings_options, settings_fields, texture_options
from prepare_runtime import edit, prepare
from reserve_runtime import reserve_frontend, reserve_pica


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f'Expected one rendering anchor: {old.splitlines()[0]}')
    return source.replace(old, new, 1)


def faster_scanout_draws(source):
    # In widescreen, perspective triangles never need a HUD bounding box.
    # Leave the orthographic classification and the stencil/culling path alone.
    source = replace_once(source, '''        bool perspective = false;
        float lo = 1e9f, hi = -1e9f, xlo = 1e9f, xhi = -1e9f;
        for (auto *x : v) {
            float w = x->a[POS + 3];
            perspective |= std::fabs(w - 1.0f) > 1e-4f;
            lo = std::min(lo, x->a[POS + 1] / w), hi = std::max(hi, x->a[POS + 1] / w);
            xlo = std::min(xlo, x->a[POS] / w), xhi = std::max(xhi, x->a[POS] / w);
        }
        // only full-screen layers (backgrounds, fades, tints) and bars across the whole width (a
        // banner, a menu's title bar: see side_of) stretch; other HUD keeps its size
        bool full_screen = draw_fills_screen || (!perspective && draw_geom.valid && draw_geom.full_width) ||
                           (!perspective && lo <= -0.99f && hi >= 0.99f && xlo <= -0.99f && xhi >= 0.99f);''', '''        const bool perspective = std::fabs(v0.a[POS + 3] - 1.0f) > 1e-4f ||
                                 std::fabs(v1.a[POS + 3] - 1.0f) > 1e-4f ||
                                 std::fabs(v2.a[POS + 3] - 1.0f) > 1e-4f;
        bool full_screen = draw_fills_screen;
        if (!full_screen && !perspective) {
            full_screen = draw_geom.valid && draw_geom.full_width;
            if (!full_screen) {
                float lo = 1e9f, hi = -1e9f, xlo = 1e9f, xhi = -1e9f;
                for (const auto *x : v) {
                    const float yy = x->a[POS + 1] / x->a[POS + 3], xx = x->a[POS] / x->a[POS + 3];
                    lo = std::min(lo, yy), hi = std::max(hi, yy);
                    xlo = std::min(xlo, xx), xhi = std::max(xhi, xx);
                }
                full_screen = lo <= -0.99f && hi >= 0.99f && xlo <= -0.99f && xhi >= 0.99f;
            }
        }''')
    return source


def faster_texture_checks(source):
    # These fingerprints are internal. Preserve old on-disk mod/dump names.
    source = replace_once(source, 'return g ? hash_bytes(g, s.bytes()) : 0;',
        'return g ? sm3dl::texture_hash(reinterpret_cast<const char *>(g), s.bytes()) : 0;')
    source = replace_once(source, '    uint32_t changes = 0; // times its contents changed: text the game draws into it, not art',
        '''    uint32_t changes = 0; // times its contents changed: text the game draws into it, not art
    uint64_t mod_hash = 0; // legacy key for local texture mods and dumps''')
    source = replace_once(source, '''    if (fresh) known->second = hash_bytes(t.data, t.bytes);
    uint64_t h = known->second;''', '''    if (fresh) known->second = sm3dl::texture_hash(reinterpret_cast<const char *>(t.data), t.bytes);
    const uint64_t fingerprint = known->second;''')
    source = replace_once(source, 'it->second.hash == h) {', 'it->second.hash == fingerprint) {')
    source = replace_once(source, '    int64_t t0 = now_ns();\n    sm3dl::PackTexture pack;',
        '''    int64_t t0 = now_ns();
    const uint64_t h = hash_bytes(t.data, t.bytes);
    sm3dl::PackTexture pack;''')
    source = replace_once(source, 'levels), h, use_clock, w, th})', 'levels), fingerprint, use_clock, w, th})')
    source = replace_once(source, '    it->second.hash = h;', '    it->second.hash = fingerprint;\n    it->second.mod_hash = h;')
    return replace_once(source, 'if (c.hash == h) c.hash = 0;', 'if (c.mod_hash == h) c.hash = 0;')


def alon_loader(source):
    changes = {
        '#include "loader.h"': '#include "loader.h"\n#include "display_options.h"',
        '} // namespace\n\nGameImage load_game()':
            '#include "alon_eur_payload.inc"\n} // namespace\n\nGameImage load_game()',
        '    g.bss_size = u32(exheader, 0x3C);': '    g.bss_size = sm3dl::boot_fps() == 60 ? 0x7e684 : u32(exheader, 0x3C);',
        '    LOG("loaded %s:':
            '    if (sm3dl::boot_fps() == 60) {\n'
            '        mem::commit(0x00473000, mem::PAGE); // relocated glove helper\n'
            '        install_alon_eur_patch();\n'
            '        LOG("timing: Alon ARM 0.2-preview relocated for EUR; renderer uses native guest frames");\n'
            '    } else {\n'
            '        LOG("timing: original ARM render path (30 FPS)");\n'
            '    }\n'
            '    LOG("loaded %s:',
    }
    for old, new in changes.items():
        if source.count(old) != 1:
            raise ValueError(f'Unexpected loader anchor: {old}')
        source = source.replace(old, new)
    return source


def alon_gsp(source):
    source = '#include "display_options.h"\n' + source
    source = source.replace('            remember(left_eye, info[1]);',
        '            remember(left_eye, info[1]);\n            pica::gpu::remember_alon_top_buffer(info[1]);', 1)
    source = source.replace('            frames_rendered = top_updates = interpolated_slots = 0;',
        '''            if (sm3dl::boot_fps() == 60 && std::getenv("SM3DL_ALON_TRACE")) {
                static uint32_t last_dispatch = 0, last_updates = 0;
                const auto dispatch = mem::read32(0x00432008), updates = mem::read32(0x00432040);
                LOG("alon: %.1f dispatch/s, %.1f simulation updates/s", (dispatch - last_dispatch) / seconds,
                    (updates - last_updates) / seconds);
                last_dispatch = dispatch;
                last_updates = updates;
            }
            frames_rendered = top_updates = interpolated_slots = 0;''', 1)
    return alon_frame_samples(source)


def alon_native_scanout(source):
    # Keep both ARM-rendered phases when they arrive in the same VBlank
    # interval, without synthesizing an image or delaying the guest IRQs.
    source = '#include "display_options.h"\n' + source
    source = source.replace('} top_queue; // under lcd_lock', '''} top_queue; // under lcd_lock
std::array<uint32_t, 3> native_lcd_addresses{}; // previous top-left selections, under lcd_lock
uint32_t native_render_id = 0;
uint64_t native_pushes = 0, native_drops = 0, native_pops = 0, native_empty = 0;''', 1)
    source = replace_once(source, 'void advance_top_queue() {', 'void advance_top_queue(bool native_frame = false) {')
    source = replace_once(source, '        q.priming = true;\n        return;', '''        if (native_frame) ++native_empty;
        // A late native image only costs this tick. Requiring two more images
        // after a single miss inserts another hitch, even when rendering has recovered.
        if (!native_frame) q.priming = true;
        return;''')
    source = replace_once(source, '    while (q.ready.size() > q.depth) q.ready.pop_front(), interp_stats.dropped++; // fell behind',
        '''    // Native ARM phases sometimes complete two at once. Keep the small
    // extra headroom instead of discarding a valid phase that the next
    // VBlank may need. The older synthetic path keeps its original cap.
    const size_t limit = q.depth + (native_frame ? 1u : 0u);
    while (q.ready.size() > limit) {
        q.ready.pop_front(); ++interp_stats.dropped;
        if (native_frame) ++native_drops;
    }
    if (native_frame) ++native_pops;''')
    source = source.replace('    bool queue = top && interp_on;', '''    static const bool baseline = std::getenv("SM3DL_ALON_BASE_RENDER") != nullptr;
    const uint32_t stamp = sm3dl::boot_fps() == 60 && !baseline && top && land_top && mem::is_committed(0x00432008u) ?
        mem::read32(0x00432008u) : 0;
    const bool native = out && stamp && stamp != native_render_id &&
        std::find(native_lcd_addresses.begin(), native_lcd_addresses.end(), out) != native_lcd_addresses.end();
    bool queue = native || (top && interp_on);''', 1)
    source = source.replace('    bool mid = queue && interp_this', '    bool mid = !native && queue && interp_this', 1)
    source = source.replace('        qslot = q.next, q.next = (q.next + 1) % 8;', '''        qslot = q.next, q.next = (q.next + 1) % 8;
        if (native && !q.tex[qslot]) q.reset(), queue = false;''', 1)
    source = source.replace('    if (queue) {\n        if (mid) interp_stats.mids++;', '''    if (queue && native) {
        // Two frames of headroom absorb alternating late/early native
        // phases without changing guest timing. At most four pending images.
        q.depth = 3;
        if (q.last_push + 4 < vblanks.load()) q.reset();
        while (q.ready.size() >= 4) q.ready.pop_front(), ++native_drops;
        q.ready.push_back(qslot);
        ++native_pushes;
        native_render_id = stamp;
        q.last_push = vblanks.load();
        q.addr = out;
    } else if (queue) {
        if (mid) interp_stats.mids++;''', 1)
    source = source.replace('    advance_top_queue();\n    SDL_UnlockMutex(lcd_lock);', '''    static const bool baseline = std::getenv("SM3DL_ALON_BASE_RENDER") != nullptr;
    if (baseline) advance_top_queue();
    SDL_UnlockMutex(lcd_lock);''', 1)
    source = replace_once(source, '    if (queue) blit(src->tex, q.tex[qslot]);', '''    if (queue) {
        // The native LCD and queued native frame contain exactly the same
        // RGBA pixels. Copy the completed scanout instead of running its
        // full-screen conversion shader a second time.
        static const bool duplicate = std::getenv("SM3DL_DUPLICATE_NATIVE_BLIT") != nullptr;
        if (native && !duplicate && !land_bottom) {
            SDL_GPUTextureLocation from{}, to{};
            from.texture = f.tex[slot]; to.texture = q.tex[qslot];
            SDL_GPUCopyPass *copy = SDL_BeginGPUCopyPass(cmd);
            SDL_CopyGPUTextureToTexture(copy, &from, &to, uint32_t(w), uint32_t(h), 1, false);
            SDL_EndGPUCopyPass(copy);
        } else blit(src->tex, q.tex[qslot]);
    }''')
    start = source.index('SDL_GPUTexture *top_frame(')
    end = source.index('void enable_course_hud(', start)
    return source[:start] + '''void remember_alon_top_buffer(uint32_t address) {
    if (sm3dl::boot_fps() != 60 || !ok || !address) return;
    SDL_LockMutex(lcd_lock);
    auto &addresses = native_lcd_addresses;
    auto match = std::find(addresses.begin(), addresses.end(), address);
    if (match == addresses.end()) match = addresses.end() - 1;
    std::rotate(addresses.begin(), match, match + 1);
    addresses.front() = address;
    SDL_UnlockMutex(lcd_lock);
}

SDL_GPUTexture *top_frame(uint32_t address, int *width, int *height, bool *interpolated) {
    *interpolated = false;
    static const bool baseline = std::getenv("SM3DL_ALON_BASE_RENDER") != nullptr;
    if (sm3dl::boot_fps() == 60 && !baseline && ok) {
        SDL_LockMutex(lcd_lock);
        auto &q = top_queue;
        const auto it = lcd.find(address);
        SDL_GPUTexture *result = nullptr;
        if (it != lcd.end() && it->second.latest >= 0 && it->second.w == q.w && it->second.h == q.h &&
            vblanks.load() - q.last_push < 5) {
            advance_top_queue(true);
            const int slot = q.latest >= 0 ? q.latest : q.ready.empty() ? -1 : q.ready.front();
            if (slot >= 0) result = q.tex[slot];
            if (result) *width = q.w, *height = q.h;
        } else {
            q.reset();
        }
        static const bool trace = std::getenv("SM3DL_ALON_TRACE") != nullptr;
        static unsigned ticks = 0;
        if (trace && ++ticks == 300) {
            LOG("native queue: %llu pushed, %llu shown, %llu dropped, %llu empty ticks, %zu pending",
                (unsigned long long)native_pushes, (unsigned long long)native_pops,
                (unsigned long long)native_drops, (unsigned long long)native_empty, q.ready.size());
            native_pushes = native_pops = native_drops = native_empty = 0;
            ticks = 0;
        }
        SDL_UnlockMutex(lcd_lock);
        if (result) return result;
    }
    return lcd_frame(address, width, height);
}

''' + source[end:]


def alon_frame_samples(source):
    source = source.replace('#include <cstdlib>', '#include <cstdlib>\n#include <bit>\n#include <cstdio>')
    return source.replace('            if (screen == 0 && frame != previous_top_frame) {', '''            if (screen == 0) {
                static std::FILE *csv = [] {
                    const auto *path = std::getenv("SM3DL_ALON_CSV");
                    auto *out = path ? std::fopen(path, "wb") : nullptr;
                    if (out) std::fputs("ns,new_frame,dispatch,simulation,timer,x,y,z\\n", out);
                    return out;
                }();
                if (csv) {
                    const auto now = std::chrono::steady_clock::now();
                    const auto read = [](uint32_t p) {
                        return p && !(p & 3u) && mem::is_committed(p) ? mem::read32(p) : 0u;
                    };
                    const auto app = read(0x003e23c4);
                    const auto actor = app ? read(app + 0x5c) : 0;
                    const auto pose = actor ? read(actor + 0x14) : 0;
                    uint32_t timer = app;
                    for (const uint32_t offset : {0x14, 0x1c, 0x90, 0x1b0, 0x24})
                        timer = timer ? read(timer + offset) : 0;
                    const auto xyz = [&](uint32_t offset) {
                        return pose ? std::bit_cast<float>(read(pose + offset)) : 0.f;
                    };
                    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(now.time_since_epoch()).count();
                    static unsigned rows = 0;
                    std::fprintf(csv, "%lld,%d,%u,%u,%u,%.3f,%.3f,%.3f\\n", static_cast<long long>(ns),
                        frame && frame != previous_top_frame, read(0x00432008), read(0x00432040),
                        timer ? read(timer + 0x18) : 0, xyz(4), xyz(8), xyz(12));
                    if (++rows % 60 == 0) std::fflush(csv);
                }
            }
            if (screen == 0 && frame != previous_top_frame) {''', 1)


def vulkan_scheduling(source):
    source = replace_once(source, '#include <bit>', '#include <bit>\n#include <mutex>')
    start = source.index('SDL_GPUCommandBuffer *acquire_commands() {')
    end = source.index("// Copies a surface's image back into guest memory", start)
    source = source[:start] + '#include "vulkan_submission.inc"\n\n' + source[end:]
    source = replace_once(source, '    flush();\n    uint32_t w = s->width, h = s->height;',
        '    flush();\n    submit_recorded_commands(); // readback must see all earlier GPU writes\n'
        '    uint32_t w = s->width, h = s->height;')
    # The readback itself always uses a standalone buffer, regardless of list recording.
    source = replace_once(source, '    uint32_t w = s->width, h = s->height;\n    SDL_GPUTexture *image = s->tex;\n'
        '    SDL_GPUCommandBuffer *cmd = acquire_commands();',
        '    uint32_t w = s->width, h = s->height;\n    SDL_GPUTexture *image = s->tex;\n'
        '    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);\n'
        '    if (!cmd) gpu_failure("readback command acquisition");')
    source = replace_once(source, 'void begin_list() {', '''void end_list() {
    submit_recorded_commands();
    list_commands.recording = false;
}

void begin_list() {
    list_commands.recording = true;''')
    source = replace_once(source, 'SDL_GPUGraphicsPipeline *pipeline(const PipelineKey &k) {',
        'SDL_GPUGraphicsPipeline *pipeline(const PipelineKey &k, bool warmup = false) {')
    source = replace_once(source, '    if (!p) fatal("GPU pipeline: %s", SDL_GetError());', '''    if (!p) {
        if (warmup) return nullptr; // optional variants cannot prevent startup
        fatal("GPU pipeline: %s", SDL_GetError());
    }''')
    source = replace_once(source, '    costs.pipelines++, costs.pipeline_ns += now_ns() - t0;', '''    if (!warmup) costs.pipelines++, costs.pipeline_ns += now_ns() - t0;
    static const bool trace_keys = std::getenv("SM3DL_TRACE_VULKAN_PIPELINES") != nullptr;
    if (trace_keys && !warmup) {
        static constexpr char hex[] = "0123456789abcdef";
        char text[sizeof(PipelineKey) * 2 + 1]{};
        for (size_t i = 0; i < sizeof(PipelineKey); ++i) {
            const auto byte = static_cast<unsigned char>(key[i]);
            text[i * 2] = hex[byte >> 4], text[i * 2 + 1] = hex[byte & 15];
        }
        LOG("vulkan pipeline key: %s", text);
    }''')
    source = replace_once(source, '// ---- the batch ----',
        '#include "vulkan_warmup.inc"\n\n// ---- the batch ----')
    source = replace_once(source, '    lcd_lock = SDL_CreateMutex();\n',
        '    warm_vulkan_pipelines(); // same pipelines, before game timing begins\n'
        '    lcd_lock = SDL_CreateMutex();\n')
    return source


def protect_sampled_textures(source):
    # Keep native and replacement resources separate. A warm HD toggle should
    # not reload every image in the scene or retire an entire cache at once.
    source = replace_once(source, '    uint64_t mod_hash = 0;',
        '    unsigned missing_hd = 0; // packs that have no replacement for this fingerprint\n'
        '    uint64_t mod_hash = 0;')
    source = replace_once(source,
        'std::map<std::tuple<uint32_t, uint32_t, uint32_t, uint32_t>, CachedTexture> textures;',
        '''// Native textures can be rewritten at the same address. Replacements
// instead have immutable pixels for a given guest fingerprint, shape,
// format and pack, even if a new room loads the texture at another address.
using TextureKey = std::tuple<uint64_t, uint32_t, uint32_t, uint32_t, int>;
std::map<TextureKey, CachedTexture> textures;
// Multiple native addresses can refer to the same replacement; refusal
// history follows the immutable replacement key, not those addresses.
struct HdRetry { uint64_t at = 0; unsigned failures = 0; };
std::map<TextureKey, HdRetry> rejected_hd;''')
    source = replace_once(source, '#include "vulkan_submission.inc"', '''#include "vulkan_submission.inc"

std::vector<SDL_GPUTexture *> retiring_textures;

void retire_sampled_texture(SDL_GPUTexture *texture) {
    // Unlike SDL's already-encoded GPU work, DrawRec and TextureUpload
    // only hold raw pointers until flush records them into a command buffer.
    if (list_commands.recording) retiring_textures.push_back(texture);
    else SDL_ReleaseGPUTexture(dev, texture);
}

bool texture_queued(SDL_GPUTexture *texture) {
    const auto uses = [texture](const DrawRec &draw) {
        return std::find(std::begin(draw.tex), std::end(draw.tex), texture) != std::end(draw.tex);
    };
    return uses(cur) || std::any_of(batch.begin(), batch.end(), uses) ||
        std::any_of(texture_uploads.begin(), texture_uploads.end(),
                    [texture](const TextureUpload &upload) { return upload.tex == texture; });
}''')
    source = replace_once(source, '''    auto key = std::make_tuple(t.addr, t.width, t.height, t.format);
    auto it = textures.find(key);
    if (it != textures.end() && it->second.hash == fingerprint) {
        mipmaps = it->second.levels > 1;
        it->second.last_used = use_clock;
        return it->second.tex;
    }''', '''    const TextureKey key{hd_pack_quality ? fingerprint : uint64_t(t.addr),
                         t.width, t.height, t.format, hd_pack_quality};
    const TextureKey native_key{t.addr, t.width, t.height, t.format, 0};
    auto it = textures.find(key);
    const auto matches = [&](auto entry) {
        return entry != textures.end() && entry->second.hash == fingerprint;
    };
    const auto use = [&](CachedTexture &entry) {
        mipmaps = entry.levels > 1;
        entry.last_used = use_clock;
        return entry.tex;
    };
    if (matches(it)) return use(it->second);
    const auto native = hd_pack_quality ? textures.find(native_key) : it;
    const unsigned quality_bit = 1u << hd_pack_quality;
    if (hd_pack_quality && matches(native) && (native->second.missing_hd & quality_bit))
        return use(native->second);
    auto retry = hd_pack_quality ? rejected_hd.find(key) : rejected_hd.end();
    const bool waiting_for_hd = retry != rejected_hd.end() && use_clock < retry->second.at;
    if (waiting_for_hd && matches(native))
        return use(native->second);''')
    source = replace_once(source, '''    if (hd_pack_quality) pack = sm3dl::load_pack_texture''',
        '''    if (hd_pack_quality && !waiting_for_hd) pack = sm3dl::load_pack_texture''')
    source = replace_once(source,
        '    const HdImage *hd = hd_pack_quality && pack.rgba.empty() ? hd_texture(h) : nullptr;',
        '    const HdImage *hd = hd_pack_quality && !waiting_for_hd && pack.rgba.empty() ? hd_texture(h) : nullptr;')
    source = replace_once(source, '    const uint32_t levels = pack.rgba.empty()',
        '    uint32_t levels = pack.rgba.empty()')
    source = replace_once(source, '''    mipmaps = levels > 1;
    uint32_t changes = it != textures.end() && it->second.hash != 0 ? it->second.changes + 1 : 0;''',
        '    uint32_t changes = 0;')
    source = replace_once(source, '''    if (it != textures.end() && (it->second.w != w || it->second.h != th || it->second.levels != levels)) { // an HD texture came or went
        SDL_ReleaseGPUTexture(dev, it->second.tex);
        textures.erase(it);
        it = textures.end();
    }
    if (it == textures.end())
        it = textures.emplace(key, CachedTexture{make_texture(w, th, SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM,
                                                              SDL_GPU_TEXTUREUSAGE_SAMPLER | (mipmaps ? SDL_GPU_TEXTUREUSAGE_COLOR_TARGET : 0),
                                                              levels), fingerprint, use_clock, w, th})
                 .first;''', '''    const auto ensure_sampled = [&](const TextureKey &target, bool optional) {
        const bool present = it != textures.end();
        const bool resize = present &&
            (it->second.w != w || it->second.h != th || it->second.levels != levels);
        // Uploads run before the batch's draws. Don't change a version that
        // a previous draw still expects to sample.
        if (present && !resize && !texture_queued(it->second.tex)) return true;
        const auto usage = SDL_GPU_TEXTUREUSAGE_SAMPLER | (levels > 1 ? SDL_GPU_TEXTUREUSAGE_COLOR_TARGET : 0);
        auto *next = optional ?
            try_make_texture(w, th, SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM, usage, levels) :
            make_texture(w, th, SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM, usage, levels);
        if (!next) return false;
        if (present) {
            retire_sampled_texture(it->second.tex);
            if (resize) it->second = CachedTexture{next, fingerprint, use_clock, w, th};
            else it->second.tex = next;
            if (std::getenv("SM3DL_TRACE_TEXTURE_UPLOADS"))
                LOG("gpu: preserved a pending texture version at %08x", t.addr);
        } else {
            it = textures.emplace(target, CachedTexture{next, fingerprint, use_clock, w, th}).first;
        }
        return true;
    };

    bool replaced = !pack.rgba.empty() || hd;
    const bool hd_refused = replaced && !ensure_sampled(key, true);
    if (hd_refused) {
        // The replacement is optional, including its mip chain. Don't mark
        // it as missing from the pack; give this material time before retrying.
        if (std::getenv("SM3DL_TRACE_HD_TEXTURES"))
            LOG("HD textures: %016llx allocation refused (%ux%u); using native texture at frame %llu",
                (unsigned long long)fingerprint, w, th, (unsigned long long)use_clock);
        if (retry == rejected_hd.end()) {
            constexpr size_t retry_limit = 128;
            if (rejected_hd.size() == retry_limit) {
                const auto oldest = std::min_element(rejected_hd.begin(), rejected_hd.end(),
                    [](const auto &a, const auto &b) { return a.second.at < b.second.at; });
                rejected_hd.erase(oldest);
            }
            retry = rejected_hd.emplace(key, HdRetry{}).first;
        }
        constexpr uint64_t retry_delay[] = {120, 480, 1800};
        auto &backoff = retry->second;
        backoff.at = use_clock + retry_delay[backoff.failures];
        if (backoff.failures + 1 < std::size(retry_delay)) ++backoff.failures;
        pack = {};
        hd = nullptr;
        replaced = false;
        w = t.width, th = t.height, levels = 1;
    } else if (replaced && retry != rejected_hd.end()) {
        rejected_hd.erase(retry);
    }
    if (!replaced) {
        it = native;
        const auto note_hd_result = [&] {
            if (!hd_refused && !waiting_for_hd) it->second.missing_hd |= quality_bit;
        };
        if (matches(it)) {
            note_hd_result();
            return use(it->second);
        }
        if (it != textures.end() && it->second.hash != 0) changes = it->second.changes + 1;
        ensure_sampled(native_key, false);
        it->second.missing_hd = 0;
        note_hd_result();
    }
    mipmaps = levels > 1;''')
    source = replace_once(source, '            SDL_ReleaseGPUTexture(dev, it->second.tex);\n            it = textures.erase(it);',
        '            retire_sampled_texture(it->second.tex);\n            it = textures.erase(it);')
    source = replace_once(source, '''void end_list() {
    submit_recorded_commands();
    list_commands.recording = false;
}''', '''void end_list() {
    submit_recorded_commands();
    list_commands.recording = false;
    for (auto *texture : retiring_textures) SDL_ReleaseGPUTexture(dev, texture);
    retiring_textures.clear();
}''')
    source = replace_once(source, '''        flush(); // finish draws that still reference the old pack
        // SDL defers releasing in-flight GPU resources. Rebuild textures at a guest list boundary.
        for (const auto &[key, entry] : textures) SDL_ReleaseGPUTexture(dev, entry.tex);
        textures.clear();
        hd_pack_quality = hd;
        LOG("HD textures: %s", sm3dl::hd_quality_name(hd));
    }''', '''        prepare_hd_switch(hd, hd_frame_boundary);
    } else if (hd_preparing) {
        sm3dl::clear_hd_warmup(); // the request was cancelled before it became active
        hd_preparing = 0;
        if (std::getenv("SM3DL_TRACE_HD_TEXTURES")) LOG("HD warmup: cancelled");
    } else if (hd_warm_until && use_clock >= hd_warm_until) {
        sm3dl::clear_hd_warmup();
        hd_warm_until = 0;
    }''')
    source = replace_once(source, '''void begin_list() {
    list_commands.recording = true;''', '''uint64_t sampled_texture_bytes(const CachedTexture &entry) {
    uint64_t total = 0;
    for (uint32_t level = 0; level < entry.levels; ++level)
        total += uint64_t(std::max(1u, entry.w >> level)) * std::max(1u, entry.h >> level) * 4;
    return total;
}

void trim_inactive_hd_textures(int quality) {
    // Keep a small hot cache for switching back quickly, not two full packs.
    // The normal textures and the active pack keep their existing eviction.
    constexpr uint64_t budget = 64ull << 20;
    std::vector<decltype(textures)::iterator> inactive;
    uint64_t bytes = 0;
    for (auto it = textures.begin(); it != textures.end(); ++it) {
        const int pack = std::get<4>(it->first);
        if (!pack || pack == quality) continue;
        inactive.push_back(it);
        bytes += sampled_texture_bytes(it->second);
    }
    if (bytes <= budget) return;
    std::sort(inactive.begin(), inactive.end(), [](auto a, auto b) {
        return a->second.last_used < b->second.last_used;
    });
    const uint64_t before = bytes;
    for (auto it : inactive) {
        if (bytes <= budget) break;
        bytes -= sampled_texture_bytes(it->second);
        retire_sampled_texture(it->second.tex);
        textures.erase(it);
    }
    if (std::getenv("SM3DL_TRACE_UPLOAD_MEMORY"))
        LOG("gpu: inactive texture pack cache trimmed from %llu to %llu MiB",
            (unsigned long long)(before >> 20), (unsigned long long)(bytes >> 20));
}

int hd_preparing = 0;
int64_t hd_prepare_begin = 0;
int64_t hd_prepare_deadline = 0;
uint64_t hd_warm_until = 0;
uint64_t hd_last_list_frame = ~uint64_t{0};

void prepare_hd_switch(int quality, bool frame_boundary) {
    static const bool synchronous = std::getenv("SM3DL_HD_SYNC_SWITCH") != nullptr;
    static const bool short_deadline = std::getenv("SM3DL_TEST_HD_SHORT_DEADLINE") != nullptr;
    if (!quality || quality != hd_preparing) {
        if (hd_preparing || hd_warm_until) sm3dl::clear_hd_warmup();
        hd_preparing = 0;
        hd_warm_until = 0;
        if (quality && !synchronous) {
            std::vector<sm3dl::PackTextureKey> visible;
            for (const auto &[key, entry] : textures) {
                const auto &[id, width, height, format, pack] = key;
                (void)id;
                if (!entry.hash || use_clock - entry.last_used > 2 || (pack && pack != hd_pack_quality)) continue;
                if (!textures.contains(TextureKey{entry.hash, width, height, format, quality}))
                    visible.push_back({entry.hash, width, height, format});
            }
            std::sort(visible.begin(), visible.end());
            visible.erase(std::unique(visible.begin(), visible.end()), visible.end());
            if (sm3dl::warm_hd_textures(quality, visible)) {
                hd_preparing = quality;
                hd_prepare_begin = now_ns();
                // While the worker is preparing this pack the game is still
                // presenting the previous one. Switching too early forces
                // the missing PNGs onto the render thread and stalls it.
                hd_prepare_deadline = hd_prepare_begin + (short_deadline ? 550'000'000 : 1'250'000'000);
            }
        }
    }
    if (hd_preparing) {
        const auto now = now_ns();
        const bool still_decoding = sm3dl::warming_hd_textures();
        if (still_decoding && now < hd_prepare_deadline) return;
        if (!frame_boundary) return;
        if (still_decoding) sm3dl::stop_hd_warmup_jobs();
        if (std::getenv("SM3DL_TRACE_HD_TEXTURES"))
            LOG("HD warmup: %s after %.1f ms", still_decoding ? "deadline reached" : "ready",
                double(now - hd_prepare_begin) / 1e6);
    }
    // Several PICA lists can contribute to one image. Even when decoding
    // finishes between them, draw the rest of that image with the old pack.
    if (!frame_boundary) return;
    if (hd_preparing) hd_warm_until = use_clock + 90;
    hd_preparing = 0;
    hd_pack_quality = quality;
    trim_inactive_hd_textures(quality);
    LOG("HD textures: %s", sm3dl::hd_quality_name(quality));
}

void begin_list() {
    const bool hd_frame_boundary = use_clock != hd_last_list_frame;
    hd_last_list_frame = use_clock;
    list_commands.recording = true;''')
    source = replace_once(source, '''    if (scale != render_scale || margin != render_margin) {
        // Preserve guest-visible color buffers before rebuilding targets at the new size.''', '''    // A frame can contain several PICA lists. Keep the existing render
    // targets until the next top LCD frame so a settings change can't
    // rebuild them while the guest is still drawing into the current one.
    static const bool immediate_display_rebuild = std::getenv("SM3DL_GPU_IMMEDIATE_DISPLAY_REBUILD") != nullptr;
    if ((hd_frame_boundary || immediate_display_rebuild) && (scale != render_scale || margin != render_margin)) {
        // Preserve guest-visible color buffers before rebuilding targets at the new size.''')
    return replace_once(source, '''        render_scale = scale;
        render_margin = margin;
    }''', '''        render_scale = scale;
        render_margin = margin;
        static const bool trace_rebuilds = std::getenv("SM3DL_TRACE_DISPLAY_REBUILDS") != nullptr;
        if (trace_rebuilds)
            LOG("graphics: rebuilt targets at top frame %llu, scale %d, margin %d",
                static_cast<unsigned long long>(use_clock), scale, margin);
    }''')


def bound_upload_staging(source):
    start = source.index('// Keep the transfer buffer across batches.')
    end = source.index('// copies pending texture, LUT, surface and vertex data', start)
    source = source[:start] + '#include "vulkan_upload_buffers.inc"\n\n' + source[end:]
    source = replace_once(source, 'void upload_pending(SDL_GPUCommandBuffer *cmd, SDL_GPUBuffer **vbuf) {',
        'uint64_t upload_pending(SDL_GPUCommandBuffer *cmd, SDL_GPUBuffer **vbuf) {')
    start = source.index('    if (!total) return;', source.index('uint64_t upload_pending('))
    end = source.index('    if (!map) {', start)
    source = source[:start] + '''    if (!total) return 0;
    auto staging = acquire_upload_staging(total);
    auto *map = map_upload_staging(total, staging);
    auto *tb = staging.buffer;
''' + source[end:]
    source = replace_once(source, '        texture_uploads.clear(), surface_loads.clear();\n        return;',
        '        if (tb && staging.transient) SDL_ReleaseGPUTransferBuffer(dev, tb);\n'
        '        texture_uploads.clear(), surface_loads.clear();\n        return 0;')
    source = replace_once(source, '''    SDL_EndGPUCopyPass(copy);
    for (const auto &upload : texture_uploads)''', '''    SDL_EndGPUCopyPass(copy);
    // SDL retains the encoded reference until the command completes.
    if (staging.transient) SDL_ReleaseGPUTransferBuffer(dev, tb);
    for (const auto &upload : texture_uploads)''')
    source = replace_once(source, '    lut_upload = false;\n}\n\nvoid clear_fresh',
        '''    lut_upload = false;
    if (staging.transient && total >= (16u << 20) && std::getenv("SM3DL_TRACE_UPLOAD_MEMORY"))
        LOG("gpu: %llu MiB temporary upload", (unsigned long long)(total >> 20));
    return staging.transient ? total : 0;
}

void clear_fresh''')
    source = replace_once(source, '    upload_pending(cmd, &vbuf);',
        '    const auto temporary_uploads = upload_pending(cmd, &vbuf);')
    return replace_once(source, '    submit_commands(cmd);\n    if (vbuf) SDL_ReleaseGPUBuffer(dev, vbuf);',
        '    submit_commands(cmd, temporary_uploads);\n    if (vbuf) SDL_ReleaseGPUBuffer(dev, vbuf);')


def idempotent_lighting_writes(source):
    return replace_once(source,
        '            if (table < 24) lighting_lut[table][at & 0xFF] = value, lighting_lut_version++;',
        '''            if (table < 24) {
                auto &entry = lighting_lut[table][at & 0xFF];
                if (entry != value) entry = value, ++lighting_lut_version;
            }''')


def gsp_interrupt_queue(source):
    source = replace_once(source, '#include "service.h"',
                          '#include "service.h"\n#include "gsp_interrupt_queue.h"')
    return replace_once(source, '''            uint8_t index = q[0], count = q[1];
            if (count >= 0x34) {
                q[2] = 1; // missed
                continue;
            }
            q[0xC + (index + count) % 0x34] = irq;
            q[1] = uint8_t(count + 1);
            if (events[t]) events[t]->signal();''', '''            static const bool trace = std::getenv("SM3DL_TRACE_GSP_RELAY") != nullptr;
            static const bool legacy = std::getenv("SM3DL_TEST_GSP_LEGACY_RELAY") != nullptr;
            const unsigned count = q[1];
            if (legacy) {
                if (count >= 0x34) {
                    if (trace) LOG("gsp relay: legacy IRQ %u lost at %u", unsigned(irq), count);
                    q[2] = 1;
                    continue;
                }
                q[0xC + (q[0] + count) % 0x34] = irq;
                q[1] = uint8_t(count + 1);
            } else {
                const auto result = sm3dl::enqueue_gsp_interrupt(q, irq);
                if (result != sm3dl::GspIrqResult::queued) {
                    if (trace && result != sm3dl::GspIrqResult::vblank_disabled)
                        LOG("gsp relay: IRQ %u not queued at %u (reason %u)", unsigned(irq), count, unsigned(result));
                    continue;
                }
            }
            if (events[t]) events[t]->signal();''')


def gsp_command_queue(source):
    source = replace_once(source, '#include "gsp_interrupt_queue.h"',
                          '#include "gsp_interrupt_queue.h"\n#include "gsp_command_queue.h"')
    source = replace_once(source, '    std::mutex gx_lock;',
                          '    std::mutex gx_lock;\n    sm3dl::GspQueueDrain gx_drain;')
    source = replace_once(source, '''        uint8_t index = q[0], count = q[1];
        for (uint8_t i = 0; i < count; i++) {
            uint32_t c[8];
            std::memcpy(c, q + 0x20 + ((index + i) % 15) * 0x20, sizeof c);
            run_command(c, lk);
        }
        q[0] = uint8_t((index + count) % 15);
        q[1] = 0;''', '''        sm3dl::GspCommand command;
        while (sm3dl::pop_gsp_command(q, command)) run_command(command.data(), lk);''')
    return replace_once(source, '            for (uint32_t t = 0; t < threads; t++) process_queue(t, *req.lock);',
                          '''            gx_drain.run([&] {
                for (uint32_t t = 0; t < threads; t++) process_queue(t, *req.lock);
            });''')


def software_visibility(source):
    source = replace_once(source, '    bool depth_test = false, depth_write = false;',
                          '    bool depth_test = false, depth_write = false, early_depth_reject = false;')
    source = replace_once(source, '''    latch_output_merger();
    latch_rasterizer();''', '''    latch_output_merger();
    static const bool reference_raster = std::getenv("SM3DL_TEST_LATE_SOFTWARE_DEPTH") != nullptr;
    // With no stencil writes, a failed depth comparison had no side effect,
    // whether or not the pixel would have passed its texture's alpha test.
    cur.early_depth_reject = !reference_raster && cur.depth && cur.depth_test && !cur.stencil;
    latch_rasterizer();''')
    source = replace_once(source, '''    depth = std::clamp(depth, 0.0f, 1.0f);

    auto attr =''', '''    depth = std::clamp(depth, 0.0f, 1.0f);

    // The depth buffer is read-only at this point. Preserve the existing
    // order of alpha testing, depth/stencil writes and blending on survivors.
    uint32_t index = 0, z = 0;
    if (st.early_depth_reject) {
        index = tiled_index(uint32_t(x), st.height - 1 - uint32_t(y), st.width);
        const uint8_t *dp = st.depth + index * st.depth_bpp;
        const uint32_t stored = st.depth_format == 0 ? load16(dp) : dp[0] | (dp[1] << 8) | (dp[2] << 16);
        z = uint32_t(depth * float(st.depth_max));
        if (!test(st.depth_func, z, stored)) return;
    }

    auto attr =''')
    source = replace_once(source, '''    uint32_t index = tiled_index(uint32_t(x), st.height - 1 - uint32_t(y), st.width);

    // stencil and depth''', '''    if (!st.early_depth_reject)
        index = tiled_index(uint32_t(x), st.height - 1 - uint32_t(y), st.width);

    // stencil and depth''')
    source = replace_once(source, '''        uint32_t z = uint32_t(depth * float(st.depth_max));
        auto update_stencil''', '''        if (!st.early_depth_reject) z = uint32_t(depth * float(st.depth_max));
        auto update_stencil''')
    return replace_once(source, '''        if (st.depth_test && !test(st.depth_func, z, stored)) {''',
                        '''        if (st.depth_test && !st.early_depth_reject && !test(st.depth_func, z, stored)) {''')


def software_texture_coordinates(source):
    source = replace_once(source, '#include "internal.h"',
                          '#include "internal.h"\n#include "pica_texture_coordinates.h"')
    source = replace_once(source, 'if (!t.mag_linear) return fetch(t, int(std::floor(s)), int(std::floor(tt)));',
                          '''static const bool reference = std::getenv("SM3DL_TEST_SOFTWARE_WRAP_REFERENCE") != nullptr;
    const auto hx = [&](int x) { return sm3dl::pica_texture_axis(x, int(t.width), t.wrap_s); };
    const auto vy = [&](int y) { return sm3dl::pica_texture_axis(y, int(t.height), t.wrap_t); };
    const auto read = [&](int x, int y) {
        return x < 0 || y < 0 ? t.border : texel(t, uint32_t(x), t.height - 1 - uint32_t(y));
    };
    if (!t.mag_linear) {
        const int x = int(std::floor(s)), y = int(std::floor(tt));
        return reference ? fetch(t, x, y) : read(hx(x), vy(y));
    }''')
    return replace_once(source,
                        '    Rgba c00 = fetch(t, x, y), c10 = fetch(t, x + 1, y), c01 = fetch(t, x, y + 1), c11 = fetch(t, x + 1, y + 1);',
                        '''    Rgba c00, c10, c01, c11;
    if (reference) {
        c00 = fetch(t, x, y), c10 = fetch(t, x + 1, y), c01 = fetch(t, x, y + 1), c11 = fetch(t, x + 1, y + 1);
    } else {
        const int x0 = hx(x), y0 = vy(y);
        // A zero fixed-point weight contributes exactly nothing. Otherwise
        // wrap each of the two coordinates once per axis, not once per texel.
        const int x1 = wx ? hx(x + 1) : x0, y1 = wy ? vy(y + 1) : y0;
        c00 = read(x0, y0);
        c10 = x0 == x1 ? c00 : read(x1, y0);
        c01 = y0 == y1 ? c00 : read(x0, y1);
        c11 = x0 == x1 ? c01 : y0 == y1 ? c10 : read(x1, y1);
    }''')


def preserve_layout_width(source):
    source = replace_once(source, '''    auto relayout = [&] {
        redraw_requested = true;''', '''    auto relayout = [&] {
        // Updating SDL's aspect constraint can resize the client on its own.
        // Preserve the width that the player had before applying that limit,
        // so toggling layouts can't successively shrink a window.
        int previous_client_width = 0;
        SDL_GetWindowSize(window, &previous_client_width, nullptr);
        redraw_requested = true;''')
    return replace_once(source, '''        if ((first_layout || changed_lock || old_w != layout.w || old_h != layout.h) &&
            !(SDL_GetWindowFlags(window) & (SDL_WINDOW_FULLSCREEN | SDL_WINDOW_MAXIMIZED))) {
            int ww, wh;
            SDL_GetWindowSize(window, &ww, &wh);''', '''        if (previous_client_width > 0 && (first_layout || changed_lock || old_w != layout.w || old_h != layout.h) &&
            !(SDL_GetWindowFlags(window) & (SDL_WINDOW_FULLSCREEN | SDL_WINDOW_MAXIMIZED))) {
            const int ww = previous_client_width;''')


def batch_resize_readbacks(source):
    source = replace_once(source, '// ---- HD textures ----',
                          '#include "vulkan_resize_readback.inc"\n\n// ---- HD textures ----')
    return replace_once(source, '''        for (const auto &s : surfaces) {
            if (!s->depth && s->drawn && !s->reload && !overwritten(s.get()))
                download_surface(s.get());
        }
        release_twins();''', '''        preserve_resize_surfaces();
        release_twins();''')


def runtime_capture_details(source):
    source = replace_once(source, '#include "display_options.h"',
        '#include "display_options.h"\n#include "runtime_presentation.h"')
    source = replace_once(source, 'bool frame_dirty[2] = {false, false};',
        'bool frame_dirty[2] = {false, false};\nuint64_t staged_top_serial = 0; // under frame_lock')
    source = replace_once(source, 'void present(int screen, const uint8_t *rgba, int width, int height) {',
        'void present(int screen, const uint8_t *rgba, int width, int height, bool changed) {')
    source = replace_once(source, 'void present_gpu(int screen, SDL_GPUTexture *texture, int width, int height) {',
        'void present_gpu(int screen, SDL_GPUTexture *texture, int width, int height, bool changed) {')
    source = replace_once(source, '''    gpu_frame[screen] = nullptr;
    frame_dirty[screen] = true;''', '''    gpu_frame[screen] = nullptr;
    frame_dirty[screen] = true;
    if (screen == 0 && changed) ++staged_top_serial;''')
    source = replace_once(source, '''    gpu_frame[screen] = texture;
    frame_width[screen] = width, frame_height[screen] = height;
    frame_dirty[screen] = true;''', '''    gpu_frame[screen] = texture;
    frame_width[screen] = width, frame_height[screen] = height;
    frame_dirty[screen] = true;
    if (screen == 0 && changed) ++staged_top_serial;''')
    source = replace_once(source, '''    uint64_t presentation_since = SDL_GetTicksNS();
    uint64_t longest_present = 0;
    unsigned presentations = 0;''', '''    sm3dl::PresentationTiming presentation_timing;
    uint64_t shown_top_serial = 0;
    int shown_top_width = 0, shown_top_height = 0;''')
    source = replace_once(source, '''                if (!frame_dirty[i]) continue;
                if (gpu_frame[i])''', '''                if (!frame_dirty[i]) continue;
                if (i == 0) {
                    shown_top_serial = staged_top_serial;
                    shown_top_width = frame_width[i];
                    shown_top_height = frame_height[i];
                }
                if (gpu_frame[i])''')
    source = replace_once(source, '    void tick(int frame, SDL_Renderer *renderer, const Layout &layout) {',
        '    void tick(int frame, SDL_Renderer *renderer, const Layout &layout, bool &capture_requested) {')
    source = replace_once(source, '            } else if (w == "log") {',
        '            } else if (w == "report") {\n                capture_requested = true;\n            } else if (w == "log") {')
    source = replace_once(source, '        if (control) control.tick(top_frames, renderer, layout);',
        '        if (control) control.tick(top_frames, renderer, layout, capture_requested);')
    source = replace_once(source, '''            for (uint64_t t : scene.bottom_textures) f << " " << std::hex << t << std::dec;
            f << "\\n";
            LOG("captured %s", (dir / name).string().c_str());''', '''            for (uint64_t t : scene.bottom_textures) f << " " << std::hex << t << std::dec;
            const auto &timing = presentation_timing.recent();
            const double seconds = double(timing.ns) / SDL_NS_PER_SECOND;
            const auto *display_mode = SDL_GetCurrentDisplayMode(SDL_GetDisplayForWindow(window));
            const char *renderer_name = SDL_GetRendererName(renderer);
            int width = 0, height = 0, effective_vsync = 0;
            SDL_GetRenderOutputSize(renderer, &width, &height);
            const bool know_vsync = SDL_GetRenderVSync(renderer, &effective_vsync);
            f << "\\nrenderer " << (renderer_name ? renderer_name : "unknown")
              << "\\nscene_renderer " << (pica::gpu::active() ? "GPU" : "CPU")
              << "\\ngpu " << (pica::gpu::active() ? gpu_description : "none")
              << "\\nactive_fps_mode " << sm3dl::boot_fps() << "\\nselected_fps_mode " << s.fps_target
              << "\\nselected_upscaling " << s.resolution << "\\nselected_hd_quality " << s.hd_quality
              << "\\naspect_mode " << s.aspect_ratio << "\\nsingle_screen " << s.single_screen
              << "\\nfullscreen " << ((SDL_GetWindowFlags(window) & SDL_WINDOW_FULLSCREEN) != 0)
              << "\\nrequested_vsync " << s.vsync
              << "\\neffective_vsync " << (know_vsync ? effective_vsync : -2)
              << "\\nmonitor_hz " << (display_mode ? display_mode->refresh_rate : 0.0f)
              << "\\nwindow_pixels " << width << " " << height
              << "\\ntop_lcd_pixels " << shown_top_width << " " << shown_top_height
              << "\\nsample_seconds " << seconds
              << "\\nsuccessful_window_presents_per_second " << (seconds > 0 ? timing.presents / seconds : 0)
              << "\\ntop_buffer_changes_presented_per_second " << (seconds > 0 ? timing.top_images / seconds : 0)
              << "\\ntop_images_replaced_before_present " << timing.replaced_top_images
              << "\\ntop_image_gaps " << timing.top_gaps << "\\nlate_top_image_gaps " << timing.late_top_gaps
              << "\\nlate_top_gap_threshold_ms " << (sm3dl::boot_fps() == 60 ? 25 : 50)
              << "\\nlongest_top_gap_ms " << double(timing.longest_top_gap_ns) / SDL_NS_PER_MS
              << "\\nlongest_present_call_ms " << double(timing.longest_present_ns) / SDL_NS_PER_MS << "\\n";
            LOG("captured %s", (dir / name).string().c_str());''')
    return replace_once(source, '''        const uint64_t present_start = log_presentation ? SDL_GetTicksNS() : 0;
        const bool presented = SDL_RenderPresent(renderer);
        if (log_presentation) {
            const uint64_t now = SDL_GetTicksNS();
            longest_present = std::max(longest_present, now - present_start);
            presentations += presented;
            const uint64_t elapsed = now - presentation_since;
            if (elapsed >= 5 * SDL_NS_PER_SECOND) {
                LOG("presentation: %.1f/s, longest call %.2f ms",
                    double(presentations) * SDL_NS_PER_SECOND / double(elapsed),
                    double(longest_present) / SDL_NS_PER_MS);
                presentation_since = now;
                longest_present = 0;
                presentations = 0;
            }
        }''', '''        const uint64_t present_start = SDL_GetTicksNS();
        const bool presented = SDL_RenderPresent(renderer);
        const uint64_t present_end = SDL_GetTicksNS();
        const bool sample_ready = presentation_timing.sample(present_end, present_end - present_start,
                                                            presented, shown_top_serial, sm3dl::boot_fps());
        if (sample_ready && log_presentation) {
            const auto &sample = presentation_timing.recent();
            LOG("presentation: %.1f/s, longest call %.2f ms",
                double(sample.presents) * SDL_NS_PER_SECOND / double(sample.ns),
                double(sample.longest_present_ns) / SDL_NS_PER_MS);
        }''')


def runtime_capture_header(source):
    source = replace_once(source, 'void present(int screen, const uint8_t *rgba, int width, int height);',
        'void present(int screen, const uint8_t *rgba, int width, int height, bool changed);')
    return replace_once(source, 'void present_gpu(int screen, SDL_GPUTexture *texture, int width, int height);',
        'void present_gpu(int screen, SDL_GPUTexture *texture, int width, int height, bool changed);')


def runtime_capture_scanout(source):
    source = replace_once(source, '    SDL_GPUTexture *previous_top_frame = nullptr;',
        '    SDL_GPUTexture *previous_top_frame = nullptr;\n    uint32_t previous_cpu_top_address = 0;')
    source = replace_once(source, '            if (screen == 0 && frame != previous_top_frame) {',
        '''            // Use the same notion of a new GPU LCD buffer as the existing
            // trace. CPU scanout uses the original guest LCD swap address.
            const bool changed = screen == 0 && (frame != previous_top_frame ||
                (!frame && lcd[0].addr != previous_cpu_top_address));
            if (screen == 0) previous_cpu_top_address = frame ? 0 : lcd[0].addr;
            if (screen == 0 && frame != previous_top_frame) {''')
    source = replace_once(source, 'frontend::present_gpu(screen, frame, gw, gh);',
        'frontend::present_gpu(screen, frame, gw, gh, changed);')
    source = replace_once(source, 'frontend::present(screen, pixels.data(), int(columns), int(height));',
        'frontend::present(screen, pixels.data(), int(columns), int(height), changed);')
    return replace_once(source, 'frontend::present(screen, pixels.data(), widths[screen], frontend::SCREEN_HEIGHT);',
        'frontend::present(screen, pixels.data(), widths[screen], frontend::SCREEN_HEIGHT, changed);')


def vulkan_lighting_quaternions(source):
    source = replace_once(source, '#include "gpu.h"', '#include "gpu.h"\n#include "pica_quaternion_alignment.h"')
    return replace_once(source, '''    for (int i = 0; i < 3; i++) {
        vertices.push_back(lab_pack_vertex(*v[i], kx, ky[i], shift));
    }
    if (interp_on) tri_ids.push_back(tri);''', '''    const size_t first = vertices.size();
    for (int i = 0; i < 3; i++) {
        vertices.push_back(lab_pack_vertex(*v[i], kx, ky[i], shift));
    }
    if (cur.fu.flags[0] & 1) {
        align_lighting_quaternion(vertices[first].quat, vertices[first + 1].quat);
        align_lighting_quaternion(vertices[first].quat, vertices[first + 2].quat);
    }
    if (interp_on) tri_ids.push_back(tri);''')


def software_lighting_quaternions(source):
    source = replace_once(source, '#include "internal.h"', '#include "internal.h"\n#include "pica_quaternion_alignment.h"')
    return replace_once(source, '''    in[0] = v0, in[1] = v1, in[2] = v2;
    int n = 3;''', '''    in[0] = v0, in[1] = v1, in[2] = v2;
    if (cur.lighting) {
        align_lighting_quaternion(in[0].a + QUAT, in[1].a + QUAT);
        align_lighting_quaternion(in[0].a + QUAT, in[2].a + QUAT);
    }
    int n = 3;''')


def pooled_geometry_uploads(source):
    source = replace_once(source,
        'uint64_t upload_pending(SDL_GPUCommandBuffer *cmd, SDL_GPUBuffer **vbuf, SDL_GPUBuffer **ibuf) {',
        'uint64_t upload_pending(SDL_GPUCommandBuffer *cmd, GeometryUpload &vertex, GeometryUpload &index) {')
    source = replace_once(source, '''    if (vbytes) {
        SDL_GPUBufferCreateInfo bi{SDL_GPU_BUFFERUSAGE_VERTEX, uint32_t(vbytes), 0};
        *vbuf = SDL_CreateGPUBuffer(dev, &bi);
        if (!*vbuf) out_of_gpu_memory(), *vbuf = SDL_CreateGPUBuffer(dev, &bi);
        if (*vbuf) { // otherwise this batch isn't drawn
            SDL_GPUTransferBufferLocation src{tb, uint32_t(vert_at)};
            SDL_GPUBufferRegion dst{*vbuf, 0, uint32_t(vbytes)};
            SDL_UploadToGPUBuffer(copy, &src, &dst, false);
        }
    }
    if (ibytes) {
        const uint32_t size = uint32_t(geometry_bytes - vbytes);
        SDL_GPUBufferCreateInfo info{SDL_GPU_BUFFERUSAGE_INDEX, size, 0};
        *ibuf = SDL_CreateGPUBuffer(dev, &info);
        if (!*ibuf) gpu_failure("index buffer allocation");
        const SDL_GPUTransferBufferLocation src{tb, uint32_t(vert_at + vbytes)};
        const SDL_GPUBufferRegion dst{*ibuf, 0, size};
        SDL_UploadToGPUBuffer(copy, &src, &dst, false);
    }''', '''    if (vbytes) {
        vertex = acquire_geometry_buffer(uint32_t(vbytes), false);
        if (!vertex.buffer) out_of_gpu_memory(), vertex = acquire_geometry_buffer(uint32_t(vbytes), false);
        if (vertex.buffer) { // otherwise this batch isn't drawn
            SDL_GPUTransferBufferLocation src{tb, uint32_t(vert_at)};
            SDL_GPUBufferRegion dst{vertex.buffer, 0, uint32_t(vbytes)};
            // The whole range read by this batch is overwritten. Cycling
            // preserves any backing buffer a previous batch is still using.
            SDL_UploadToGPUBuffer(copy, &src, &dst, vertex.pooled);
        }
    }
    if (ibytes) {
        const uint32_t size = uint32_t(geometry_bytes - vbytes);
        index = acquire_geometry_buffer(size, true);
        if (!index.buffer) gpu_failure("index buffer allocation");
        const SDL_GPUTransferBufferLocation src{tb, uint32_t(vert_at + vbytes)};
        const SDL_GPUBufferRegion dst{index.buffer, 0, size};
        SDL_UploadToGPUBuffer(copy, &src, &dst, index.pooled);
    }''')
    source = replace_once(source, '    return staging.transient ? total : 0;',
        '''    // A cycled bucket can allocate another backing buffer while busy.
    // Include its full capacity in the submission retirement budget.
    return (staging.transient ? total : 0) + (vertex.pooled ? vertex.capacity : 0) +
           (index.pooled ? index.capacity : 0);''')
    source = replace_once(source, '    SDL_GPUBuffer *vbuf = nullptr;\n    clear_fresh(cmd);',
        '    clear_fresh(cmd);')
    source = replace_once(source, '    SDL_GPUBuffer *ibuf = nullptr;\n    const auto temporary_uploads = upload_pending(cmd, &vbuf, &ibuf);',
        '''    GeometryUpload vertex, index;
    const auto temporary_uploads = upload_pending(cmd, vertex, index);
    auto *vbuf = vertex.buffer, *ibuf = index.buffer;''')
    return replace_once(source, '    if (vbuf) SDL_ReleaseGPUBuffer(dev, vbuf);\n    if (ibuf) SDL_ReleaseGPUBuffer(dev, ibuf);',
        '''    if (vbuf && !vertex.pooled) SDL_ReleaseGPUBuffer(dev, vbuf);
    if (ibuf && !index.pooled) SDL_ReleaseGPUBuffer(dev, ibuf);''')


def fixed_dense_indices(source):
    source = replace_once(source, '#include "pica.h"', '#include "pica.h"\n#include "pica_dense_index_table.h"\n#include <memory>')
    source = replace_once(source, '''        if (!legacy) draw_indices.resize(n);
        unique.clear();
        for (uint32_t i = 0; i < n; i++) {''', '''        static const bool fixed = std::getenv("SM3DL_FIXED_DENSE_INDICES") && !legacy;
        static const bool verify_fixed = std::getenv("SM3DL_TEST_DENSE_INDEX_PARITY") != nullptr;
        if (!legacy) draw_indices.resize(n);
        // Keep the 256 KiB scratch table lazy in diagnostic baseline runs.
        static std::unique_ptr<DenseIndexTable> table;
        unique.clear();
        if (fixed) {
            if (!table) table = std::make_unique<DenseIndexTable>();
            if (wide) table->gather<true>(indices, n, unique, draw_indices.data());
            else table->gather<false>(indices, n, unique, draw_indices.data());
            table->reset(unique);
        }
        static std::vector<uint32_t> verify_unique;
        if (fixed && verify_fixed) verify_unique.clear();
        auto &old_unique = fixed ? verify_unique : unique;
        for (uint32_t i = 0; (!fixed || verify_fixed) && i < n; i++) {''')
    source = replace_once(source, '''                slot[index] = int32_t(unique.size());
                unique.push_back(index);
            }
            if (!legacy) draw_indices[i] = uint16_t(slot[index]);
        }
        shaded.resize(unique.size());''', '''                slot[index] = int32_t(old_unique.size());
                old_unique.push_back(index);
            }
            if (fixed) {
                if (draw_indices[i] != uint16_t(slot[index])) fatal("Dense index mapping differs");
            } else if (!legacy) draw_indices[i] = uint16_t(slot[index]);
        }
        if (fixed && verify_fixed) {
            if (verify_unique != unique) fatal("Dense vertex source order differs");
            for (uint32_t index : verify_unique) slot[index] = -1;
        }
        shaded.resize(unique.size());''')
    return replace_once(source, '''        for (uint32_t index : unique) slot[index] = -1;
        phase(2);''', '''        if (!fixed) for (uint32_t index : unique) slot[index] = -1;
        phase(2);''')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('upstream', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    # Keep the main port's fixes without the old synthetic Vulkan midpoints.
    prepare(args.upstream, args.output, experimental_geometry=False)
    src = args.output / 'src'
    edit(src / 'loader.cpp', alon_loader)
    edit(src / 'video/gpu/gpu.cpp', lambda source: faster_texture_checks(faster_scanout_draws(alon_native_scanout(source))))
    edit(src / 'video/gpu/gpu.cpp', lambda source: replace_once(texture_options(source),
        'sm3dl::load_pack_texture(t.data, t.bytes, t.width, t.height, t.format, hd_pack_quality)',
        'sm3dl::load_pack_texture(t.data, t.bytes, t.width, t.height, t.format, hd_pack_quality,\n'
        '        fresh ? std::optional<uint64_t>{fingerprint} : std::nullopt)'))
    edit(src / 'video/gpu/gpu.cpp', lambda source: bound_upload_staging(protect_sampled_textures(vulkan_scheduling(source))))
    edit(src / 'video/gpu/gpu.cpp', lambda source: native_surface_scanout(overlap_gpu(indexed_gpu(lut_gpu(source)))))
    edit(src / 'video/gpu/gpu.cpp', lambda source: title_menu_gpu(lut_versions(source)))
    edit(src / 'video/gpu/gpu.cpp', batch_resize_readbacks)
    edit(src / 'video/gpu/gpu.cpp', vulkan_lighting_quaternions)
    edit(src / 'video/gpu/gpu.cpp', pooled_geometry_uploads)
    edit(src / 'frontend/settings.h', settings_fields)
    edit(src / 'frontend/settings.cpp', settings_options)
    edit(src / 'frontend/sdl.cpp', lambda source: reserve_frontend(frontend_options(source)))
    edit(src / 'frontend/sdl.cpp', lambda source: preserve_layout_width(title_menu_frontend(source)))
    edit(src / 'frontend/sdl.cpp', runtime_capture_details)
    edit(src / 'frontend/frontend.h', runtime_capture_header)
    edit(src / 'video/pica.cpp', reserve_pica)
    edit(src / 'video/pica.cpp', title_menu_pica)
    edit(src / 'video/pica.h', title_menu_header)
    edit(src / 'video/gpu/gpu.h', lambda source: source.replace('SDL_GPUTexture *top_frame(',
        'void remember_alon_top_buffer(uint32_t address);\nSDL_GPUTexture *top_frame(', 1))
    edit(src / 'hle/gsp.cpp', lambda source: gsp_command_queue(gsp_interrupt_queue(alon_gsp(source))))
    edit(src / 'hle/gsp.cpp', runtime_capture_scanout)
    edit(src / 'video/pica.cpp', coherent_pica_fast)
    edit(src / 'video/pica.cpp', direct_widescreen_lists)
    edit(src / 'video/pica.cpp', lambda source: indexed_pica(dense_indices(geometry_jobs(source))))
    edit(src / 'video/pica.cpp', lambda source: overlap_pica(paired_vertices(source)))
    edit(src / 'video/pica.cpp', fixed_dense_indices)
    edit(src / 'video/raster.cpp', lambda source: software_lighting_quaternions(software_visibility(source)))
    edit(src / 'video/texture.cpp', software_texture_coordinates)
    edit(src / 'video/gpu/gpu.h', lambda source: overlap_gpu_header(indexed_header(source)))
    edit(src / 'video/pica.cpp', lambda source: lut_pica(idempotent_lighting_writes(source)))
    edit(src / 'video/internal.h', lut_header)
    edit(src / 'video/pica.cpp', lambda source: replace_once(source,
        '    flush_draws(); // the GPU is done with this list once everything in it is drawn',
        '    flush_draws(); // send the recorded passes before completing the guest list\n'
        '    if (gpu::active()) gpu::end_list();'))
    edit(src / 'video/gpu/gpu.h', lambda source: replace_once(source, 'void begin_list();',
        'void end_list(); // submit outstanding passes on the recording thread\nvoid begin_list();'))
    edit(src / 'kernel/kernel.cpp', coherent_timer)


if __name__ == '__main__':
    main()
