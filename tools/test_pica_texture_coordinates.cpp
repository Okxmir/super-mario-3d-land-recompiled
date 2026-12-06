#include "pica_texture_coordinates.h"

#include <array>
#include <cstdio>

namespace {
// Use the original formulas (including the second modulo) as the oracle.
constexpr int reference(int value, int extent, unsigned mode) {
    if ((mode & 3) == 1 && (value < 0 || value >= extent)) return -1;
    switch (mode & 7) {
    case 2:
    case 6:
    case 7: return ((value % extent) + extent) % extent;
    case 3: {
        const int p = ((value % (2 * extent)) + 2 * extent) % (2 * extent);
        return p < extent ? p : 2 * extent - 1 - p;
    }
    default: return std::clamp(value, 0, extent - 1);
    }
}
}

int main() {
    for (int extent = 8; extent <= 2040; extent += 8) {
        for (unsigned mode = 0; mode != 8; ++mode) {
            for (int value = -3 * extent - 2; value <= 3 * extent + 2; ++value) {
                if (sm3dl::pica_texture_axis(value, extent, mode) != reference(value, extent, mode)) {
                    std::fprintf(stderr, "Texture coordinate mismatch: %d / %d (mode %u)\n", value, extent, mode);
                    return 1;
                }
            }
            for (const int value : std::array{-1000001, -999999, 999999, 1000001}) {
                if (sm3dl::pica_texture_axis(value, extent, mode) != reference(value, extent, mode)) return 1;
            }
        }
    }
    std::puts("All eight software texture wrap modes match the original coordinate formulas.");
}
