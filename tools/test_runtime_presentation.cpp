#include "runtime_presentation.h"
#include <cstdio>

int main() {
    sm3dl::PresentationTiming timing;
    constexpr uint64_t ms = 1'000'000;
    timing.sample(ms, 2 * ms, true, 10, 60);
    timing.sample(17 * ms, ms, true, 11, 60);
    timing.sample(21 * ms, 4 * ms, false, 12, 60);
    timing.sample(35 * ms, ms, true, 13, 60); // frame 12 was replaced, not presented
    timing.sample(41 * ms, 2 * ms, true, 13, 60); // bottom-screen/UI redraw only
    timing.sample(68 * ms, 3 * ms, true, 14, 60);
    const auto &early = timing.recent();
    if (early.ns != 67 * ms || early.presents != 4 || early.top_images != 3 ||
        early.replaced_top_images != 1 || early.top_gaps != 3 || early.late_top_gaps != 1 ||
        early.longest_top_gap_ns != 33 * ms || early.longest_present_ns != 4 * ms) return 1;
    if (!timing.sample(5001 * ms, ms, true, 14, 60)) return 2;
    if (timing.recent().ns != 5000 * ms || timing.recent().presents != 5) return 3;
    if (timing.sample(5010 * ms, ms, true, 15, 60) || timing.recent().top_images != 3) return 4;
    sm3dl::PresentationTiming original;
    original.sample(ms, ms, true, 1, 30);
    original.sample(34 * ms, ms, true, 2, 30);
    original.sample(84 * ms, ms, true, 3, 30);
    original.sample(135 * ms, ms, true, 4, 30);
    if (original.recent().late_top_gaps != 1 || original.recent().top_images != 3) return 5;
    std::puts("Presentation diagnostic counts passed");
    return 0;
}
