// Dense hash-offset table and aligned voting, ported from src/earprint/matching.py.
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <span>
#include <vector>

namespace earprint {

inline constexpr std::size_t kKeys = std::size_t{1} << 21;  // 8 + 8 + 5 key bits
inline constexpr std::int64_t kCommonHash = 512;            // postings above this are ignored
inline constexpr std::size_t kMaxTracks = 65535;            // 16-bit track identifiers

// Winning (track, offset) bin of one query, before any acceptance threshold.
struct Vote {
    std::int32_t track;     // index into the catalog order used to build the index
    std::int32_t token;     // track << 12 | (reference frame - query frame + 2048)
    std::int32_t votes;     // pairs that agree on this bin
    std::int32_t selected;  // query pairs that contributed postings
};

// A thresholded result in the units Python reports.
struct Hit {
    std::int32_t track;
    double offset;  // seconds, start of the query within the reference
    std::int32_t votes;
};

class Index {
public:
    // Adopts Python's layout: postings are (track << 12 | frame) ordered by key,
    // then value; offsets has 2^21 + 1 monotonic entries ending at postings.size().
    Index(std::vector<std::int32_t> postings, std::vector<std::int64_t> offsets);

    // Reads the same layout from memory the caller owns, without copying it.
    // `owner` keeps that memory alive and unchanged for the life of the index
    // and of every copy; the Python binding passes the NumPy arrays here.
    static Index borrow(std::span<const std::int32_t> postings,
                        std::span<const std::int64_t> offsets, std::shared_ptr<const void> owner);

    // Builds the same layout from packed pairs, one span per track.
    static Index build(std::span<const std::span<const std::uint32_t>> tracks);

    std::span<const std::int32_t> postings() const noexcept { return postings_; }
    std::span<const std::int64_t> offsets() const noexcept { return offsets_; }

    // Search.peak(pairs, spread=True, budget=budget, details=False).
    std::optional<Vote> peak(std::span<const std::uint32_t> pairs, std::int64_t budget) const;

    // Search.match(samples, budget=budget, min_votes=min_votes).
    template <typename T>
    std::optional<Hit> match(std::span<const T> audio, std::int64_t budget,
                             std::int64_t min_votes) const;

    // matching.aligned_match(search, audio, shifts, budget, min_votes).
    template <typename T>
    std::optional<Hit> aligned_match(std::span<const T> audio, std::span<const std::int64_t> shifts,
                                     std::int64_t budget, std::int64_t min_votes) const;

private:
    struct Storage;
    explicit Index(const std::shared_ptr<const Storage>& storage);
    Index(std::span<const std::int32_t> postings, std::span<const std::int64_t> offsets,
          std::shared_ptr<const void> owner);

    std::span<const std::int32_t> postings_;
    std::span<const std::int64_t> offsets_;
    std::shared_ptr<const void> owner_;  // immutable storage shared by copies
};

// Offset in seconds for a vote token, computed as Python does.
double token_offset(std::int32_t token) noexcept;

}  // namespace earprint
