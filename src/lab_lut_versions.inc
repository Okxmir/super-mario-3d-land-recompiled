// Optional lab cache: immutable copies of recurring PICA light/fog tables.
// Draws in the CPU batch can bind different copies. Updating the guest's
// current table therefore does not require submitting the earlier draws.
// Enabled on the shipping Vulkan path; the opt-out supports A/B diagnostics.
constexpr bool lab_lut_default = true;
const bool lab_lut_versions_enabled = [] {
    const char *value = std::getenv("SM3DL_LAB_LUT_VERSIONS");
    return value ? std::strcmp(value, "1") == 0 : lab_lut_default;
}();
const bool lab_lut_lru_enabled = [] {
    const char *value = std::getenv("SM3DL_LAB_LUT_LRU");
    return value ? std::strcmp(value, "1") == 0 : lab_lut_default;
}();

size_t lab_lut_capacity() {
    // A smaller budget makes eviction and the pinned-table fallback
    // testable with an ordinary replay. The fixed-cache control is unchanged.
    if (lab_lut_lru_enabled) {
        if (const char *value = std::getenv("SM3DL_LAB_LUT_CAP")) {
            char *end = nullptr;
            const auto n = std::strtoul(value, &end, 10);
            if (end != value && !*end && n >= 4 && n <= 128) return size_t(n);
        }
    }
    return 128;
}

SDL_GPUTexture *lab_upload_lut_version() {
    constexpr uint32_t bytes = 25 * 256 * 2 * sizeof(float);
    const SDL_GPUTransferBufferCreateInfo info{SDL_GPU_TRANSFERBUFFERUSAGE_UPLOAD, bytes, 0};
    auto *staging = SDL_CreateGPUTransferBuffer(dev, &info);
    if (!staging) return nullptr;
    auto *pixels = static_cast<float *>(SDL_MapGPUTransferBuffer(dev, staging, false));
    if (!pixels) {
        SDL_ReleaseGPUTransferBuffer(dev, staging);
        return nullptr;
    }
    // These are the same conversions as update_luts(), including its signs.
    for (unsigned t = 0; t < 24; ++t) {
        for (unsigned i = 0; i < 256; ++i) {
            const uint32_t e = lighting_lut[t][i];
            const float diff = float((e >> 12) & 0x7ff) / 2047.0f;
            pixels[(t * 256 + i) * 2] = float(e & 0xfff) / 4095.0f;
            pixels[(t * 256 + i) * 2 + 1] = (e >> 23) & 1 ? -diff : diff;
        }
    }
    for (unsigned i = 0; i < 128; ++i) {
        const uint32_t e = fog_lut[i];
        pixels[(24 * 256 + i) * 2] = float((e >> 13) & 0x7ff) / 2047.0f;
        pixels[(24 * 256 + i) * 2 + 1] = float(int32_t(e << 19) >> 19) / 2047.0f;
    }
    std::fill_n(pixels + (24 * 256 + 128) * 2, 256, 0.0f);
    SDL_UnmapGPUTransferBuffer(dev, staging);
    // This cache copy is optional. The ordinary LUT can still service the draw
    // if the driver refuses a new texture.
    auto *table = try_make_texture(256, 25, SDL_GPU_TEXTUREFORMAT_R32G32_FLOAT, SDL_GPU_TEXTUREUSAGE_SAMPLER, 1);
    if (!table) {
        SDL_ReleaseGPUTransferBuffer(dev, staging);
        return nullptr;
    }
    // Keep an immutable table's initial upload separate from the recorded
    // scene work. Recording this upload with the HD render work could show
    // incorrect fog across frames (the orange terrain at the start of S1-1).
    // This boundary is only on a cache miss; hits still do not flush a batch.
    submit_recorded_commands();
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
    if (!cmd) {
        SDL_ReleaseGPUTransferBuffer(dev, staging);
        SDL_ReleaseGPUTexture(dev, table);
        return nullptr;
    }
    SDL_GPUCopyPass *copy = SDL_BeginGPUCopyPass(cmd);
    SDL_GPUTextureTransferInfo src{staging, 0, 256, 25};
    SDL_GPUTextureRegion dst{};
    dst.texture = table, dst.w = 256, dst.h = 25, dst.d = 1;
    SDL_UploadToGPUTexture(copy, &src, &dst, false);
    SDL_EndGPUCopyPass(copy);
    // SDL retains the upload buffer reference after recording the copy.
    SDL_ReleaseGPUTransferBuffer(dev, staging);
    submit_now(cmd, bytes);
    return table;
}

