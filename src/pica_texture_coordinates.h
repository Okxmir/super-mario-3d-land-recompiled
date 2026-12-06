#pragma once

#include <algorithm>

namespace sm3dl {
// Textures have positive extents. For powers of two, this also reproduces
// positive modulo for negative coordinates without a signed division.
constexpr int positive_texture_mod(int value, int extent) {
    const unsigned size = static_cast<unsigned>(extent);
    if ((size & (size - 1)) == 0) return int(static_cast<unsigned>(value) & (size - 1));
    const int remainder = value % extent;
    return remainder < 0 ? remainder + extent : remainder;
}

// -1 denotes a border sample; all other values are valid texel coordinates.
constexpr int pica_texture_axis(int value, int extent, unsigned mode) {
    if ((mode & 3) == 1 && (value < 0 || value >= extent)) return -1;
    switch (mode & 7) {
    case 2:
    case 6:
    case 7: return positive_texture_mod(value, extent);
    case 3: {
        const int phase = positive_texture_mod(value, 2 * extent);
        return phase < extent ? phase : 2 * extent - 1 - phase;
    }
    default: return std::clamp(value, 0, extent - 1);
    }
}
}
