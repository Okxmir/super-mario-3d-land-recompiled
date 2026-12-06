#include "pica_fog_identity.h"

#include <algorithm>
#include <array>
#include <cstdio>

int main() {
    constexpr uint32_t identity = 0x7ffu << 13;
    static_assert(sm3dl::pica_fog_entry_is_identity(identity));
    static_assert(sm3dl::pica_fog_entry_is_identity(0x9a000000u | identity));
    static_assert(!sm3dl::pica_fog_entry_is_identity(0));
    static_assert(!sm3dl::pica_fog_entry_is_identity(identity - (1u << 13)));
    static_assert(!sm3dl::pica_fog_entry_is_identity(identity | 0x1fffu)); // signed slope -1
    static_assert(!sm3dl::pica_fog_entry_is_identity(identity | 1));
    std::array<uint32_t, sm3dl::pica_fog_entries> lut{};
    unsigned count = sm3dl::pica_fog_entries;
    for (auto &entry : lut) sm3dl::replace_pica_fog_entry(entry, identity, count);
    if (count != 0) return 1;
    // Overwrite a valid identity entry twice, then restore it with unused bits set.
    sm3dl::replace_pica_fog_entry(lut.back(), identity | 0x1000u, count);
    sm3dl::replace_pica_fog_entry(lut.back(), 0, count);
    if (count != 1) return 2;
    sm3dl::replace_pica_fog_entry(lut.back(), 0xff000000u | identity, count);
    if (count != 0) return 3;

    uint32_t state = 0x43612653;
    for (unsigned i = 0; i < 10'000; ++i) {
        state = state * 1664525u + 1013904223u;
        const auto value = state & 0x80000000u ? identity | (state & 0xff000000u) : state;
        sm3dl::replace_pica_fog_entry(lut[(state >> 17) & 127], value, count);
        const auto scan = std::count_if(lut.begin(), lut.end(), [](uint32_t e) {
            return !sm3dl::pica_fog_entry_is_identity(e);
        });
        if (count != scan) return 4;
    }
    std::puts("PICA identity fog: reset, overwrite, identity/non-identity transitions and 10000 mixed writes OK");
}
