#include "earprint/fft.hpp"

#include <cmath>
#include <numbers>

namespace earprint {
namespace {

// exp(-2 pi i k / n), exact at multiples of a quarter turn.
template <typename S>
void unit(int k, int n, S& re, S& im) {
    k %= n;
    if (k * 4 % n == 0) {
        static constexpr S kCos[] = {1, 0, -1, 0};
        static constexpr S kSin[] = {0, -1, 0, 1};
        re = kCos[k * 4 / n];
        im = kSin[k * 4 / n];
        return;
    }
    const long double angle = -2.0L * std::numbers::pi_v<long double> * k / n;
    re = static_cast<S>(std::cos(angle));
    im = static_cast<S>(std::sin(angle));
}

}  // namespace

template <typename S>
RealFft512<S>::RealFft512() {
    for (int half = 4; half < kHalf; half *= 2) {
        const int step = kHalf / (2 * half);
        for (int j = 0; j < half; ++j) {
            unit(j * step, kHalf, stage_re_[half - 4 + j], stage_im_[half - 4 + j]);
        }
    }
    for (int k = 0; k < kHalf; ++k) unit(k, kSize, split_re_[k], split_im_[k]);
    for (int i = 0; i < kHalf; ++i) {
        int r = 0;
        for (int bit = 1, v = i; bit < kHalf; bit <<= 1, v >>= 1) r = (r << 1) | (v & 1);
        reverse_[i] = r;
    }
}

template <typename S>
const RealFft512<S>& RealFft512<S>::shared() {
    static const RealFft512 instance;  // thread-safe initialization since C++11
    return instance;
}

template <typename S>
template <typename T>
void RealFft512<S>::transform(const T* x, Buffer<T>& out, Buffer<T>& scratch) const noexcept {
    T* re = scratch.re.data();
    T* im = scratch.im.data();
    // Pack even and odd samples as one 256-point complex sequence in
    // bit-reversed order, then run radix-2 decimation in time. The first two
    // stages multiply by exactly 1 and -i, so they are written out.
    for (int n = 0; n < kHalf; n += 4) {
        T r[4];
        T i[4];
        for (int q = 0; q < 4; ++q) {
            const int src = reverse_[n + q];
            r[q] = x[2 * src];
            i[q] = x[2 * src + 1];
        }
        const T r0 = r[0] + r[1], i0 = i[0] + i[1];
        const T r1 = r[0] - r[1], i1 = i[0] - i[1];
        const T r2 = r[2] + r[3], i2 = i[2] + i[3];
        const T r3 = r[2] - r[3], i3 = i[2] - i[3];
        re[n] = r0 + r2;
        im[n] = i0 + i2;
        re[n + 2] = r0 - r2;
        im[n + 2] = i0 - i2;
        // (r3 + i i3) * -i = i3 - i r3
        re[n + 1] = r1 + i3;
        im[n + 1] = i1 - r3;
        re[n + 3] = r1 - i3;
        im[n + 3] = i1 + r3;
    }
    // Remaining stages half = 4 .. 128, fused in pairs (h, 2h) so each pass
    // keeps four points in registers. The operations and their order are those
    // of two radix-2 stages, so results equal the unfused transform exactly.
    for (int h = 4; h < kHalf; h *= 4) {
        const S* w1r = stage_re_.data() + h - 4;
        const S* w1i = stage_im_.data() + h - 4;
        const S* w2r = stage_re_.data() + 2 * h - 4;
        const S* w2i = stage_im_.data() + 2 * h - 4;
        for (int base = 0; base < kHalf; base += 4 * h) {
            T* r = re + base;
            T* i = im + base;
            for (int j = 0; j < h; ++j) {
                const int a = j, b = j + h, c = j + 2 * h, d = j + 3 * h;
                // Stage h: (a, b) and (c, d) share twiddle j.
                T tr = r[b] * w1r[j] - i[b] * w1i[j];
                T ti = r[b] * w1i[j] + i[b] * w1r[j];
                const T ar = r[a] + tr, ai = i[a] + ti;
                const T br = r[a] - tr, bi = i[a] - ti;
                tr = r[d] * w1r[j] - i[d] * w1i[j];
                ti = r[d] * w1i[j] + i[d] * w1r[j];
                const T cr = r[c] + tr, ci = i[c] + ti;
                const T dr = r[c] - tr, di = i[c] - ti;
                // Stage 2h: (a, c) with twiddle j and (b, d) with twiddle j + h.
                tr = cr * w2r[j] - ci * w2i[j];
                ti = cr * w2i[j] + ci * w2r[j];
                r[a] = ar + tr;
                i[a] = ai + ti;
                r[c] = ar - tr;
                i[c] = ai - ti;
                tr = dr * w2r[b] - di * w2i[b];
                ti = dr * w2i[b] + di * w2r[b];
                r[b] = br + tr;
                i[b] = bi + ti;
                r[d] = br - tr;
                i[d] = bi - ti;
            }
        }
    }
    // Split into the spectrum of the real input:
    // X[k] = E + w^k O, E = (Z[k] + conj Z[256-k]) / 2, O = (Z[k] - conj Z[256-k]) / 2i.
    for (int k = 0; k < kHalf; ++k) {
        const int m = (kHalf - k) & (kHalf - 1);
        const T er = S(0.5) * (re[k] + re[m]);
        const T ei = S(0.5) * (im[k] - im[m]);
        const T orr = S(0.5) * (im[k] + im[m]);
        const T oi = S(-0.5) * (re[k] - re[m]);
        out.re[k] = er + (split_re_[k] * orr - split_im_[k] * oi);
        out.im[k] = ei + (split_re_[k] * oi + split_im_[k] * orr);
    }
}

template class RealFft512<double>;
template class RealFft512<float>;
template void RealFft512<double>::transform(const double*, Buffer<double>&,
                                            Buffer<double>&) const noexcept;
template void RealFft512<double>::transform(const Lanes*, Buffer<Lanes>&,
                                            Buffer<Lanes>&) const noexcept;
template void RealFft512<float>::transform(const float*, Buffer<float>&,
                                           Buffer<float>&) const noexcept;
template void RealFft512<float>::transform(const Lanes32*, Buffer<Lanes32>&,
                                           Buffer<Lanes32>&) const noexcept;

}  // namespace earprint
