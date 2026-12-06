#pragma once

#include <array>
#include <cstdint>

namespace sm3dl {
using GspCommand = std::array<std::uint32_t, 8>;
constexpr unsigned gsp_command_capacity = 15;
constexpr unsigned gsp_command_offset = 0x20;

// Copy and retire exactly one entry while holding the guest kernel lock.
// Running the command can release that lock, allowing a guest thread to
// enqueue more work. Never publish a stale index/count after it returns.
// Queue layout: https://docs.mikage.app/GSP_Shared_Memory/#command-queue-header
constexpr bool pop_gsp_command(std::uint8_t *queue, GspCommand &out) {
    const unsigned index = queue[0], count = queue[1];
    if (!count || index >= gsp_command_capacity || count > gsp_command_capacity) return false;
    const auto *entry = queue + gsp_command_offset + index * 0x20;
    for (unsigned i = 0; i != out.size(); ++i) {
        const auto *word = entry + 4 * i;
        out[i] = std::uint32_t(word[0]) | std::uint32_t(word[1]) << 8 |
                 std::uint32_t(word[2]) << 16 | std::uint32_t(word[3]) << 24;
    }
    queue[0] = static_cast<std::uint8_t>((index + 1) % gsp_command_capacity);
    queue[1] = static_cast<std::uint8_t>(count - 1);
    return true;
}

// Called with the guest kernel lock held. A nested TriggerCmdReqQueue can
// arrive while commands release it. It requests another pass instead of
// starting a second consumer, so commands and their IRQs stay ordered.
class GspQueueDrain {
    bool active = false;
    bool pending = false;

public:
    template <class Pass> constexpr void run(Pass pass) {
        if (active) {
            pending = true;
            return;
        }
        active = true;
        do {
            pending = false;
            pass();
        } while (pending);
        active = false;
    }
};
}
