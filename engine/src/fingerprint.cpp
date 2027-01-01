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

template <typename T>
using Vector = typename Simd<T>::Vector;
template <typename T>
constexpr int kWidth = Simd<T>::kWidth;
template <typename T>
using Spectrum = typename RealFft512<T>::template Buffer<Vector<T>>;

// Streams the spectrum one FFT batch (one frame per lane) at a time without
// keeping the whole spectrogram. Lanes past the last frame read zeros. The
// transform runs in the precision of the input, as NumPy and SciPy do:
// float64 PCM times the float32 taper promotes to float64 (exact), and
// float32 PCM times the taper stays float32, rounded exactly like NumPy's
// product.
template <typename T, typename Batch>
void analyze(std::span<const T> audio, std::size_t frames, Batch&& batch) {
    constexpr int width = kWidth<T>;
    const RealFft512<T>& fft = RealFft512<T>::shared();
    const auto& window = taper();
    std::array<Vector<T>, kWindow> framed{};
    alignas(64) std::array<T, kWindow * width> interleaved{};
    static_assert(sizeof(framed) == sizeof(interleaved));
    Spectrum<T> spectrum{};
    Spectrum<T> scratch{};
    for (std::size_t first = 0; first < frames; first += width) {
        const std::size_t count = std::min<std::size_t>(width, frames - first);
        // Window into a lane-interleaved buffer, then copy it into the vectors.
        // Plain scalar stores avoid per-element vector inserts, which GCC
        // lowers poorly.
        for (std::size_t lane = 0; lane < width; ++lane) {
            T* out = interleaved.data() + lane;
            if (lane >= count) {
                for (int n = 0; n < kWindow; ++n) out[n * width] = T(0);
                continue;
            }
            const T* in = audio.data() + (first + lane) * kHop;
            for (int n = 0; n < kWindow; ++n) out[n * width] = in[n] * static_cast<T>(window[n]);
        }
        std::memcpy(framed.data(), interleaved.data(), sizeof(framed));
        fft.transform(framed.data(), spectrum, scratch);
        batch(first, count, spectrum);
    }
}

// NaN or infinite samples in a frame reach every bin, and so does an overflow.
// Samples outside every frame stay ignored, as in NumPy.
template <typename V>
void require_finite(V total, std::size_t count) {
    using S = std::remove_cvref_t<decltype(total[0])>;
    for (std::size_t lane = 0; lane < count; ++lane) {
        if (!(total[lane] <= std::numeric_limits<S>::max())) {
            throw std::invalid_argument("Expected finite PCM samples");
        }
    }
}

// Four independent accumulators let the compiler vectorize the reduction.
template <typename S>
S band_max(const S* first, const S* last) {
    S m[4] = {*first, *first, *first, *first};
    const S* p = first;
    for (; last - p >= 4; p += 4) {
        for (int q = 0; q < 4; ++q) m[q] = std::max(m[q], p[q]);
    }
    for (; p < last; ++p) m[0] = std::max(m[0], *p);
    return std::max(std::max(m[0], m[1]), std::max(m[2], m[3]));
}

// |z| of a single-precision bin as NumPy's complex64 abs computes it: hypotf,
// which glibc evaluates as the float rounding of sqrt(re^2 + im^2) in double.
// The squares of float values are exact in double.
float magnitude(float re, float im) noexcept {
    const double r = re, i = im;
    return static_cast<float>(std::sqrt(r * r + i * i));
}

// Band winners of one frame: the first bin holding the largest magnitude
// (numpy.argmax on the magnitudes) and that magnitude, in the input precision.
template <typename T>
struct Bands {
    std::array<std::uint32_t, kBandCount> bins;
    std::array<T, kBandCount> peaks;
};

// float64: rank by squared magnitude and take the root only for the six
// winners. sqrt(re^2 + im^2) is within an ulp of NumPy's hypot, well inside
// the FFT's own rounding differences, so only exact ties can reorder.
void rank(const Spectrum<double>& s, std::size_t count, Bands<double>* out) {
    constexpr int width = kWidth<double>;
    alignas(64) std::array<Vector<double>, kBins> squared{};
    alignas(64) std::array<double, kBins * width> flat{};
    alignas(64) std::array<std::array<double, kBins>, width> energy{};
    Vector<double> total{};
    for (int k = kBands[0]; k < kBins; ++k) {
        squared[k] = s.re[k] * s.re[k] + s.im[k] * s.im[k];
        total += squared[k];
    }
    require_finite(total, count);
    std::memcpy(flat.data(), squared.data(), sizeof(squared));
    for (int k = kBands[0]; k < kBins; ++k) {
        for (int lane = 0; lane < width; ++lane) energy[lane][k] = flat[k * width + lane];
    }
    for (std::size_t lane = 0; lane < count; ++lane) {
        for (int b = 0; b < kBandCount; ++b) {
            // Reduce to the maximum first (vectorizes), then take its first
            // index, which is argmax's tie rule.
            const double* lo = energy[lane].data() + kBands[b];
            const double* hi = energy[lane].data() + kBands[b + 1];
            const auto best =
                static_cast<int>(std::find(lo, hi, band_max(lo, hi)) - lo) + kBands[b];
            out[lane].bins[b] = static_cast<std::uint32_t>(best);
            out[lane].peaks[b] = std::sqrt(energy[lane][best]);
        }
    }
}

