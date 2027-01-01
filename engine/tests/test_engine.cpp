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
#include <memory>
#include <numbers>
#include <optional>
#include <random>
#include <span>
#include <stdexcept>
#include <string>
#include <utility>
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

// Transforms x with RealFft512<S>, checks every SIMD lane against the scalar
// transform and returns the worst magnitude error against a long-double DFT,
// relative to the largest magnitude.
template <typename S>
double fft_error(const std::vector<float>& x32) {
    using Fft = RealFft512<S>;
    using V = typename Simd<S>::Vector;
    constexpr int width = Simd<S>::kWidth;
    std::vector<S> x(x32.begin(), x32.end());
    std::array<double, kBins> fast{};
    typename Fft::template Buffer<S> out{};
    typename Fft::template Buffer<S> scratch{};
    Fft::shared().transform(x.data(), out, scratch);
    for (int k = 0; k < kBins; ++k) fast[k] = std::hypot(double{out.re[k]}, double{out.im[k]});
    // Every lane of a batch must reproduce the scalar transform exactly.
    std::array<V, kWindow> batch{};
    for (int n = 0; n < kWindow; ++n) {
        for (int lane = 0; lane < width; ++lane) batch[n][lane] = (lane % 2 ? -x[n] : x[n]);
    }
    typename Fft::template Buffer<V> lanes{};
    typename Fft::template Buffer<V> lane_scratch{};
    Fft::shared().transform(batch.data(), lanes, lane_scratch);
    bool same = true;
    for (int k = 0; k < kBins; ++k) {
        for (int lane = 0; lane < width; ++lane) {
            const S re = lane % 2 ? -out.re[k] : out.re[k];
            const S im = lane % 2 ? -out.im[k] : out.im[k];
            same = same && lanes.re[k][lane] == re && lanes.im[k][lane] == im;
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
    return worst / scale;
}

void test_fft_against_dft() {
    for (unsigned seed : {7u, 8u, 9u}) {
        const auto x = noise(kWindow, seed);
        CHECK(fft_error<double>(x) <= 1e-13);
        // Single precision: a few float ulps over nine butterfly stages.
        CHECK(fft_error<float>(x) <= 2e-6);
    }
}

void test_float32_tracks_float64() {
    // The same float32 PCM through both precisions. Keys may only differ where
    // magnitudes nearly tie, which random noise makes rare.
    const auto x = noise(5 * kRate, 21);
    const std::vector<double> x64(x.begin(), x.end());
    const auto a = spectrum(std::span<const float>(x));
    const auto b = spectrum(std::span<const double>(x64));
    double worst = 0, scale = 0;
    for (std::size_t i = 0; i < a.size(); ++i) {
        worst = std::max(worst, std::abs(a[i] - b[i]));
        scale = std::max(scale, b[i]);
    }
    CHECK(worst <= 2e-6 * scale);
    const auto k32 = landmarks(std::span<const float>(x));
    const auto k64 = landmarks(std::span<const double>(x64));
    std::size_t common = 0;
    for (const std::uint32_t p : k32) common += std::find(k64.begin(), k64.end(), p) != k64.end();
    CHECK(common * 100 >= k64.size() * 99);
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
    CHECK(index.offsets().back() == static_cast<std::int64_t>(total));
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
    std::vector<std::int64_t> offsets(kKeys + 1, 0);
    CHECK(throws<std::invalid_argument>([&] { Index({}, std::vector<std::int64_t>(3, 0)); }));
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

void test_borrowed_index() {
    std::vector<std::vector<std::uint32_t>> pairs;
    for (unsigned i = 0; i < 3; ++i) pairs.push_back(landmarks(std::span<const float>(noise(4 * kRate, 50 + i))));
    std::vector<std::span<const std::uint32_t>> spans(pairs.begin(), pairs.end());
    const Index built = Index::build(spans);
    auto storage = std::make_shared<std::pair<std::vector<std::int32_t>, std::vector<std::int64_t>>>(
        std::vector<std::int32_t>(built.postings().begin(), built.postings().end()),
        std::vector<std::int64_t>(built.offsets().begin(), built.offsets().end()));
    std::optional<Index> borrowed = Index::borrow(storage->first, storage->second, storage);
    CHECK(borrowed->postings().data() == storage->first.data());
    const std::weak_ptr<const void> watch = storage;
    storage.reset();
    CHECK(!watch.expired());  // the index keeps its owner alive
    const Index copy = *borrowed;
    borrowed.reset();
    CHECK(!watch.expired());
    CHECK(copy.peak(pairs[1], 600)->track == 1);
    {
        const Index moved = copy;
        (void)moved;
    }
    CHECK(std::equal(copy.postings().begin(), copy.postings().end(), built.postings().begin()));
}

// Reference vote: gather and comparison-sort, as the Python port does.
std::optional<Vote> sorted_peak(const Index& index, std::span<const std::uint32_t> pairs) {
    std::vector<std::int32_t> votes;
    std::int32_t selected = 0;
    for (const std::uint32_t p : pairs) {
        const auto first = index.offsets()[key_of(p)], last = index.offsets()[key_of(p) + 1];
        if (last == first || last - first > kCommonHash) continue;
        ++selected;
        for (auto i = first; i < last; ++i) {
            votes.push_back(index.postings()[static_cast<std::size_t>(i)] + 2048 -
                            static_cast<std::int32_t>(frame_of(p)));
        }
    }
    if (votes.empty()) return std::nullopt;
    std::sort(votes.begin(), votes.end());
    std::int32_t token = votes[0];
    std::size_t best = 0;
    for (std::size_t i = 0, j; i < votes.size(); i = j) {
        for (j = i + 1; j < votes.size() && votes[j] == votes[i];) ++j;
        if (j - i > best) best = j - i, token = votes[i];
    }
    return Vote{token >> 12, token, static_cast<std::int32_t>(best), selected};
}

void test_radix_vote_matches_sort() {
    // Few votes take the comparison sort; about 15k votes over 1000 tracks take
    // two radix passes, and about 115k votes over 65535 tracks take three.
    std::mt19937 rng(5);
    const std::pair<std::size_t, int> catalogs[] = {{1, 24}, {300, 24}, {1000, 200}, {kMaxTracks, 24}};
    for (const auto& [tracks, per_track] : catalogs) {
        std::vector<std::vector<std::uint32_t>> pairs(tracks);
        std::uniform_int_distribution<std::uint32_t> key(0, 4095), frame(0, 2047);
        for (auto& p : pairs) {
            for (int i = 0; i < per_track; ++i) p.push_back((key(rng) << 11) | frame(rng));
        }
        std::vector<std::span<const std::uint32_t>> spans(pairs.begin(), pairs.end());
        const Index index = Index::build(spans);
        for (int q = 0; q < 20; ++q) {
            std::vector<std::uint32_t> query;
            for (int i = 0; i < 300; ++i) query.push_back((key(rng) << 11) | frame(rng));
            const auto fast = index.peak(query, 1 << 20);
            const auto slow = sorted_peak(index, query);
            CHECK(fast.has_value() == slow.has_value());
            if (fast && slow) {
                CHECK(fast->token == slow->token && fast->votes == slow->votes &&
                      fast->selected == slow->selected);
            }
        }
    }
}

}  // namespace

int main() {
    const std::pair<const char*, std::function<void()>> tests[] = {
        {"packing", test_packing},
        {"frames", test_frames},
        {"taper", test_taper},
        {"fft_against_dft", test_fft_against_dft},
        {"float32_tracks_float64", test_float32_tracks_float64},
        {"silence_and_tone", test_silence_and_tone},
        {"crops_share_interior_pairs", test_crops_share_interior_pairs},
        {"index_and_matching", test_index_and_matching},
        {"index_validation", test_index_validation},
        {"borrowed_index", test_borrowed_index},
        {"radix_vote_matches_sort", test_radix_vote_matches_sort},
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
