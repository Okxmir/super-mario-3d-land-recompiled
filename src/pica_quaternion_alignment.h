#pragma once

namespace pica {

// q and -q describe the same rotation, but interpolating from q to -q
// crosses zero instead of preserving that rotation. Choose the signs
// relative to the first vertex before the triangle reaches the clipper.
inline bool opposite_lighting_quaternion(const float *first, const float *other) {
    const float dot = (first[0] * other[0] + first[1] * other[1]) +
                      (first[2] * other[2] + first[3] * other[3]);
    return dot < 0.0f;
}

inline void negate_lighting_quaternion(float *q) {
    for (int c = 0; c < 4; ++c) q[c] = -q[c];
}

inline void align_lighting_quaternion(const float *first, float *other) {
    if (opposite_lighting_quaternion(first, other)) negate_lighting_quaternion(other);
}

} // namespace pica
