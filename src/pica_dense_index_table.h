#pragma once

#include <array>
#include <cstdint>
#include <vector>

namespace pica {

// Guest indices are either 8 or 16 bits. Avoid a growth check at every
// index by covering the complete range once, and reset only touched slots.
class DenseIndexTable {
    std::array<int32_t, 65536> slots;

public:
    DenseIndexTable() { slots.fill(-1); }

    template<bool wide>
    void gather(const uint8_t *indices, uint32_t count,
                std::vector<uint32_t> &unique, uint16_t *dense) {
        for (uint32_t i = 0; i < count; ++i) {
            uint32_t index;
            if constexpr (wide) index = uint32_t(indices[2 * i]) | (uint32_t(indices[2 * i + 1]) << 8);
            else index = indices[i];
            int32_t &slot = slots[index];
            if (slot < 0) {
                slot = int32_t(unique.size());
                unique.push_back(index);
            }
            dense[i] = uint16_t(slot);
        }
    }

    void reset(const std::vector<uint32_t> &unique) {
        for (uint32_t index : unique) slots[index] = -1;
    }
};

} // namespace pica
