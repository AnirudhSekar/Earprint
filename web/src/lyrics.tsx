import { useEffect, useRef, useState } from "react";
import { Mic, ArrowUpRight, FileText } from "lucide-react";

const words = (text: string) =>
  text
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/['’]/g, "")
    .match(/[\p{L}\p{N}]+/gu) ?? [];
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

type Speech = {
  processLocally: boolean;
  lang: string;
  start(): void;
  abort(): void;
  stop(): void;
  onresult:
    | ((event: {
        results: ArrayLike<ArrayLike<{ transcript: string }>>;
      }) => void)
    | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
};
type Engine = {
  new (): Speech;
  available?: (options: {
    langs: string[];
    processLocally: true;
  }) => Promise<string>;
  install?: (options: {
    langs: string[];
    processLocally: true;
  }) => Promise<boolean>;
};
const speech = window as Window & {
  SpeechRecognition?: Engine;
  webkitSpeechRecognition?: Engine;
};
const Engine = speech.SpeechRecognition ?? speech.webkitSpeechRecognition;

export function Lyrics() {
  const [text, setText] = useState("");
  const [sheets, setSheets] = useState<Sheet[]>([]);
  const [hits, setHits] = useState<ReturnType<typeof findLines> | null>(null);
  const [message, setMessage] = useState("");
  const [listening, setListening] = useState(false);
  const [install, setInstall] = useState(false);
  const [loading, setLoading] = useState(false);
  const mic = useRef<Speech | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      mic.current?.abort();
    };
  }, []);
  function update(value: string) {
    setText(value.slice(0, 250));
    setHits(null);
  }
  async function dictate() {
    if (mic.current) {
      mic.current.stop();
      return;
    }
    const fallback =
      "Local English dictation is unavailable. Type the words instead.";
    if (!Engine) return setMessage(fallback);
    setMessage("");
    setLoading(true);
    try {
      const rec = new Engine();
      if (!("processLocally" in rec)) return setMessage(fallback);
      rec.processLocally = true;
      if (!rec.processLocally) throw Error();
      rec.lang = "en-US";
      const opts = { langs: [rec.lang], processLocally: true as const };
      if (install) {
        if (!(await Engine.install?.(opts))) throw Error();
        setInstall(false);
        setMessage("English installed. Tap the mic to begin.");
        return;
      }
      const status = await Engine.available?.(opts);
      if (status === "downloadable" && Engine.install) {
        setInstall(true);
        setMessage(
          "Download the browser’s English language pack to dictate offline.",
        );
        return;
      }
      if (status && status !== "available") throw Error();
      if (!mounted.current) return;
      rec.onresult = (e) => update(e.results[0][0].transcript);
      rec.onerror = () =>
        setMessage(
          "Couldn’t hear the words. Check microphone access or type them.",
        );
      rec.onend = () => {
        mic.current = null;
        setListening(false);
      };
      rec.start();
      mic.current = rec;
      setListening(true);
    } catch {
      setMessage(fallback);
    } finally {
      setLoading(false);
    }
  }
  async function load(files: File[]) {
    if (!files.length) return;
    if (files.length > 200 || files.reduce((n, f) => n + f.size, 0) > 2_000_000)
      return setMessage("Choose up to 200 lyric sheets totaling 2 MB.");
    try {
      const next = await Promise.all(
        files.map(async (f) => ({
          name: f.name.replace(/\.(txt|lrc)$/i, ""),
          tokens: words((await f.text()).replace(/\[[^\]\n]{1,80}\]/g, "")),
        })),
      );
      setSheets(next);
      setHits(null);
      setMessage("");
    } catch {
      setMessage("Unable to open those files. Choose TXT or LRC.");
    }
  }
  return (
    <section className="lyricBox">
      <h1>What words do you remember?</h1>
      <p>Type a line or sing it slowly. Check the words before searching.</p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setHits(findLines(text, sheets));
        }}
      >
        <textarea
          aria-label="Lyrics"
          placeholder="A line from the song…"
          value={text}
          maxLength={250}
          onChange={(e) => update(e.target.value)}
        />
        <div className="actions">
          <button type="button" disabled={loading} onClick={dictate}>
            <Mic size={16} />
            {listening
              ? "Stop listening"
              : install
                ? "Install English"
                : "Dictate"}
          </button>
          {!sheets.length && words(text).length >= 3 ? (
            <a
              className="primary"
              target="_blank"
              rel="noreferrer"
              href={
                "https://music.apple.com/us/search?term=" +
                encodeURIComponent(text.trim())
              }
            >
              Apple Music <ArrowUpRight size={15} />
            </a>
          ) : (
            <button className="primary" disabled={words(text).length < 3}>
              {sheets.length ? "Search lyrics" : "Apple Music"}
            </button>
          )}
        </div>
      </form>
      <p role="status">{listening ? "Listening in English…" : message}</p>
      {!sheets.length && (
        <p>
          Enter at least three words. Opening Apple Music shares only the text
          with Apple.
        </p>
      )}
      {hits && sheets.length > 0 && (
        <div className="suggestions" aria-live="polite">
          {hits.map((r, i) => (
            <strong key={i}>{r.name}</strong>
          ))}
          {sheets.length > 0 && !hits.length && (
            <p>No similar line in your files.</p>
          )}
          <a
            target="_blank"
            rel="noreferrer"
            href={
              "https://music.apple.com/us/search?term=" +
              encodeURIComponent(text.trim())
            }
          >
            Search Apple Music <ArrowUpRight size={15} />
          </a>
          <p>
            Only opening this link shares the words with Apple. Audio stays
            here.
          </p>
        </div>
      )}
      <input
        type="file"
        ref={picker}
        hidden
        multiple
        accept=".lrc,.txt"
        onChange={(e) => {
          void load(Array.from(e.target.files ?? []));
          e.target.value = "";
        }}
      />
      <button className="sheetPicker" onClick={() => picker.current?.click()}>
        <FileText size={16} />
        {sheets.length
          ? sheets.length + " files · Replace"
          : "Add your own lyric sheets"}
      </button>
      <p>
        Optional TXT or LRC files stay in memory until you leave this mode. Name
        each file after its song.
      </p>
    </section>
  );
}
