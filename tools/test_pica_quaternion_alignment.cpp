#include "pica_quaternion_alignment.h"
#include <cmath>
#include <cstdio>
#include <limits>

int main() {
    const float first[] = {0.5f, -0.5f, 0.5f, -0.5f};
    float antipodal[] = {-0.5f, 0.5f, -0.5f, 0.5f};
    float tangent[] = {0.5f, 0.5f, 0.5f, 0.5f};
    float invalid[] = {-0.5f, 0.5f, -0.5f, std::numeric_limits<float>::quiet_NaN()};
    if (!pica::opposite_lighting_quaternion(first, antipodal) ||
        pica::opposite_lighting_quaternion(first, first) ||
        pica::opposite_lighting_quaternion(first, tangent) ||
        pica::opposite_lighting_quaternion(first, invalid)) return 1;
    pica::align_lighting_quaternion(first, antipodal);
    pica::align_lighting_quaternion(first, tangent);
    pica::align_lighting_quaternion(first, invalid);
    for (int c = 0; c < 4; ++c) {
        if (antipodal[c] != first[c] || tangent[c] != 0.5f) return 2;
        // The entire interpolated edge retains the same orientation.
        if ((antipodal[c] + first[c]) * 0.5f != first[c]) return 3;
    }
    if (invalid[0] != -0.5f || !std::isnan(invalid[3])) return 4;
    std::puts("Lighting quaternion alignment passed");
    return 0;
}
