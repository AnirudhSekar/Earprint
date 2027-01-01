// Compact landmark extraction, ported from src/earprint/fingerprinting.py.
//
// The Python module remains the reference. This port reproduces the packed
// keys bit for bit for float64 input (see docs/native-engine.md for the parity
// method and the floating-point tolerance of the spectrum).
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <span>
#include <vector>

namespace earprint {

inline constexpr int kRate = 8000;
inline constexpr int kWindow = 512;
inline constexpr int kHop = 160;
inline constexpr int kBins = 256;
inline constexpr std::size_t kMaxFrames = 2048;
inline constexpr std::array<int, 7> kBands{3, 12, 24, 48, 88, 152, 256};
inline constexpr int kFilter = 11;            // maximum_filter1d size over frames
inline constexpr double kFloor = 0.035;       // fraction of the strongest band peak
inline constexpr int kFanout = 9;             // partners considered per anchor
inline constexpr std::uint32_t kMinGap = 2;   // frames, inclusive
inline constexpr std::uint32_t kMaxGap = 32;  // frames, exclusive

// Pack two 8-bit bins, a 5-bit gap and an 11-bit anchor frame into 32 bits.
constexpr std::uint32_t pack(std::uint32_t f1, std::uint32_t f2, std::uint32_t gap,
                             std::uint32_t frame) noexcept {
    return (((f1 << 13) | (f2 << 5) | gap) << 11) | frame;
}
constexpr std::uint32_t key_of(std::uint32_t packed) noexcept { return packed >> 11; }
constexpr std::uint32_t frame_of(std::uint32_t packed) noexcept { return packed & 2047u; }

// Number of analysis frames for `samples` samples; 0 below one window.
constexpr std::size_t frame_count(std::size_t samples) noexcept {
    return samples < kWindow ? 0 : (samples - kWindow) / kHop + 1;
}

// numpy.hanning(512) rounded to float32, as fingerprinting.TAPER stores it.
const std::array<float, kWindow>& taper() noexcept;

// |rfft(window * taper)| for bins 0..255, row-major frames x 256, in float64.
// Throws std::invalid_argument for more than 2048 frames, or when a frame holds
// NaN or infinite samples, or values so large its energy overflows (NumPy would
// return garbage keys for such input instead).
std::vector<double> spectrum(std::span<const float> audio);
std::vector<double> spectrum(std::span<const double> audio);

// Packed pairs in the order Python emits them (anchor peak, then partner).
std::vector<std::uint32_t> landmarks(std::span<const float> audio);
std::vector<std::uint32_t> landmarks(std::span<const double> audio);

}  // namespace earprint
