#pragma once

#include <cstdint>

namespace sm3dl {
enum class GspIrqResult { queued, vblank_disabled, vblank_missed, completion_missed };

// GSP relay shared memory: the last 20 slots are reserved for non-LCD
// interrupts. A delayed guest still needs its GPU completion notifications.
// Register layout: https://www.3dbrew.org/wiki/GSP_Shared_Memory
constexpr GspIrqResult enqueue_gsp_interrupt(std::uint8_t *queue, std::uint8_t irq) {
    constexpr unsigned vblank_top = 2, vblank_bottom = 3;
    constexpr unsigned vblank_limit = 0x20, queue_capacity = 0x34;
    constexpr unsigned interrupts = 0xC;
    const unsigned count = queue[1];
    if (irq == vblank_top || irq == vblank_bottom) {
        if (queue[3] & 1) return GspIrqResult::vblank_disabled;
        if (count >= vblank_limit) {
            std::uint8_t *missed = queue + (irq == vblank_top ? 4 : 8);
            // Little-endian, wrapping 32-bit counter. Avoid unaligned loads.
            for (unsigned i = 0; i != 4; ++i)
                if (++missed[i] != 0) break;
            return GspIrqResult::vblank_missed;
        }
    } else if (count >= queue_capacity) {
        if (!queue[2]) queue[2] = 1;
        return GspIrqResult::completion_missed;
    }
    queue[interrupts + (queue[0] + count) % queue_capacity] = irq;
    queue[1] = static_cast<std::uint8_t>(count + 1);
    return GspIrqResult::queued;
}
}
