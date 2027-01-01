// Native unit tests with a minimal assertion harness (no third-party framework).
// Python parity lives in tests/test_native.py; these tests pin invariants that
// hold without a reference implementation.
#include <algorithm>
#include <cmath>
#include <complex>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <limits>
#include <numbers>
#include <random>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

#include "earprint/fft.hpp"
#include "earprint/fingerprint.hpp"
#include "earprint/index.hpp"

namespace {

int failures = 0;
int checks = 0;

void check(bool ok, const char* expr, const char* file, int line) {
    ++checks;
    if (!ok) {
        ++failures;
        std::fprintf(stderr, "%s:%d: CHECK failed: %s\n", file, line, expr);
    }
}

template <typename E, typename Fn>
bool throws(Fn&& fn) {
    try {
        fn();
    } catch (const E&) {
        return true;
    } catch (...) {
        return false;
    }
    return false;
}

#define CHECK(expr) check(static_cast<bool>(expr), #expr, __FILE__, __LINE__)

using namespace earprint;

std::vector<float> noise(std::size_t n, unsigned seed) {
    std::mt19937 rng(seed);
    std::normal_distribution<float> dist(0.0f, 0.1f);
    std::vector<float> out(n);
    for (auto& x : out) x = dist(rng);
    return out;
}

std::vector<float> tone(std::size_t n, double hz) {
    std::vector<float> out(n);
    for (std::size_t i = 0; i < n; ++i) {
        out[i] = static_cast<float>(0.5 * std::sin(2 * std::numbers::pi * hz * i / kRate));
    }
    return out;
}

void test_packing() {
    CHECK(pack(255, 255, 31, 2047) == 0xFFFFFFFFu);
    CHECK(pack(0, 0, 0, 0) == 0u);
    CHECK(pack(0, 0, 2, 0) == (2u << 11));
    CHECK(pack(1, 0, 0, 0) == (1u << 24));
    CHECK(key_of(pack(255, 255, 31, 2047)) == kKeys - 1);
    CHECK(frame_of(pack(17, 3, 9, 2047)) == 2047u);
    CHECK(key_of(pack(17, 3, 9, 2047)) == ((17u << 13) | (3u << 5) | 9u));
}

void test_frames() {
    CHECK(frame_count(0) == 0);
    CHECK(frame_count(511) == 0);
    CHECK(frame_count(512) == 1);
    CHECK(frame_count(671) == 1);
    CHECK(frame_count(672) == 2);
    CHECK(frame_count(2047 * kHop + kWindow) == kMaxFrames);
    std::vector<float> longest(2047 * kHop + kWindow + kHop - 1, 0.0f);
    CHECK(landmarks(std::span<const float>(longest)).empty());
    longest.push_back(0.0f);  // one more frame
    CHECK(throws<std::invalid_argument>([&] { landmarks(std::span<const float>(longest)); }));
    std::vector<double> bad(1024, 0.0);
    bad[700] = std::numeric_limits<double>::quiet_NaN();
    CHECK(throws<std::invalid_argument>([&] { landmarks(std::span<const double>(bad)); }));
    bad[700] = std::numeric_limits<double>::infinity();
    CHECK(throws<std::invalid_argument>([&] { spectrum(std::span<const double>(bad)); }));
    CHECK(landmarks(std::span<const float>()).empty());
    CHECK(spectrum(std::span<const float>()).empty());
}

void test_taper() {
    const auto& t = taper();
    CHECK(t[0] == 0.0f && t[kWindow - 1] == 0.0f);
    for (int i = 0; i < kWindow; ++i) CHECK(t[i] == t[kWindow - 1 - i]);
    CHECK(t[255] > 0.99999f && t[255] <= 1.0f);
}

void test_fft_against_dft() {
    const auto x32 = noise(kWindow, 7);
    std::vector<double> x(x32.begin(), x32.end());
    std::array<double, kBins> fast{};
    RealFft512::Buffer<double> out{};
    RealFft512::Buffer<double> scratch{};
    RealFft512::shared().transform(x.data(), out, scratch);
    for (int k = 0; k < kBins; ++k) fast[k] = std::hypot(out.re[k], out.im[k]);
    // Every lane of a batch must reproduce the scalar transform exactly.
    std::array<Lanes, kWindow> batch{};
    for (int n = 0; n < kWindow; ++n) {
        for (int lane = 0; lane < kLanes; ++lane) batch[n][lane] = (lane % 2 ? -1.0 : 1.0) * x[n];
    }
    RealFft512::Buffer<Lanes> lanes{};
    RealFft512::Buffer<Lanes> lane_scratch{};
    RealFft512::shared().transform(batch.data(), lanes, lane_scratch);
    bool same = true;
    for (int k = 0; k < kBins; ++k) {
        for (int lane = 0; lane < kLanes; ++lane) {
            const double sign = lane % 2 ? -1.0 : 1.0;
            same = same && lanes.re[k][lane] == sign * out.re[k];
            same = same && lanes.im[k][lane] == sign * out.im[k];
        }
    }
    CHECK(same);
    double worst = 0, scale = 0;
    for (int k = 0; k < kBins; ++k) {
        std::complex<long double> sum = 0;
        for (int n = 0; n < kWindow; ++n) {
            const long double a = -2.0L * std::numbers::pi_v<long double> * k * n / kWindow;
            sum += std::complex<long double>(std::cos(a), std::sin(a)) * static_cast<long double>(x[n]);
        }
        const double exact = static_cast<double>(std::abs(sum));
        worst = std::max(worst, std::abs(fast[k] - exact));
        scale = std::max(scale, exact);
    }
    CHECK(worst <= 1e-13 * scale);
}

void test_silence_and_tone() {
    std::vector<float> silence(8000, 0.0f);
    CHECK(landmarks(std::span<const float>(silence)).empty());
    const auto power = spectrum(std::span<const float>(silence));
    CHECK(std::all_of(power.begin(), power.end(), [](double v) { return v == 0.0; }));

    // 1 kHz is bin 64 and an exact multiple of the hop, so every frame is identical.
    const auto a = tone(8000, 1000.0);
    const auto pairs = landmarks(std::span<const float>(a));
    CHECK(!pairs.empty());
    for (const std::uint32_t p : pairs) {
        const std::uint32_t key = key_of(p);
        CHECK((key >> 13) == 64u && ((key >> 5) & 255u) == 64u);
        CHECK((key & 31u) >= kMinGap && (key & 31u) <= kFanout);
    }
    const auto s = spectrum(std::span<const float>(a));
    CHECK(std::max_element(s.begin(), s.begin() + kBins) - s.begin() == 64);
}

void test_crops_share_interior_pairs() {
    const auto signal = noise(3 * kRate, 11);
    const auto full = landmarks(std::span<const float>(signal));
    const std::size_t skip = 7;
    std::span<const float> crop(signal.data() + skip * kHop, 2 * kRate);
    const auto cropped = landmarks(crop);
    const std::size_t frames = frame_count(crop.size());
    const std::size_t reach = kFilter / 2;
    std::size_t compared = 0;
    for (const std::uint32_t p : cropped) {
        const std::uint32_t t = frame_of(p);
        // Anchors away from both crop edges see the same neighborhood.
        if (t < reach || t + reach + kMaxGap >= frames) continue;
        const std::uint32_t shifted = (p & ~2047u) | (t + static_cast<std::uint32_t>(skip));
        CHECK(std::find(full.begin(), full.end(), shifted) != full.end());
        ++compared;
    }
    CHECK(compared > 100);
}

void test_index_and_matching() {
    std::vector<std::vector<float>> refs;
    std::vector<std::vector<std::uint32_t>> pairs;
    for (unsigned i = 0; i < 4; ++i) {
        refs.push_back(noise(6 * kRate, 100 + i));
        pairs.push_back(landmarks(std::span<const float>(refs.back())));
    }
    std::vector<std::span<const std::uint32_t>> spans(pairs.begin(), pairs.end());
    const Index index = Index::build(spans);
    std::size_t total = 0;
    for (const auto& p : pairs) total += p.size();
    CHECK(index.postings().size() == total);
    CHECK(index.offsets().size() == kKeys + 1);
    CHECK(index.offsets().back() == total);
    std::size_t unsorted = 0;
    for (std::size_t k = 0; k < kKeys; ++k) {
        const auto first = index.postings().begin() + index.offsets()[k];
        const auto last = index.postings().begin() + index.offsets()[k + 1];
        unsorted += !std::is_sorted(first, last);
    }
    CHECK(unsorted == 0);

    const std::size_t start = kRate + 80;
    std::span<const float> query(refs[2].data() + start, 4 * kRate);
    const std::int64_t shifts[] = {0, kHop / 2};
    const auto hit = index.aligned_match(query, shifts, 600, 12);
    CHECK(hit.has_value());
    if (hit) {
        CHECK(hit->track == 2);
        CHECK(std::abs(hit->offset - static_cast<double>(start) / kRate) < 0.021);
        CHECK(hit->votes >= 12);
    }
    std::vector<float> quiet(4 * kRate, 0.0f);
    CHECK(!index.aligned_match(std::span<const float>(quiet), shifts, 600, 12));
    const auto other = noise(4 * kRate, 999);
    CHECK(!index.aligned_match(std::span<const float>(other), shifts, 600, 12));

    const auto q = landmarks(query);
    CHECK(!index.peak(q, 0));
    const auto one = index.peak(q, 1);
    CHECK(one && one->selected == 1);
    CHECK(throws<std::invalid_argument>([&] { (void)index.peak(q, -1); }));
    const std::int64_t bad_shift[] = {-1};
    CHECK(throws<std::invalid_argument>([&] { (void)index.aligned_match(query, bad_shift, 600, 12); }));
    const std::int64_t far[] = {1 << 30};
    CHECK(!index.aligned_match(query, far, 600, 12));
}

void test_index_validation() {
    std::vector<std::uint32_t> offsets(kKeys + 1, 0);
    CHECK(throws<std::invalid_argument>([&] { Index({}, std::vector<std::uint32_t>(3, 0)); }));
    CHECK(throws<std::invalid_argument>([&] { Index({5}, offsets); }));  // does not span
    offsets.back() = 1;
    CHECK(throws<std::invalid_argument>([&] { Index({3000}, offsets); }));  // frame > 2047
    CHECK(throws<std::invalid_argument>([&] { Index({-1}, offsets); }));
    Index ok({(7 << 12) | 5}, offsets);
    CHECK(ok.postings().size() == 1);
    offsets[10] = 2;  // decreasing afterward
    CHECK(throws<std::invalid_argument>([&] { Index({1}, offsets); }));
    std::vector<std::span<const std::uint32_t>> none;
    CHECK(throws<std::invalid_argument>([&] { Index::build(none); }));
}

}  // namespace

int main() {
    const std::pair<const char*, std::function<void()>> tests[] = {
        {"packing", test_packing},
        {"frames", test_frames},
        {"taper", test_taper},
        {"fft_against_dft", test_fft_against_dft},
        {"silence_and_tone", test_silence_and_tone},
        {"crops_share_interior_pairs", test_crops_share_interior_pairs},
        {"index_and_matching", test_index_and_matching},
        {"index_validation", test_index_validation},
    };
    for (const auto& [name, fn] : tests) {
        const int before = failures;
        try {
            fn();
        } catch (const std::exception& e) {
            ++failures;
            std::fprintf(stderr, "%s: unexpected exception: %s\n", name, e.what());
        }
        std::printf("%-30s %s\n", name, failures == before ? "ok" : "FAILED");
    }
    std::printf("%d checks, %d failures\n", checks, failures);
    return failures == 0 ? 0 : 1;
}
