// Included after download_surface(). A layout/scale change discards the old
// PICA render targets, but the latest contents still belong to guest memory.
// Copy independent surfaces in a single submission, retaining the original
// blocking readback path when there is just one surface or allocation fails.
struct ResizeReadback {
    Surface *surface;
    SDL_GPUTexture *image;
    uint32_t offset;
};

bool download_resize_group(std::vector<ResizeReadback> &group, uint32_t bytes) {
    SDL_GPUTransferBufferCreateInfo tbi{SDL_GPU_TRANSFERBUFFERUSAGE_DOWNLOAD, bytes, 0};
    auto *transfer = SDL_CreateGPUTransferBuffer(dev, &tbi);
    if (!transfer) return false;
    const auto release = [&] {
        for (auto &entry : group) {
            if (entry.image && entry.image != entry.surface->tex) SDL_ReleaseGPUTexture(dev, entry.image);
            entry.image = nullptr;
        }
        SDL_ReleaseGPUTransferBuffer(dev, transfer);
    };
    for (auto &entry : group) {
        auto *s = entry.surface;
        if (s->width == s->tw && s->height == s->th) {
            entry.image = s->tex;
            continue;
        }
        SDL_GPUTextureCreateInfo small{};
        small.type = SDL_GPU_TEXTURETYPE_2D;
        small.format = SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM;
        small.usage = SDL_GPU_TEXTUREUSAGE_SAMPLER | SDL_GPU_TEXTUREUSAGE_COLOR_TARGET;
        small.width = s->width, small.height = s->height;
        small.layer_count_or_depth = small.num_levels = 1;
        entry.image = SDL_CreateGPUTexture(dev, &small);
        if (!entry.image) { release(); return false; }
    }

    const auto start = now_ns();
    list_hashes.clear();
    flush();
    submit_recorded_commands(); // preserve all recorded writes before copying their targets
    auto *cmd = SDL_AcquireGPUCommandBuffer(dev);
    if (!cmd) gpu_failure("resize readback command acquisition");
    for (auto &entry : group) {
        const auto *s = entry.surface;
        if (entry.image == s->tex) continue;
        SDL_GPUBlitInfo blit{};
        blit.source.texture = s->tex;
        blit.source.y = uint32_t(s->margin * s->scale);
        blit.source.w = s->tw;
        blit.source.h = s->height * uint32_t(s->scale);
        blit.destination.texture = entry.image;
        blit.destination.w = s->width;
        blit.destination.h = s->height;
        blit.load_op = SDL_GPU_LOADOP_DONT_CARE;
        blit.filter = SDL_GPU_FILTER_LINEAR;
        SDL_BlitGPUTexture(cmd, &blit);
    }
    auto *copy = SDL_BeginGPUCopyPass(cmd);
    for (const auto &entry : group) {
        const auto *s = entry.surface;
        SDL_GPUTextureRegion src{};
        src.texture = entry.image, src.w = s->width, src.h = s->height, src.d = 1;
        SDL_GPUTextureTransferInfo dst{transfer, entry.offset, s->width, s->height};
        SDL_DownloadFromGPUTexture(copy, &src, &dst);
    }
    SDL_EndGPUCopyPass(copy);
    auto *fence = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!fence) gpu_failure("resize readback submission");
    if (!SDL_WaitForGPUFences(dev, true, &fence, 1)) gpu_failure("resize readback wait");
    SDL_ReleaseGPUFence(dev, fence);
    const auto *mapped = static_cast<const uint8_t *>(SDL_MapGPUTransferBuffer(dev, transfer, false));
    if (!mapped) gpu_failure("resize readback mapping");

    static const bool verify = std::getenv("SM3DL_VERIFY_DISPLAY_READBACKS") != nullptr;
    static const bool trace = std::getenv("SM3DL_TRACE_DISPLAY_REBUILDS") != nullptr;
    std::vector<uint8_t> reference;
    unsigned verified = 0;
    for (const auto &entry : group) {
        auto *s = entry.surface;
        if (uint8_t *guest = phys(s->addr, s->bytes())) {
            if (verify) {
                download_surface(s);
                reference.assign(guest, guest + s->bytes());
            }
            const auto *rgba = mapped + entry.offset;
            const auto w = s->width, h = s->height, bpp = s->bpp();
            for (uint32_t y = 0; y < h; ++y) for (uint32_t x = 0; x < w; ++x) {
                const uint8_t *p = rgba + (size_t(y)*w+x)*4;
                fb_encode(s->format, {p[0], p[1], p[2], p[3]}, guest + tiled_index(x, y, w)*bpp);
            }
            if (verify) {
                if (std::memcmp(reference.data(), guest, reference.size()))
                    fatal("Vulkan resize: batched readback differs at %08x", s->addr);
                ++verified;
            }
        }
        s->drawn = false;
        s->guest_hash = guest_hash(*s);
    }
    SDL_UnmapGPUTransferBuffer(dev, transfer);
    release();
    readbacks.fetch_add(int(group.size()), std::memory_order_relaxed);
    costs.downloads += group.size(), costs.download_ns += now_ns() - start;
    if (trace) LOG("graphics: resize readback batch %zu surfaces, 1 wait, verified %u", group.size(), verified);
    return true;
}

void preserve_resize_surfaces() {
    static const bool sequential = std::getenv("SM3DL_GPU_SEQUENTIAL_DISPLAY_READBACKS") != nullptr;
    static const bool trace = std::getenv("SM3DL_TRACE_DISPLAY_REBUILDS") != nullptr;
    constexpr uint32_t limit = 8u << 20; // bound simultaneous temporary texture/staging allocations
    unsigned read_count = 0, wait_count = 0;
    const auto start = trace ? now_ns() : 0;
    std::vector<ResizeReadback> group;
    uint32_t bytes = 0;
    const auto finish = [&] {
        if (group.size() > 1 && download_resize_group(group, bytes)) ++wait_count;
        else for (auto &entry : group) download_surface(entry.surface), ++wait_count;
        read_count += unsigned(group.size());
        group.clear();
        bytes = 0;
    };
    for (const auto &owned : surfaces) {
        auto *s = owned.get();
        if (s->depth || !s->drawn || s->reload) continue;
        // Guest byte ranges describe the tiled writes exactly only when
        // both dimensions contain whole tiles. Keep the legacy ordering
        // for surfaces whose tiles are not rectangular in memory.
        const bool tiled_extent = ((s->width | s->height) & 7u) == 0;
        // A write to an alias can make a later surface obsolete. Commit
        // earlier overlapping writes before testing the later guest hash.
        const bool alias = std::any_of(group.begin(), group.end(), [s](const auto &entry) {
            const auto *earlier = entry.surface;
            return s->addr < uint64_t(earlier->addr) + earlier->bytes() &&
                   earlier->addr < uint64_t(s->addr) + s->bytes();
        });
        if (alias || !tiled_extent) finish();
        if (overwritten(s)) continue;
        const uint64_t size = uint64_t(s->width)*s->height*4;
        if (sequential || !tiled_extent || size > limit) {
            finish();
            download_surface(s);
            ++read_count, ++wait_count;
            continue;
        }
        uint32_t offset = (bytes + 255u) & ~255u;
        if (group.size() == 8 || offset + size > limit) { finish(); offset = 0; }
        group.push_back({s, nullptr, offset});
        bytes = offset + uint32_t(size);
    }
    finish();
    if (trace && read_count) LOG("graphics: preserved resize surfaces %u, waits %u, %.3f ms",
                                read_count, wait_count, double(now_ns() - start) / 1e6);
}
