#include "gsp_interrupt_queue.h"
#include "gsp_command_queue.h"

#include <array>
#include <cstdio>

namespace {
using sm3dl::GspIrqResult;
using sm3dl::enqueue_gsp_interrupt;

constexpr bool verify_relay() {
    std::array<std::uint8_t, 0x40> q{};
    const auto post = [&](unsigned irq) {
        return enqueue_gsp_interrupt(q.data(), static_cast<std::uint8_t>(irq));
    };
    q[0] = 50;
    for (unsigned i = 0; i != 32; ++i)
        if (post(2 + (i % 2)) != GspIrqResult::queued) return false;
    if (q[1] != 32 || q[0xC + 50] != 2 || q[0xC + 51] != 3 || q[0xC] != 2) return false;

    q[4] = 255;
    if (post(2) != GspIrqResult::vblank_missed || post(3) != GspIrqResult::vblank_missed) return false;
    if (q[1] != 32 || q[2] != 0 || q[4] != 0 || q[5] != 1 || q[8] != 1) return false;
    q[3] = 1;
    if (post(2) != GspIrqResult::vblank_disabled || q[4] != 0 || q[5] != 1) return false;
    for (unsigned i = 0; i != 20; ++i)
        if (post(4 + (i % 3)) != GspIrqResult::queued) return false;
    if (q[1] != 52 || q[2] != 0 || q[0xC + 30] != 4) return false;
    if (post(6) != GspIrqResult::completion_missed || q[1] != 52 || q[2] != 1) return false;
    q[2] = 7;
    if (post(6) != GspIrqResult::completion_missed || q[2] != 7) return false;

    q[1] = 0;
    return post(3) == GspIrqResult::vblank_disabled && q[1] == 0;
}

static_assert(verify_relay());

constexpr bool verify_commands() {
    using namespace sm3dl;
    std::array<std::array<std::uint8_t, 0x200>, 2> queues{};
    const auto push = [&](unsigned q, std::uint8_t opcode, std::uint8_t param) {
        auto &ring = queues[q];
        const unsigned slot = (ring[0] + ring[1]) % gsp_command_capacity;
        ring[gsp_command_offset + slot * 0x20] = opcode;
        ring[gsp_command_offset + slot * 0x20 + 31] = param;
        ++ring[1];
    };
    queues[1][0] = 14;
    push(1, 1, 0xAA);
    push(1, 3, 0x55);
    GspQueueDrain drain;
    std::array<std::uint32_t, 4> opcodes{}, params{};
    unsigned seen = 0, passes = 0, reentries = 0;
    bool popped_before_work = false;
    drain.run([&] {
        ++passes;
        for (unsigned i = 0; i != queues.size(); ++i) {
            GspCommand command{};
            while (pop_gsp_command(queues[i].data(), command)) {
                if (seen == opcodes.size()) break;
                opcodes[seen] = command.front();
                params[seen++] = command.back();
                if (seen == 1) {
                    popped_before_work = queues[1][0] == 0 && queues[1][1] == 1;
                    // Model other guest threads adding work while the
                    // command list executes with the kernel lock released.
                    push(1, 4, 0x22);
                    push(0, 0, 0x11); // queue zero was already scanned
                    drain.run([&] { ++reentries; });
                }
            }
        }
    });
    if (!popped_before_work || reentries || passes != 2 || seen != 4) return false;
    if (opcodes != std::array<std::uint32_t, 4>{1, 3, 4, 0} ||
        params != std::array<std::uint32_t, 4>{0xAA000000, 0x55000000, 0x22000000, 0x11000000}) return false;
    if (queues[0][0] != 1 || queues[0][1] || queues[1][0] != 2 || queues[1][1]) return false;
    GspCommand command{};
    queues[0][1] = 16;
    if (pop_gsp_command(queues[0].data(), command) || queues[0][1] != 16) return false;
    queues[0][1] = 1;
    queues[0][0] = 15;
    return !pop_gsp_command(queues[0].data(), command) && queues[0][0] == 15;
}

static_assert(verify_commands());
}

int main() {
    if (!verify_relay() || !verify_commands()) return 1;
    std::puts("GSP interrupt ring wraparound, VBlank limits and completion reserve verified.");
    std::puts("GSP command dequeue ordering, in-flight enqueues and nested triggers verified.");
}
