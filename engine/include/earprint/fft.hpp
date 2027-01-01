// A self-contained 512-point real FFT. No vendored or system FFT library.
#pragma once

#include <array>

#ifndef EARPRINT_LANES
#define EARPRINT_LANES 2
#endif

namespace earprint {

// Analysis frames processed together, one per SIMD lane. 16 bytes is the
// baseline vector width of both x86-64 (SSE2) and AArch64 (NEON), so GCC and
// Clang map this GNU vector type to native registers without -march flags.
inline constexpr int kLanes = EARPRINT_LANES;
using Lanes = double __attribute__((vector_size(kLanes * sizeof(double))));

class RealFft512 {
public:
    static constexpr int kSize = 512;
    static constexpr int kHalf = kSize / 2;

    // Split real and imaginary parts so every butterfly is a plain lane-wise op.
    template <typename T>
    struct Buffer {
        alignas(64) std::array<T, kHalf> re;
        alignas(64) std::array<T, kHalf> im;
    };

    // Immutable after construction, so one instance can be shared by threads.
    RealFft512();

    // Writes X[k], k = 0..255, of real input x[0..511] into out. T is double or
    // Lanes; each lane runs the identical scalar operation sequence, so a frame's
    // result does not depend on its batch. `scratch` is caller-owned.
    template <typename T>
    void transform(const T* x, Buffer<T>& out, Buffer<T>& scratch) const noexcept;

    static const RealFft512& shared();

private:
    // Per-stage twiddles exp(-2 pi i j / len), stored contiguously for each
    // stage len = 8 .. 256 (stages 2 and 4 multiply by exact 1 and -i).
    std::array<double, kHalf> stage_re_{};
    std::array<double, kHalf> stage_im_{};
    std::array<double, kHalf> split_re_{};  // exp(-2 pi i k / 512)
    std::array<double, kHalf> split_im_{};
    std::array<int, kHalf> reverse_{};
};

}  // namespace earprint