// float32: NumPy ranks float32 magnitudes, and distinct squared magnitudes can
// round to the same float, where argmax takes the first bin. A float32 squared
// magnitude (within 3 ulp of exact) only preselects candidates within 2^-16 of
// the band maximum; every bin whose rounded magnitude can equal the maximum is
// among them. Candidates then get the exact float magnitude, so given the same
// FFT output the chosen bin and its value match NumPy bit for bit. Bands whose
// maximum is not a normal float fall back to exact magnitudes for every bin.
void rank(const Spectrum<float>& s, std::size_t count, Bands<float>* out) {
    constexpr int width = kWidth<float>;
    alignas(64) std::array<Vector<float>, kBins> squared{};
    alignas(64) std::array<float, kBins * width> flat{};
    alignas(64) std::array<std::array<float, kBins>, width> energy{};
    Vector<float> finite{};
    for (int k = kBands[0]; k < kBins; ++k) {
        squared[k] = s.re[k] * s.re[k] + s.im[k] * s.im[k];
        // x - x is zero for finite x and NaN otherwise, with no overflow.
        finite += (s.re[k] - s.re[k]) + (s.im[k] - s.im[k]);
    }
    require_finite(finite, count);
    std::memcpy(flat.data(), squared.data(), sizeof(squared));
    for (int k = kBands[0]; k < kBins; ++k) {
        for (int lane = 0; lane < width; ++lane) energy[lane][k] = flat[k * width + lane];
    }
    constexpr float kSlack = 1.0f - 1.0f / 65536;
    for (std::size_t lane = 0; lane < count; ++lane) {
        for (int b = 0; b < kBandCount; ++b) {
            const float* sq = energy[lane].data();
            const float top = band_max(sq + kBands[b], sq + kBands[b + 1]);
            const bool normal = top >= std::numeric_limits<float>::min() * 65536 &&
                                top <= std::numeric_limits<float>::max();
            const float cut = normal ? top * kSlack : -1.0f;
            int best = kBands[b];
            float peak = -1.0f;
            for (int k = kBands[b]; k < kBands[b + 1]; ++k) {
                if (!(sq[k] >= cut)) continue;
                const float m = magnitude(s.re[k][lane], s.im[k][lane]);
                if (m > peak) {
                    peak = m;
                    best = k;
                }
            }
            out[lane].bins[b] = static_cast<std::uint32_t>(best);
            out[lane].peaks[b] = peak;
        }
    }
}

template <typename T>
std::vector<double> spectrum_impl(std::span<const T> audio) {
    const std::size_t frames = checked_frames(audio.size());
    std::vector<double> out(frames * kBins);  // bins 0-2 stay zero, as in Python
    analyze(audio, frames, [&](std::size_t first, std::size_t count, const Spectrum<T>& s) {
        Vector<T> finite{};
        for (int k = kBands[0]; k < kBins; ++k) {
            if constexpr (std::is_same_v<T, double>) {
                finite += s.re[k] * s.re[k] + s.im[k] * s.im[k];
            } else {
                finite += (s.re[k] - s.re[k]) + (s.im[k] - s.im[k]);
            }
        }
        require_finite(finite, count);
        for (std::size_t lane = 0; lane < count; ++lane) {
            double* row = out.data() + (first + lane) * kBins;
            for (int k = kBands[0]; k < kBins; ++k) {
                const T re = s.re[k][lane], im = s.im[k][lane];
                if constexpr (std::is_same_v<T, double>) {
                    row[k] = std::sqrt(re * re + im * im);
                } else {
                    row[k] = magnitude(re, im);
                }
            }
        }
    });
    return out;
}

template <typename T>
std::vector<std::uint32_t> landmarks_impl(std::span<const T> audio) {
    const std::size_t frames = checked_frames(audio.size());
    if (frames == 0) return {};
    std::vector<Bands<T>> bands(frames);
    analyze(audio, frames, [&](std::size_t first, std::size_t count, const Spectrum<T>& s) {
        rank(s, count, bands.data() + first);
    });

    // Keep local maxima over 11 frames that clear 3.5% of the frame's strongest
    // band. scipy's reflect mode only repeats in-range samples, so a clamped
    // window has the same maximum. Emit in numpy.nonzero row-major order. The
    // floor is computed in the input precision: NumPy 2 multiplies a float32
    // array by the Python float 0.035 in float32.
    constexpr std::size_t reach = kFilter / 2;
    const T fraction = static_cast<T>(kFloor);
    std::vector<std::uint32_t> times;
    std::vector<std::uint32_t> freqs;
    times.reserve(frames * 2);
    freqs.reserve(frames * 2);
    for (std::size_t t = 0; t < frames; ++t) {
        const auto& peaks = bands[t].peaks;
        const T floor = *std::max_element(peaks.begin(), peaks.end()) * fraction;
        const std::size_t lo = t >= reach ? t - reach : 0;
        const std::size_t hi = std::min(frames - 1, t + reach);
        for (int b = 0; b < kBandCount; ++b) {
            const T value = peaks[b];
            if (!(value > floor)) continue;
            T local = value;
            for (std::size_t u = lo; u <= hi; ++u) local = std::max(local, bands[u].peaks[b]);
            if (value == local) {
                times.push_back(static_cast<std::uint32_t>(t));
                freqs.push_back(bands[t].bins[b]);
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
