// pybind11 bindings. Python code should call these through earprint.native,
// which normalizes dtypes and falls back to the reference implementation.
#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstring>
#include <memory>
#include <string>
#include <utility>
#include <optional>
#include <span>
#include <stdexcept>
#include <vector>

#include "earprint/fingerprint.hpp"
#include "earprint/index.hpp"

namespace py = pybind11;
using earprint::Hit;
using earprint::Index;

namespace {

using F32 = py::array_t<float, py::array::c_style>;
using F64 = py::array_t<double, py::array::c_style>;

// Calls fn with a span over 1-D C-contiguous float32 or float64 PCM. The GIL is
// released only around native work; the caller keeps the array alive.
template <typename Fn>
auto with_pcm(const py::array& audio, Fn&& fn) {
    if (audio.ndim() != 1) throw py::value_error("Expected mono PCM in a 1-D array");
    const auto c_order = py::array::c_style;
    if (py::isinstance<F32>(audio) && (audio.flags() & c_order)) {
        std::span<const float> pcm(static_cast<const float*>(audio.data()),
                                   static_cast<std::size_t>(audio.shape(0)));
        py::gil_scoped_release release;
        return fn(pcm);
    }
    if (py::isinstance<F64>(audio) && (audio.flags() & c_order)) {
        std::span<const double> pcm(static_cast<const double*>(audio.data()),
                                    static_cast<std::size_t>(audio.shape(0)));
        py::gil_scoped_release release;
        return fn(pcm);
    }
    throw py::type_error("Expected contiguous native-endian float32 or float64 PCM");
}

template <typename T>
py::array_t<T> to_numpy(std::span<const T> values) {
    py::array_t<T> out(static_cast<py::ssize_t>(values.size()));
    if (!values.empty()) std::memcpy(out.mutable_data(), values.data(), values.size() * sizeof(T));
    return out;
}

template <typename T>
py::array_t<T> to_numpy(const std::vector<T>& values) {
    return to_numpy(std::span<const T>(values));
}

// Keeps NumPy arrays alive for a borrowed index. The last copy of an index can
// be released from any thread, so the deleter takes the GIL.
std::shared_ptr<const void> keep_alive(py::object a, py::object b) {
    auto* held = new std::pair<py::object, py::object>(std::move(a), std::move(b));
    return std::shared_ptr<const void>(held, [](const void* p) {
        py::gil_scoped_acquire gil;
        delete static_cast<const std::pair<py::object, py::object>*>(p);
    });
}

template <typename T>
std::span<const T> aligned_span(const py::array_t<T, py::array::c_style | py::array::forcecast>& a,
                                const char* name) {
    if (a.ndim() != 1) throw py::value_error(std::string(name) + " must be 1-D");
    if (!(a.flags() & py::detail::npy_api::NPY_ARRAY_ALIGNED_)) {
        throw py::value_error(std::string(name) + " must be aligned");
    }
    return {a.data(), static_cast<std::size_t>(a.size())};
}

py::object hit_tuple(const std::optional<Hit>& hit) {
    if (!hit) return py::none();
    return py::make_tuple(hit->track, hit->offset, hit->votes);
}

}  // namespace

