#pragma once

#include <cstdint>

namespace sm3dl {

inline constexpr unsigned pica_fog_entries = 128;

// GPU fog mixes depth-indexed factor * incoming with (1 - factor) * fog RGB.
// An encoded base of 2047 and a signed slope of zero are exactly 1.0 at
// every point in the bin. Bits 24-31 don't participate in either decode.
constexpr bool pica_fog_entry_is_identity(uint32_t entry) {
    return (entry & 0x00ffffffu) == (0x7ffu << 13);
}

// The register holds the whole table, but its identity status changes only
// on writes. Don't scan 128 entries for every transparent or opaque draw.
constexpr void replace_pica_fog_entry(uint32_t &entry, uint32_t value, unsigned &non_identity) {
    const bool old_identity = pica_fog_entry_is_identity(entry);
    const bool new_identity = pica_fog_entry_is_identity(value);
    if (old_identity != new_identity) {
        if (new_identity) --non_identity;
        else ++non_identity;
    }
    entry = value;
}

} // namespace sm3dl