SDL_GPUTexture *lab_lut_version(bool lighting, bool fog) {
    if (!lab_lut_versions_enabled || !(lighting || fog)) return nullptr;
    struct Version {
        uint64_t hash;
        SDL_GPUTexture *texture;
        uint64_t last_use;
        std::array<uint32_t, 24 * 256> lights;
        std::array<uint32_t, 128> fog;
    };
    static std::vector<Version> cache;
    static Version *last = nullptr; // reserve the entire budget before appending
    static std::array<uint64_t, 24> versions, hashes;
    static std::array<uint32_t, 128> fog_entries;
    static bool initialized;
    static uint64_t fog_hash, uses, uploads, evictions, fallbacks;
    static uint64_t failed_upload_frame = ~uint64_t{0};
    static const size_t capacity = lab_lut_capacity();
    static const bool trace = std::getenv("SM3DL_LAB_LUT_VERSION_TRACE") != nullptr;
    const uint64_t use = lab_lut_lru_enabled ? ++uses : 0;
    bool changed = !initialized;
    if (!initialized || std::memcmp(fog_entries.data(), fog_lut, sizeof fog_lut)) {
        changed = true;
        std::memcpy(fog_entries.data(), fog_lut, sizeof fog_lut);
        fog_hash = hash_bytes(reinterpret_cast<const uint8_t *>(fog_lut), sizeof fog_lut);
    }
    uint64_t hash = fog_hash;
    for (unsigned row = 0; row < 24; ++row) {
        if (!initialized || versions[row] != lighting_row_version[row]) {
            changed = true;
            versions[row] = lighting_row_version[row];
            hashes[row] = hash_bytes(reinterpret_cast<const uint8_t *>(lighting_lut[row]), sizeof lighting_lut[row]);
        }
        hash = (hash ^ hashes[row]) * 1099511628211ull;
    }
    initialized = true;
    if (!changed && last) {
        last->last_use = use;
        return last->texture;
    }
    // In LRU mode, retry a previous fallback once pending draws have been
    // flushed, even if this material's table did not change again.
    if (!changed && !lab_lut_lru_enabled) return nullptr;
    for (Version &v : cache) {
        if (v.hash == hash &&
            !std::memcmp(v.lights.data(), lighting_lut, sizeof lighting_lut) &&
            !std::memcmp(v.fog.data(), fog_lut, sizeof fog_lut)) {
            v.last_use = use;
            last = &v;
            return v.texture;
        }
    }
    const auto fallback = [&](const char *reason) -> SDL_GPUTexture * {
        last = nullptr;
        ++fallbacks;
        if (trace && !(fallbacks & (fallbacks - 1)))
            LOG("LUT original-path fallbacks: %llu (capacity %zu, last reason: %s)",
                (unsigned long long)fallbacks, capacity, reason);
        return nullptr;
    };
    // Leave existing immutable copies usable, but don't try to allocate a
    // new one on every draw until the GPU has had a chance to release work.
    if (failed_upload_frame == use_clock) {
        last = nullptr; // the current key didn't match the previous fast-path entry
        return nullptr;
    }
    Version *victim = nullptr;
    if (cache.size() == capacity) {
        // SDL owns references in already encoded command buffers. DrawRec
        // doesn't until flush, so every currently queued draw pins its table.
        // Also bound the outstanding deferred releases within a guest list.
        if (!lab_lut_lru_enabled) return fallback("fixed cache full");
        if (retiring_textures.size() >= 256) return fallback("retirement budget");
        for (Version &v : cache) {
            if ((victim && victim->last_use <= v.last_use) || cur.light_table == v.texture) continue;
            if (std::any_of(batch.begin(), batch.end(), [&](const DrawRec &draw) {
                    return draw.light_table == v.texture;
                })) continue;
            victim = &v;
        }
        if (!victim) return fallback("all tables pinned by draws");
    }
    SDL_GPUTexture *texture = lab_upload_lut_version();
    if (!texture) {
        failed_upload_frame = use_clock;
        return fallback("upload/allocation");
    }
    if (victim) {
        retire_sampled_texture(victim->texture);
        ++evictions;
    } else {
        if (cache.empty()) cache.reserve(capacity);
        victim = &cache.emplace_back();
    }
    Version &v = *victim;
    v.hash = hash;
    v.texture = texture;
    v.last_use = use;
    last = &v;
    std::memcpy(v.lights.data(), lighting_lut, sizeof lighting_lut);
    std::memcpy(v.fog.data(), fog_lut, sizeof fog_lut);
    ++uploads;
    if (trace && (!evictions || !(evictions & (evictions - 1))))
        LOG("LUT cache: %zu / %zu tables, %llu uploads, %llu evictions",
            cache.size(), capacity, (unsigned long long)uploads, (unsigned long long)evictions);
    return texture;
}
