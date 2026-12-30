// A track's total hits bound its strongest offset. Group postings by track,
// then reuse one offset histogram for candidates that could reach the runner-up.
export class Voting {
  private heads: Int32Array;
  private totals: Uint32Array;
  private touched: Uint32Array;
  private offsets = new Uint16Array(4096);
  private next = new Uint32Array(4096);
  private bins = new Uint32Array(4096);
  private used = 0;
  private tracks = 0;
  constructor(size: number) {
    this.heads = new Int32Array(size);
    this.totals = new Uint32Array(size);
    this.touched = new Uint32Array(size);
  }
  add(id: number, offset: number) {
    const pos = ++this.used;
    if (pos === this.next.length) {
      const next = new Uint32Array(pos * 2),
        offsets = new Uint16Array(pos * 2);
      next.set(this.next);
      offsets.set(this.offsets);
      this.next = next;
      this.offsets = offsets;
    }
    if (!this.totals[id]++) this.touched[this.tracks++] = id;
    this.offsets[pos] = offset + 2048;
    this.next[pos] = this.heads[id];
    this.heads[id] = pos;
  }
  finish() {
    let count = 0,
      id = 0,
      best = -2048,
      rival = 0;
    const tied = new Set<number>();
    for (let i = 0; i < this.tracks; i++) {
      const track = this.touched[i],
        hits = this.totals[track],
        head = this.heads[track];
      this.heads[track] = this.totals[track] = 0;
      if (hits < rival || (hits === rival && rival < count)) continue;
      let peak = 1,
        offset = this.offsets[head];
      if (hits > 1) {
        for (let j = head; j; j = this.next[j]) {
          const k = this.offsets[j],
            n = ++this.bins[k];
          if (n > peak || (n === peak && k < offset)) {
            peak = n;
            offset = k;
          }
        }
        for (let j = head; j; j = this.next[j]) this.bins[this.offsets[j]] = 0;
      }
      if (peak > count) {
        tied.clear();
        rival = count;
      } else if (peak === count) {
        rival = count;
        tied.add(Math.max(id, track));
        if (track > id) continue;
      } else {
        rival = Math.max(rival, peak);
        continue;
      }
      id = track;
      best = offset - 2048;
      count = peak;
    }
    this.used = this.tracks = 0;
    return { id, best, count, rival, tied };
  }
}
