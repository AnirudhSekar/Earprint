#include "earprint/fingerprint.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <numbers>
#include <stdexcept>

#include "earprint/fft.hpp"

namespace earprint {
namespace {

constexpr int kBandCount = static_cast<int>(kBands.size()) - 1;

std::array<float, kWindow> make_taper() {
    std::array<float, kWindow> out{};
    for (int i = 0; i < kWindow; ++i) {
        // numpy.hanning: 0.5 + 0.5 * cos(pi * n / (M - 1)), n = 1 - M, 3 - M, ..., M - 1
        const double n = 1 - kWindow + 2 * i;
        out[i] = static_cast<float>(0.5 + 0.5 * std::cos(std::numbers::pi * n / (kWindow - 1)));
    }
    return out;
}

std::size_t checked_frames(std::size_t samples) {
    const std::size_t frames = frame_count(samples);
    if (frames > kMaxFrames) throw std::invalid_argument("Expected clips up to 41 seconds");
    return frames;
}

using Spectrum = RealFft512::Buffer<Lanes>;

// Streams the spectrum four frames per FFT batch without keeping the whole
// spectrogram. Lanes past the last frame read zeros.
template <typename T, typename Batch>
void analyze(std::span<const T> audio, std::size_t frames, Batch&& batch) {
    const RealFft512& fft = RealFft512::shared();
    const auto& window = taper();
    std::array<Lanes, kWindow> framed{};
    alignas(64) std::array<double, kWindow * kLanes> interleaved{};
    static_assert(sizeof(framed) == sizeof(interleaved));
    Spectrum spectrum{};
    Spectrum scratch{};
    for (std::size_t first = 0; first < frames; first += kLanes) {
        const std::size_t count = std::min<std::size_t>(kLanes, frames - first);
        // Window into a lane-interleaved buffer, then copy it into the vectors.
        // Plain double stores avoid per-element vector inserts, which GCC
        // lowers poorly. A float32 sample times a float32 taper is exact in
        // float64, matching NumPy's product once the query is promoted.
        for (std::size_t lane = 0; lane < kLanes; ++lane) {
            double* out = interleaved.data() + lane;
            if (lane >= count) {
                for (int n = 0; n < kWindow; ++n) out[n * kLanes] = 0.0;
                continue;
            }
            const T* in = audio.data() + (first + lane) * kHop;
            for (int n = 0; n < kWindow; ++n) {
                out[n * kLanes] = static_cast<double>(in[n]) * static_cast<double>(window[n]);
            }
        }
        std::memcpy(framed.data(), interleaved.data(), sizeof(framed));
        fft.transform(framed.data(), spectrum, scratch);
        batch(first, count, spectrum);
    }
}

// NaN or infinite samples in a frame reach every bin, and so does an overflow,
// so a non-finite sum of squared magnitudes rejects both. Samples outside every
// frame stay ignored, as in NumPy.
void require_finite(Lanes total, std::size_t count) {
    for (std::size_t lane = 0; lane < count; ++lane) {
        if (!(total[lane] <= std::numeric_limits<double>::max())) {
            throw std::invalid_argument("Expected finite PCM samples");
        }
    }
}

// Four independent accumulators let the compiler vectorize the reduction.
double band_max(const double* first, const double* last) {
    double m[4] = {*first, *first, *first, *first};
    const double* p = first;
    for (; last - p >= 4; p += 4) {
        for (int q = 0; q < 4; ++q) m[q] = std::max(m[q], p[q]);
    }
    for (; p < last; ++p) m[0] = std::max(m[0], *p);
    return std::max(std::max(m[0], m[1]), std::max(m[2], m[3]));
}

template <typename T>
std::vector<double> spectrum_impl(std::span<const T> audio) {
    const std::size_t frames = checked_frames(audio.size());
    std::vector<double> out(frames * kBins);  // bins 0-2 stay zero, as in Python
    analyze(audio, frames, [&](std::size_t first, std::size_t count, const Spectrum& s) {
        Lanes total{};
        for (int k = kBands[0]; k < kBins; ++k) total += s.re[k] * s.re[k] + s.im[k] * s.im[k];
        require_finite(total, count);
        for (std::size_t lane = 0; lane < count; ++lane) {
            double* row = out.data() + (first + lane) * kBins;
            for (int k = kBands[0]; k < kBins; ++k) {
                const double re = s.re[k][lane], im = s.im[k][lane];
                row[k] = std::sqrt(re * re + im * im);
            }
        }
    });
    return out;
}

template <typename T>
std::vector<std::uint32_t> landmarks_impl(std::span<const T> audio) {
    const std::size_t frames = checked_frames(audio.size());
    if (frames == 0) return {};
    // Strongest bin per band (first index on ties, like argmax) and its magnitude.
    std::vector<std::array<std::uint32_t, kBandCount>> bins(frames);
    std::vector<std::array<double, kBandCount>> peaks(frames);
    alignas(64) std::array<std::array<double, kBins>, kLanes> energy{};
    alignas(64) std::array<Lanes, kBins> squared{};
    alignas(64) std::array<double, kBins * kLanes> flat{};
    analyze(audio, frames, [&](std::size_t first, std::size_t count, const Spectrum& s) {
        // Rank by squared magnitude and take the root only for the six winners.
        // sqrt(re^2 + im^2) is within an ulp of NumPy's hypot, well inside the
        // FFT's own rounding differences, so only exact ties can reorder.
        Lanes total{};
        for (int k = kBands[0]; k < kBins; ++k) {
            squared[k] = s.re[k] * s.re[k] + s.im[k] * s.im[k];
            total += squared[k];
        }
        require_finite(total, count);
        std::memcpy(flat.data(), squared.data(), sizeof(squared));
        for (int k = kBands[0]; k < kBins; ++k) {
            for (int lane = 0; lane < kLanes; ++lane) energy[lane][k] = flat[k * kLanes + lane];
        }
        for (std::size_t lane = 0; lane < count; ++lane) {
            const std::size_t t = first + lane;
            for (int b = 0; b < kBandCount; ++b) {
                // Reduce to the maximum first (vectorizes), then take its first
                // index, which is argmax's tie rule.
                const double* lo = energy[lane].data() + kBands[b];
                const double* hi = energy[lane].data() + kBands[b + 1];
                const auto best = static_cast<int>(std::find(lo, hi, band_max(lo, hi)) - lo) +
                                  kBands[b];
                bins[t][b] = static_cast<std::uint32_t>(best);
                peaks[t][b] = std::sqrt(energy[lane][best]);
            }
        }
    });

    // Keep local maxima over 11 frames that clear 3.5% of the frame's strongest
    // band. scipy's reflect mode only repeats in-range samples, so a clamped
    // window has the same maximum. Emit in numpy.nonzero row-major order.
    constexpr std::size_t reach = kFilter / 2;
    std::vector<std::uint32_t> times;
    std::vector<std::uint32_t> freqs;
    times.reserve(frames * 2);
    freqs.reserve(frames * 2);
    for (std::size_t t = 0; t < frames; ++t) {
        const double floor = *std::max_element(peaks[t].begin(), peaks[t].end()) * kFloor;
        const std::size_t lo = t >= reach ? t - reach : 0;
        const std::size_t hi = std::min(frames - 1, t + reach);
        for (int b = 0; b < kBandCount; ++b) {
            const double value = peaks[t][b];
            if (!(value > floor)) continue;
            double local = value;
            for (std::size_t u = lo; u <= hi; ++u) local = std::max(local, peaks[u][b]);
            if (value == local) {
                times.push_back(static_cast<std::uint32_t>(t));
                freqs.push_back(bins[t][b]);
            }
        }
    }

    // Pair each event with the next nine events that start 2 to 31 frames later.
    std::vector<std::uint32_t> out;
    out.reserve(times.size() * 4);
    const std::size_t count = times.size();
    for (std::size_t i = 0; i < count; ++i) {
        for (std::size_t j = 1; j <= kFanout && i + j < count; ++j) {
            const std::uint32_t gap = times[i + j] - times[i];
            if (gap >= kMinGap && gap < kMaxGap) {
                out.push_back(pack(freqs[i], freqs[i + j], gap, times[i]));
            }
        }
    }
    return out;
}

}  // namespace

const std::array<float, kWindow>& taper() noexcept {
    static const std::array<float, kWindow> window = make_taper();
    return window;
}

std::vector<double> spectrum(std::span<const float> audio) { return spectrum_impl(audio); }
std::vector<double> spectrum(std::span<const double> audio) { return spectrum_impl(audio); }
std::vector<std::uint32_t> landmarks(std::span<const float> audio) { return landmarks_impl(audio); }
std::vector<std::uint32_t> landmarks(std::span<const double> audio) { return landmarks_impl(audio); }

}  // namespace earprint
