// Observe native lower-screen draws before either renderer transforms them.
struct CourseTouchScan {
    sm3dl::CourseHudBounds bounds;
    unsigned parts = 0, pause_rows = 0, native_course_rows = 0, native_map_rows = 0, vertex_count = 0;
    bool tracking = false, pause_dialog = false, was_paused = false;
    bool native_dialog = false;
    std::atomic<bool> native_pause{false};
    sm3dl::CourseTouchReadiness readiness;

    void begin() {
        const unsigned count = regs[VERTEX_COUNT];
        tracking = count >= 3 && count <= 48 && regs[BLEND_FUNC] == 0x76760000 &&
                   f24(regs[VIEWPORT_WIDTH]) == 120 && f24(regs[VIEWPORT_HEIGHT]) == 160;
        vertex_count = 0;
        if (tracking) bounds = {};
    }

    void add(const Vertex &vertex) {
        const float *p = vertex.a + POS;
        if (!(p[3] > 0)) {
            tracking = false;
            return;
        }
        bounds.add(p[0], p[1], p[3]);
        ++vertex_count;
    }

    void end() {
        if (!tracking || vertex_count < 6 || vertex_count > 48) return;
        tracking = false;
        const unsigned width = regs[TEX0_DIM] >> 16, height = regs[TEX0_DIM] & 0xffff;
        if (width == 16 && height == 64 && vertex_count == 12) {
            const auto row = bounds.pause_row(), map_row = bounds.map_pause_row();
            pause_rows |= row;
            if (!gpu::active() && (row || map_row) && sm3dl::pause_button_texture(button_hash())) {
                native_course_rows |= row;
                native_map_rows |= map_row;
            }
        }
        if (was_paused && width == 16 && height == 16 && vertex_count == 24 &&
            bounds.left <= 4 && bounds.right >= 316)
            pause_dialog = true;
        if (!gpu::active() && native_pause.load(std::memory_order_relaxed) &&
            width == 16 && height == 16 && vertex_count == 24 && bounds.left <= 4 && bounds.right >= 316 &&
            sm3dl::pause_dialog_texture(button_hash()))
            native_dialog = true;
        parts |= bounds.hud_part(width, height);
    }

    static uint64_t button_hash() {
        const auto texture = load_texture(0);
        return texture.data ? sm3dl::texture_hash(reinterpret_cast<const char *>(texture.data), texture.bytes) : 0;
    }

    void publish() {
        was_paused = pause_rows == 7 || pause_dialog;
        readiness.publish(sm3dl::is_course_hud(parts), was_paused);
        native_pause.store(native_course_rows == 7 || native_map_rows == 3 || native_dialog, std::memory_order_relaxed);
        parts = pause_rows = native_course_rows = native_map_rows = 0;
        pause_dialog = native_dialog = false;
    }
} course_touch_scan;
