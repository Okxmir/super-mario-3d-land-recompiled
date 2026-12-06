// Small, frequent uploads can cycle without inheriting the size of a rare HD
// upload. Large batches use exact-sized staging released after encoding.
struct UploadStaging {
    SDL_GPUTransferBuffer *buffer = nullptr;
    bool transient = false;
};

UploadStaging allocate_transient_upload(size_t bytes) {
    if (bytes > UINT32_MAX) return {};
    SDL_GPUTransferBufferCreateInfo info{SDL_GPU_TRANSFERBUFFERUSAGE_UPLOAD, uint32_t(bytes), 0};
    return {SDL_CreateGPUTransferBuffer(dev, &info), true};
}

UploadStaging acquire_upload_staging(size_t bytes) {
    if (bytes > UINT32_MAX) return {};
    constexpr uint32_t bucket_sizes[] = {64u << 10, 256u << 10, 1u << 20};
    static SDL_GPUTransferBuffer *pools[std::size(bucket_sizes)]{};
    for (size_t i = 0; i < std::size(bucket_sizes); ++i) {
        if (bytes > bucket_sizes[i]) continue;
        auto *&pool = pools[i];
        if (!pool) {
            SDL_GPUTransferBufferCreateInfo info{SDL_GPU_TRANSFERBUFFERUSAGE_UPLOAD, bucket_sizes[i], 0};
            pool = SDL_CreateGPUTransferBuffer(dev, &info);
        }
        if (pool) return {pool, false};
        break; // try an exact-size allocation if even this pool failed
    }
    return allocate_transient_upload(bytes);
}

uint8_t *map_upload_staging(size_t bytes, UploadStaging &staging) {
    if (!staging.buffer) return nullptr;
    auto *map = static_cast<uint8_t *>(SDL_MapGPUTransferBuffer(dev, staging.buffer, !staging.transient));
    if (map || staging.transient) return map;

    // Cycling a busy pool can require allocating a whole new bucket. A
    // smaller, dedicated buffer can still fit and keeps this batch intact.
    // Do not touch the pooled buffer: recorded commands may still use it.
    staging = allocate_transient_upload(bytes);
    if (!staging.buffer) return nullptr;
    map = static_cast<uint8_t *>(SDL_MapGPUTransferBuffer(dev, staging.buffer, false));
    if (map && std::getenv("SM3DL_TRACE_UPLOAD_MEMORY"))
        LOG("gpu: recovered pooled staging map with %llu-byte temporary upload",
            (unsigned long long)bytes);
    return map;
}

struct GeometryUpload {
    SDL_GPUBuffer *buffer = nullptr;
    uint32_t capacity = 0;
    bool pooled = false;
};

struct GeometryPool {
    SDL_GPUBuffer *buckets[3]{};
};

GeometryUpload acquire_geometry_buffer(uint32_t bytes, bool index) {
    static const bool enabled = std::getenv("SM3DL_GPU_GEOMETRY_POOL") != nullptr;
    static const bool trace = std::getenv("SM3DL_TRACE_GEOMETRY_POOL") != nullptr;
    static GeometryPool pools[2];
    static unsigned uploads = 0, reused = 0, allocations = 0;
    static uint64_t alloc_ns = 0;
    constexpr uint32_t capacities[2][3] = {
        {64u << 10, 256u << 10, 1u << 20},
        {16u << 10, 64u << 10, 256u << 10}
    };
    const SDL_GPUBufferUsageFlags usage = index ? SDL_GPU_BUFFERUSAGE_INDEX : SDL_GPU_BUFFERUSAGE_VERTEX;
    const auto make = [usage](uint32_t capacity) {
        SDL_GPUBufferCreateInfo info{usage, capacity, 0};
        return SDL_CreateGPUBuffer(dev, &info);
    };
    const auto report = [&](GeometryUpload upload) {
        if (trace && uploads % 256 == 0)
            LOG("geometry uploads: %u buffers, %u reused, %u allocated in %.3f ms",
                uploads, reused, allocations, double(alloc_ns) / 1e6);
        return upload;
    };
    if (trace) ++uploads;
    if (enabled) {
        for (size_t i = 0; i < std::size(capacities[0]); ++i) {
            const uint32_t capacity = capacities[index][i];
            if (bytes > capacity) continue;
            auto *&bucket = pools[index].buckets[i];
            if (bucket) {
                if (trace) ++reused;
            } else {
                const auto t0 = trace ? now_ns() : 0;
                bucket = make(capacity);
                if (trace) ++allocations, alloc_ns += now_ns() - t0;
            }
            if (bucket) return report({bucket, capacity, true});
            break;
        }
    }
    const auto t0 = trace ? now_ns() : 0;
    auto *buffer = make(bytes);
    if (trace) ++allocations, alloc_ns += now_ns() - t0;
    return report({buffer, bytes, false});
}
