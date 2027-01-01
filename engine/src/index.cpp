#include "earprint/index.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

#include "earprint/fingerprint.hpp"

namespace earprint {

namespace {

// Votes per query reach about 10^5 on the full catalog, so a comparison sort
// dominates matching. Tokens are non-negative and below 2^31: an LSD radix sort
// takes at most three counting passes, fewer for a small catalog. Buffers are
// reused per thread so a warm query allocates nothing here. Below a few
// thousand votes (small catalogs) a comparison sort is cheaper.
constexpr std::size_t kRadixMinimum = 4096;
constexpr int kDigitBits = 11;

constexpr int kMaxPasses = (31 + kDigitBits - 1) / kDigitBits;  // tokens are below 2^31

struct Scratch {
    std::vector<std::int32_t> votes;
    std::vector<std::int32_t> spare;
};

void radix_sort(std::vector<std::int32_t>& values, std::vector<std::int32_t>& spare,
                std::int32_t largest) {
    if (values.size() < kRadixMinimum) {
        std::sort(values.begin(), values.end());
        return;
    }
    const int bits = std::max(1, static_cast<int>(std::bit_width(static_cast<std::uint32_t>(largest))));
    const int passes = (bits + kDigitBits - 1) / kDigitBits;
    const int digit = (bits + passes - 1) / passes;
    const std::uint32_t mask = (std::uint32_t{1} << digit) - 1;
    // On the stack, not in thread-local storage: in the shared library GCC's
    // code for a thread-local histogram ran the sort 2.6x slower.
    std::array<std::array<std::uint32_t, (1 << kDigitBits) + 1>, kMaxPasses> counts;
    for (int p = 0; p < passes; ++p) std::fill_n(counts[p].begin(), mask + 2, 0u);
    for (const std::int32_t v : values) {
        const auto u = static_cast<std::uint32_t>(v);
        for (int p = 0; p < passes; ++p) ++counts[p][((u >> (p * digit)) & mask) + 1];
    }
    spare.resize(values.size());
    for (int p = 0; p < passes; ++p) {
        auto& start = counts[p];
        for (std::uint32_t d = 1; d <= mask + 1; ++d) start[d] += start[d - 1];
        const int shift = p * digit;
        for (const std::int32_t v : values) {
            spare[start[(static_cast<std::uint32_t>(v) >> shift) & mask]++] = v;
        }
        values.swap(spare);
    }
}

}  // namespace

Index::Index(std::span<const std::int32_t> postings, std::span<const std::int64_t> offsets,
             std::shared_ptr<const void> owner)
    : postings_(postings), offsets_(offsets), owner_(std::move(owner)) {
    if (offsets_.size() != kKeys + 1) throw std::invalid_argument("Expected 2^21 + 1 offsets");
    if (offsets_.front() != 0 ||
        offsets_.back() != static_cast<std::int64_t>(postings_.size())) {
        throw std::invalid_argument("Offsets must span the posting list");
    }
    if (!std::is_sorted(offsets_.begin(), offsets_.end())) {
        throw std::invalid_argument("Offsets must be non-decreasing");
    }
    for (const std::int32_t value : postings_) {
        // A 16-bit track and 12-bit frame slot. Frames themselves use 11 bits.
        if (value < 0 || (value & 4095) > 2047) throw std::invalid_argument("Malformed posting");
    }
}

struct Index::Storage {
    std::vector<std::int32_t> postings;
    std::vector<std::int64_t> offsets;
};

Index::Index(const std::shared_ptr<const Storage>& storage)
    : Index(storage->postings, storage->offsets, storage) {}

Index::Index(std::vector<std::int32_t> postings, std::vector<std::int64_t> offsets)
    : Index(std::make_shared<const Storage>(Storage{std::move(postings), std::move(offsets)})) {}

Index Index::borrow(std::span<const std::int32_t> postings, std::span<const std::int64_t> offsets,
                    std::shared_ptr<const void> owner) {
    return Index(postings, offsets, std::move(owner));
}

Index Index::build(std::span<const std::span<const std::uint32_t>> tracks) {
    if (tracks.empty() || tracks.size() > kMaxTracks) {
        throw std::invalid_argument("Expected 1 to 65535 indexed clips");
    }
    std::size_t total = 0;
    for (const auto& pairs : tracks) total += pairs.size();
    if (total > std::numeric_limits<std::uint32_t>::max()) {
        throw std::length_error("Posting count exceeds 32-bit offsets");
    }
    // Counting sort by key. Scattering tracks in catalog order leaves each key's
    // run ordered by track; only frames within a track may need sorting.
    // 32-bit counts and cursors halve the table while building; the index
    // itself stores 64-bit offsets, the layout Python keeps.
    std::vector<std::uint32_t> starts(kKeys + 1, 0);
    for (const auto& pairs : tracks) {
        for (const std::uint32_t p : pairs) ++starts[key_of(p) + 1];
    }
    for (std::size_t k = 0; k < kKeys; ++k) starts[k + 1] += starts[k];
    std::vector<std::uint32_t> cursor(starts.begin(), starts.end() - 1);
    std::vector<std::int32_t> postings(total);
    for (std::size_t track = 0; track < tracks.size(); ++track) {
        const auto id = static_cast<std::int32_t>(track << 12);
        for (const std::uint32_t p : tracks[track]) {
            postings[cursor[key_of(p)]++] = id | static_cast<std::int32_t>(frame_of(p));
        }
    }
    for (std::size_t k = 0; k < kKeys; ++k) {
        const auto first = postings.begin() + starts[k];
        const auto last = postings.begin() + starts[k + 1];
        if (!std::is_sorted(first, last)) std::sort(first, last);
    }
    std::vector<std::int64_t> offsets(starts.begin(), starts.end());
    return Index(std::move(postings), std::move(offsets));
}

std::optional<Vote> Index::peak(std::span<const std::uint32_t> pairs, std::int64_t budget) const {
    if (budget < 0) throw std::invalid_argument("Budget must be non-negative");
    // Bound work on frequent hashes. Rarer events carry more information.
    std::vector<std::uint32_t> use;
    use.reserve(pairs.size());
    for (std::size_t i = 0; i < pairs.size(); ++i) {
        const std::uint32_t key = key_of(pairs[i]);
        const std::int64_t count = std::int64_t{offsets_[key + 1]} - offsets_[key];
        if (count > 0 && count <= kCommonHash) use.push_back(static_cast<std::uint32_t>(i));
    }
    if (std::cmp_greater(use.size(), budget)) {
        // np.linspace(0, n - 1, budget, dtype=int): floor(i * step), last = n - 1.
        std::vector<std::uint32_t> spread(static_cast<std::size_t>(budget));
        const double step = budget > 1 ? static_cast<double>(use.size() - 1) /
                                             static_cast<double>(budget - 1)
                                       : 0.0;
        for (std::size_t i = 0; i < spread.size(); ++i) {
            spread[i] = use[static_cast<std::size_t>(std::floor(static_cast<double>(i) * step))];
        }
        if (budget > 1) spread.back() = use.back();
        use = std::move(spread);
    }
    if (use.empty()) return std::nullopt;

    std::size_t total = 0;
    for (const std::uint32_t i : use) {
        const std::uint32_t key = key_of(pairs[i]);
        total += static_cast<std::size_t>(offsets_[key + 1] - offsets_[key]);
    }
    // Resolve the thread-local buffers once: GCC otherwise calls the TLS
    // wrapper on every access inside the loops below.
    thread_local Scratch scratch;
    std::vector<std::int32_t>& votes = scratch.votes;
    std::vector<std::int32_t>& spare = scratch.spare;
    votes.resize(total);
    std::int32_t largest = 0;
    std::size_t n = 0;
    for (const std::uint32_t i : use) {
        const std::uint32_t key = key_of(pairs[i]);
        // Bias signed offsets by 2048 so subtraction cannot borrow a track bit.
        const std::int32_t bias = 2048 - static_cast<std::int32_t>(frame_of(pairs[i]));
        const auto first = static_cast<std::size_t>(offsets_[key]);
        const auto last = static_cast<std::size_t>(offsets_[key + 1]);
        for (std::size_t p = first; p < last; ++p) {
            const std::int32_t v = postings_[p] + bias;
            largest = std::max(largest, v);
            votes[n++] = v;
        }
    }
    radix_sort(votes, spare, largest);
    // Longest run; the first (smallest token) wins ties, like argmax.
    std::int32_t token = votes[0];
    std::size_t best = 0;
    for (std::size_t i = 0; i < votes.size();) {
        std::size_t j = i + 1;
        while (j < votes.size() && votes[j] == votes[i]) ++j;
        if (j - i > best) {
            best = j - i;
            token = votes[i];
        }
        i = j;
    }
    return Vote{token >> 12, token, static_cast<std::int32_t>(best),
                static_cast<std::int32_t>(use.size())};
}

double token_offset(std::int32_t token) noexcept {
    return static_cast<double>(((token & 4095) - 2048) * kHop) / kRate;
}

template <typename T>
std::optional<Hit> Index::match(std::span<const T> audio, std::int64_t budget,
                                std::int64_t min_votes) const {
    const std::vector<std::uint32_t> pairs = landmarks(audio);
    const std::optional<Vote> vote = peak(pairs, budget);
    if (!vote || vote->votes < min_votes) return std::nullopt;
    return Hit{vote->track, token_offset(vote->token), vote->votes};
}

template <typename T>
std::optional<Hit> Index::aligned_match(std::span<const T> audio,
                                        std::span<const std::int64_t> shifts, std::int64_t budget,
                                        std::int64_t min_votes) const {
    // Different frame origins can recover peaks near analysis-window boundaries.
    std::optional<Hit> best;
    for (const std::int64_t shift : shifts) {
        if (shift < 0) throw std::invalid_argument("Shifts must be non-negative");
        const std::size_t start = std::min(audio.size(), static_cast<std::size_t>(shift));
        const std::optional<Hit> hit = match(audio.subspan(start), budget, min_votes);
        if (hit && (!best || hit->votes > best->votes)) {
            best = Hit{hit->track, hit->offset - static_cast<double>(shift) / kRate, hit->votes};
        }
    }
    return best;
}

template std::optional<Hit> Index::match(std::span<const float>, std::int64_t, std::int64_t) const;
template std::optional<Hit> Index::match(std::span<const double>, std::int64_t,
                                         std::int64_t) const;
template std::optional<Hit> Index::aligned_match(std::span<const float>,
                                                 std::span<const std::int64_t>, std::int64_t,
                                                 std::int64_t) const;
template std::optional<Hit> Index::aligned_match(std::span<const double>,
                                                 std::span<const std::int64_t>, std::int64_t,
                                                 std::int64_t) const;

}  // namespace earprint
