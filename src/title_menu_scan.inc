// Shared by the Vulkan and software render paths. Inspect only native lower
// LCD draws and identify the stock assets before HD textures are substituted.
struct TitleMenuScan {
    std::atomic<sm3dl::TitlePanel> panel{sm3dl::TitlePanel::None};
    unsigned tags = 0;
    std::vector<sm3dl::TitleMenuTexture> seen;
    std::string report;
    const bool trace = std::getenv("SM3DL_LAB_TITLE_TRACE") != nullptr;

    void observe() {
        if (!(regs[TEX_CONFIG] & 1)) return;
        const uint32_t dims = regs[TEX0_DIM];
        if (!trace && std::none_of(sm3dl::title_menu_textures.begin(), sm3dl::title_menu_textures.end(),
                                   [dims](auto entry) { return dims == entry.dimensions; })) return;
        const auto t = load_texture(0);
        if (!t.data) return;
        const uint64_t sig = texture_signature(t);
        for (auto entry : sm3dl::title_menu_textures)
            if (entry.dimensions == dims && entry.signature == sig) tags |= entry.tag;
        if (trace && seen.size() < 80 && std::none_of(seen.begin(), seen.end(), [sig](auto entry) {
            return entry.signature == sig;
        })) seen.push_back({dims, sig, 0});
    }

    void publish() {
        panel.store(sm3dl::title_panel_from_tags(tags), std::memory_order_relaxed);
        tags = 0;
        if (!trace) return;
        report.clear();
        for (auto entry : seen) {
            char buf[40];
            std::snprintf(buf, sizeof buf, "%ux%u=%016llx ", entry.dimensions >> 16,
                          entry.dimensions & 0xffff, (unsigned long long)entry.signature);
            report += buf;
        }
        seen.clear();
    }
} title_menu_scan;
