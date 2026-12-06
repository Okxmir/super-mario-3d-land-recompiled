#pragma once

#include <algorithm>
#include <cstdint>

namespace sm3dl {

// Measures successful SDL presents and top-screen images submitted to them.
// Neither count represents physical monitor scanouts.
struct PresentationSample {
    uint64_t ns = 0;
    uint64_t longest_present_ns = 0;
    uint64_t longest_top_gap_ns = 0;
    uint64_t presents = 0;
    uint64_t top_images = 0;
    uint64_t replaced_top_images = 0;
    uint64_t top_gaps = 0;
    uint64_t late_top_gaps = 0;
};

class PresentationTiming {
    static constexpr uint64_t window_ns = 5'000'000'000ull;
    uint64_t since = 0;
    uint64_t last_top_ns = 0;
    uint64_t last_top_serial = 0;
    PresentationSample current;
    PresentationSample previous;

public:
    // Returns true whenever a new reporting window has been completed.
    bool sample(uint64_t now, uint64_t call_ns, bool succeeded, uint64_t top_serial, unsigned fps) {
        if (!since) {
            since = now;
            if (succeeded && top_serial) last_top_serial = top_serial, last_top_ns = now;
            return false;
        }
        current.ns = now - since;
        current.longest_present_ns = std::max(current.longest_present_ns, call_ns);
        if (succeeded) {
            ++current.presents;
            if (top_serial > last_top_serial) {
                ++current.top_images;
                if (last_top_serial) current.replaced_top_images += top_serial - last_top_serial - 1;
                if (last_top_ns) {
                    const uint64_t gap = now - last_top_ns;
                    const uint64_t late_ns = fps == 60 ? 25'000'000 : 50'000'000;
                    ++current.top_gaps;
                    current.late_top_gaps += gap > late_ns;
                    current.longest_top_gap_ns = std::max(current.longest_top_gap_ns, gap);
                }
                last_top_serial = top_serial;
                last_top_ns = now;
            }
        }
        if (current.ns < window_ns) return false;
        previous = current;
        current = {};
        since = now;
        return true;
    }

    const PresentationSample &recent() const {
        return previous.ns ? previous : current;
    }
};

} // namespace sm3dl