PYBIND11_MODULE(earprint_native, m) {
    m.doc() = "C++20 fingerprint extraction and matching for Earprint's compact index";
    m.attr("HOP") = earprint::kHop;
    m.attr("RATE") = earprint::kRate;

    m.def("taper", [] {
        const auto& t = earprint::taper();
        return to_numpy(std::vector<float>(t.begin(), t.end()));
    });

    m.def(
        "spectrum",
        [](const py::array& audio) {
            std::vector<double> values =
                with_pcm(audio, [](auto pcm) { return earprint::spectrum(pcm); });
            py::array_t<double> out(std::vector<py::ssize_t>{
                static_cast<py::ssize_t>(values.size() / earprint::kBins), earprint::kBins});
            if (!values.empty()) {
                std::memcpy(out.mutable_data(), values.data(), values.size() * sizeof(double));
            }
            return out;
        },
        py::arg("audio"), "Magnitude spectrum, frames x 256, with bins 0-2 zeroed.");

    m.def(
        "landmarks",
        [](const py::array& audio) {
            return to_numpy(with_pcm(audio, [](auto pcm) { return earprint::landmarks(pcm); }));
        },
        py::arg("audio"), "Packed uint32 pairs, identical to fingerprinting.landmarks.");

    py::class_<Index>(m, "Index")
        .def(py::init([](const py::array_t<std::int32_t, py::array::c_style | py::array::forcecast>&
                                 postings,
                             const py::array_t<std::int64_t, py::array::c_style | py::array::forcecast>&
                                 offsets) {
                 // Borrow the arrays (converted first only if their dtype or
                 // layout differs) instead of copying the posting list. The
                 // index holds references, so the arrays outlive it; callers
                 // must not modify them.
                 const auto p = aligned_span(postings, "postings");
                 const auto o = aligned_span(offsets, "offsets");
                 auto owner = keep_alive(postings, offsets);
                 std::optional<Index> index;
                 std::string error;
                 {
                     py::gil_scoped_release release;
                     try {
                         index.emplace(Index::borrow(p, o, owner));
                     } catch (const std::invalid_argument& e) {
                         error = e.what();
                     }
                 }
                 if (!index) throw py::value_error(error);
                 return std::move(*index);
             }),
             py::arg("postings"), py::arg("offsets"))
        .def_static(
            "build",
            [](const std::vector<py::array_t<std::uint32_t, py::array::c_style>>& tracks) {
                std::vector<std::span<const std::uint32_t>> spans;
                spans.reserve(tracks.size());
                for (const auto& a : tracks) {
                    if (a.ndim() != 1) throw py::value_error("Expected 1-D packed pairs");
                    spans.emplace_back(a.data(), static_cast<std::size_t>(a.size()));
                }
                py::gil_scoped_release release;
                return Index::build(spans);
            },
            py::arg("tracks"))
        .def_property_readonly("postings", [](const Index& i) { return to_numpy(i.postings()); })
        .def_property_readonly("offsets",
                               [](const Index& i) {
                                   return to_numpy(i.offsets());
                               })
        .def(
            "peak",
            [](const Index& index,
               const py::array_t<std::uint32_t, py::array::c_style | py::array::forcecast>& pairs,
               std::int64_t budget) -> py::object {
                std::span<const std::uint32_t> view(pairs.data(),
                                                    static_cast<std::size_t>(pairs.size()));
                std::optional<earprint::Vote> vote;
                {
                    py::gil_scoped_release release;
                    vote = index.peak(view, budget);
                }
                if (!vote) return py::none();
                return py::make_tuple(vote->track, vote->token, vote->votes, vote->selected);
            },
            py::arg("pairs"), py::arg("budget") = 600)
        .def(
            "match",
            [](const Index& index, const py::array& audio, std::int64_t budget,
               std::int64_t min_votes) {
                return hit_tuple(with_pcm(
                    audio, [&](auto pcm) { return index.match(pcm, budget, min_votes); }));
            },
            py::arg("audio"), py::arg("budget") = 200, py::arg("min_votes") = 6)
        .def(
            "aligned_match",
            [](const Index& index, const py::array& audio, std::vector<std::int64_t> shifts,
               std::int64_t budget, std::int64_t min_votes) {
                return hit_tuple(with_pcm(audio, [&](auto pcm) {
                    return index.aligned_match(pcm, shifts, budget, min_votes);
                }));
            },
            py::arg("audio"), py::arg("shifts") = std::vector<std::int64_t>{0, earprint::kHop / 2},
            py::arg("budget") = 600, py::arg("min_votes") = 12);
}
