import { enabled, lookup } from "./words";
import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight } from "lucide-react";

import { words, combine } from "./ranking";
const empty: string[] = [];
export type Sheet = { name: string; tokens: string[] };

// Local alignment with free leading/trailing words and a one-word edit cost.
export function findLines(phrase: string, sheets: Sheet[]) {
  const q = words(phrase).slice(0, 40);
  if (q.length < 3) return [];
  return sheets
    .map(({ name, tokens }) => {
      const d = Array.from({ length: q.length + 1 }, (_, i) => i);
      let best = q.length;
      for (const token of tokens) {
        let left = 0;
        for (let i = 1; i <= q.length; i++) {
          const old = d[i];
          d[i] = Math.min(
            left + Number(token !== q[i - 1]),
            old + 1,
            d[i - 1] + 1,
          );
          left = old;
        }
        best = Math.min(best, d[q.length]);
        if (!best) break;
      }
      return { name, best };
    })
    .filter((r) => r.best <= q.length * 0.3)
    .sort((a, b) => a.best - b.best)
    .slice(0, 5);
}

export function Lyrics({
  initial = "",
  ranked,
  melodies = empty,
  notice = "",
}: {
  initial?: string;
  ranked: string[];
  melodies?: string[];
  notice?: string;
}) {
  const [text, setText] = useState(initial);
  const [sheets, setSheets] = useState<Sheet[]>([]);
  const [names, setNames] = useState(ranked);
  const [message, setMessage] = useState(notice);
  const matches = useMemo(
    () => findLines(text, sheets).map((x) => x.name),
    [text, sheets],
  );
  useEffect(() => {
    if (text === initial) {
      setNames(ranked);
      setMessage(notice);
      return;
    }
    const tokens = words(text);
    setNames([]);
    if (!enabled || tokens.length < 3) {
      setMessage(notice);
      return;
    }
    let live = true;
    setMessage("Looking up words…");
    const timer = setTimeout(async () => {
      try {
        const results = await lookup(tokens, melodies);
        if (live) {
          setNames(results);
          setMessage("");
        }
      } catch {
        if (live) setMessage("Word index unavailable.");
      }
    }, 180);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [text, notice, melodies, initial, ranked]);
  async function add(files: File[]) {
    if (files.length > 200 || files.reduce((n, f) => n + f.size, 0) > 2_000_000)
      return setMessage("Choose up to 200 sheets totaling 2 MB.");
    try {
      setSheets(
        await Promise.all(
          files.map(async (f) => ({
            name: f.name.replace(/\.(txt|lrc)$/i, ""),
            tokens: words((await f.text()).replace(/\[[^\]\n]{1,80}\]/g, "")),
          })),
        ),
      );
    } catch {
      setMessage("Could not read the lyric files.");
    }
  }
  const list = matches.length ? matches : combine(names, melodies);
  return (
    <div className="details suggestions">
      <small role="status">
        {list.length
          ? matches.length
            ? "Your lyric files"
            : names.length
              ? melodies.length
                ? "Possible songs"
                : "Possible lyric matches"
              : "Possible audio matches"
          : message || "No match found"}
      </small>
      {list[0] && (
        <span>
          {list[0].split(" · ")[0]}
          <em>{list[0].split(" · ").slice(1).join(" · ")}</em>
        </span>
      )}
      {list.slice(1).map((name, i) => (
        <strong key={i}>{name}</strong>
      ))}
      <textarea
        rows={2}
        aria-label="Lyrics"
        maxLength={250}
        value={text}
        placeholder="Type or correct the words…"
        onChange={(e) => setText(e.target.value)}
      />
      {message && list.length > 0 && <p>{message}</p>}
      {text.trim() && (
        <a
          href={
            "https://music.apple.com/us/search?term=" +
            encodeURIComponent(text.trim())
          }
          target="_blank"
          rel="noreferrer"
        >
          Search Apple Music <ArrowUpRight size={14} />
        </a>
      )}
      <details>
        <summary>Match your own lyric files</summary>
        <input
          type="file"
          accept=".txt,.lrc"
          multiple
          onChange={(e) => void add(Array.from(e.target.files ?? []))}
        />
      </details>
    </div>
  );
}
