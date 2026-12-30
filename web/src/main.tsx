import { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  AudioLines,
  Disc3,
  HardDrive,
  History,
  Mic,
  Upload,
  ArrowUpRight,
  SlidersHorizontal,
  X,
  Trash2,
  Check,
  ArrowRight,
  LoaderCircle,
  Square,
  Database,
  FileAudio,
  ChevronRight,
} from "lucide-react";
import { Lyrics } from "./lyrics";
import { suggest } from "./melody";
import { Waves } from "./waves";
import { Explorer } from "./explorer";
import * as catalog from "./catalog";
import * as local from "./browser";
import {
  browserOnly,
  hosted,
  origin,
  api,
  nameOf,
  subtitle,
  type Session,
  type Result,
} from "./types";
import { Library, Cover, musicBrainz } from "./library";
import * as personal from "./personal";
import "./style.css";
import "./theme.css";

const nav = [
  ["identify", "Identify"],
  ["library", "Library"],
  ["explore", "Explore"],
  ["history", "History"],
] as const;
const pages = nav.filter(([key]) => key !== "library" || browserOnly);
const route = () =>
  pages.find((n) => n[0] === location.hash.slice(1))?.[0] || "identify";
function Logo() {
  return (
    <a className="logo" href="#identify">
      <img alt="" width="34" height="34" src="/icon.svg" />
      Earprint
    </a>
  );
}

function App() {
  const [page, setPage] = useState(route);
  const [health, setHealth] = useState<number | null>(null);
  const [history, setHistory] = useState<Result[]>([]);
  const [phase, setPhase] = useState<
    "idle" | "waiting" | "listening" | "searching"
  >("idle");
  const [meter, setMeter] = useState<AnalyserNode | null>(null);
  const [mode, setMode] = useState<"Recording" | "Melody" | "Lyrics">(
    "Recording",
  );
  const [suggestions, setSuggestions] = useState<string[] | null>(null);
  const melody = mode === "Melody";
  const [clipSeconds, setDuration] = useState(5);
  const duration = melody ? 10 : clipSeconds;
  const [remaining, setRemaining] = useState(5);
  const [adaptive, setAdaptive] = useState(false);
  const [drag, setDrag] = useState(false);
  const [error, setError] = useState("");
  const [session, setSession] = useState<Session | null>(null);
  const [example, setExample] = useState<Session | null>(null);
  const [selected, setSelected] = useState<Result | null>(null);
  const [loadingDemo, setLoadingDemo] = useState(false);
  const [useExample, setUseExample] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const settings = useRef<HTMLDialogElement>(null);
  const job = useRef<AbortController | null>(null);
  const [reference, setReference] = useState("");
  const refPicker = useRef<HTMLInputElement>(null);
  const hasCatalog = browserOnly && import.meta.env.VITE_CATALOG === "1";
  const [custom, setCustom] = useState(false);
  const [progress, setProgress] = useState("");
  const [privateMode, setPrivateMode] = useState(false);
  const useCatalog = hasCatalog && (!custom || melody) && !privateMode;
  const needsReference =
    browserOnly && !melody && !reference && !useCatalog && !privateMode;
  const busy = phase !== "idle";
  const refresh = () =>
    !hosted &&
    api<Result[]>("/history")
      .then(setHistory)
      .catch(() => setError("Could not load history."));
  useEffect(() => {
    const check = () =>
      api<{ tracks: number }>("/health")
        .then((r) => setHealth(r.tracks))
        .catch(() => setHealth(null));
    if (!browserOnly) check();
    refresh();
    const onRoute = () => {
      job.current?.abort();
      setError("");
      setConfirm(false);
      setSelected(null);
      setMode("Recording");
      setSuggestions(null);
      setPage(route());
      refresh();
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", onRoute);
    const timer = browserOnly ? undefined : setInterval(check, 30000);
    return () => {
      clearInterval(timer);
      window.removeEventListener("hashchange", onRoute);
      job.current?.abort();
    };
  }, []);
  async function analyze(blob: Blob, token: AbortController) {
    if (token.signal.aborted) return;
    setPhase("searching");
    if (melody) {
      setProgress("Comparing melodies…");
      const audio = await local.decode(blob, 15);
      token.signal.throwIfAborted();
      const names = await suggest(
        audio,
        privateMode || !hasCatalog,
        token.signal,
      );
      if (!token.signal.aborted) setSuggestions(names);
      return;
    }
    const form = new FormData();
    form.append("file", blob, blob instanceof File ? blob.name : "recording");
    setProgress("");
    const r = privateMode
      ? await personal.identify(blob, token.signal, setProgress)
      : useCatalog
        ? await catalog.recognize(
            await local.decode(blob, 15),
            token.signal,
            setProgress,
            setHealth,
          )
        : browserOnly
          ? await local.identify(blob)
          : await api<Session>("/recognize?explain=true&adaptive=" + adaptive, {
              method: "POST",
              body: form,
              signal: token.signal,
            });
    if (token.signal.aborted) return;
    if (hosted) {
      const { analysis, ...summary } = r;
      setHistory((rows) => [summary, ...rows].slice(0, 50));
    }
    setSession(r);
    setSelected(r);
    setUseExample(false);
    refresh();
  }
  async function start(input?: File) {
    if (job.current) return;
    if (needsReference) {
      refPicker.current?.click();
      return;
    }
    const token = new AbortController();
    job.current = token;
    setSuggestions(null);
    setError("");
    setSelected(null);
    let stream: MediaStream | undefined,
      ctx: AudioContext | undefined,
      clock = 0,
      timeout = 0;
    const release = () => {
      clearTimeout(timeout);
      clearInterval(clock);
      stream?.getTracks().forEach((t) => t.stop());
      if (ctx && ctx.state !== "closed") void ctx.close();
      setMeter(null);
    };
    try {
      if (input) {
        if (input.size > 8 * 1024 * 1024)
          throw Error("Choose a file up to 8 MiB and 1–15 seconds long.");
        await analyze(input, token);
        return;
      }
      setPhase("waiting");
      if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder)
        throw Error(
          "Recording needs microphone support on localhost or HTTPS. You can upload a clip instead.",
        );
      ctx = new AudioContext();
      await ctx.resume();
      if (token.signal.aborted) return;
      const media = navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
      });
      stream = await new Promise<MediaStream>((resolve, reject) => {
        token.signal.addEventListener(
          "abort",
          () => reject(new Error("Cancelled")),
          { once: true },
        );
        media.then((s) => {
          if (token.signal.aborted) s.getTracks().forEach((t) => t.stop());
          else resolve(s);
        }, reject);
      });
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      ctx.createMediaStreamSource(stream).connect(analyser);
      const recorder = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      await new Promise<void>((resolve, reject) => {
        recorder.ondataavailable = (e) => chunks.push(e.data);
        recorder.onstop = () => resolve();
        recorder.onerror = () =>
          reject(Error("Recording failed. Try a different microphone."));
        const stop = () => {
          if (recorder.state !== "inactive") recorder.stop();
        };
        recorder.start();
        setMeter(analyser);
        setPhase("listening");
        setRemaining(duration);
        const end = Date.now() + duration * 1000;
        clock = window.setInterval(
          () => setRemaining(Math.max(0, Math.ceil((end - Date.now()) / 1000))),
          100,
        );
        timeout = window.setTimeout(stop, duration * 1000);
        token.signal.addEventListener("abort", stop, { once: true });
      });
      release();
      await analyze(new Blob(chunks, { type: recorder.mimeType }), token);
    } catch (e) {
      if (!token.signal.aborted)
        setError(
          e instanceof DOMException
            ? input
              ? "This file could not be decoded. Try WAV or MP3."
              : "Microphone unavailable. Check your browser permissions or upload a clip."
            : String((e as Error).message),
        );
    } finally {
      release();
      job.current = null;
      setPhase("idle");
    }
  }
  const demo = async () => {
    setLoadingDemo(true);
    setError("");
    try {
      setExample(hosted ? local.demo() : await api<Session>("/demo"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoadingDemo(false);
    }
  };
  useEffect(() => {
    if (
      page === "explore" &&
      (!session || useExample) &&
      !example &&
      !loadingDemo
    )
      void demo();
  }, [page, useExample]);
  const current = useExample || !session ? example : session;
  const rows = (list: Result[]) =>
    list.map((item, i) => (
      <button key={i} className="row" onClick={() => setSelected(item)}>
        <span className="thumb">
          {item.track ? <AudioLines /> : <FileAudio />}
        </span>
        <span>
          <strong>{nameOf(item)}</strong>
          <small>
            {item.artist || item.track || "No recording identified"}
          </small>
        </span>
        <span className="rowVotes">{item.votes} votes</span>
        <small>{item.duration_seconds.toFixed(1)}s</small>
        <ChevronRight size={17} />
      </button>
    ));
  const info = selected && (
    <div className="details">
      {selected.track && <Cover code={selected.track} />}
      <span>{nameOf(selected)}</span>
      <small>{subtitle(selected)}</small>
      {selected.track?.startsWith("fma_") && selected.title && (
        <a
          className="metadataLink"
          href={musicBrainz(
            selected.title,
            selected.artist || "",
            selected.recordingId,
          )}
          target="_blank"
          rel="noreferrer"
        >
          MusicBrainz <ArrowUpRight size={14} />
        </a>
      )}
      {selected.ties && (
        <details>
          <summary>{selected.ties.length} equally strong matches</summary>
          {selected.ties.map((item) => (
            <p key={item}>{item}</p>
          ))}
        </details>
      )}
      <div className="stats">
        {[
          ["Duration", selected.duration_seconds.toFixed(1) + " s"],
          [
            "Offset",
            selected.offset_seconds == null
              ? "—"
              : selected.offset_seconds.toFixed(2) + " s",
          ],
          ["Aligned votes", selected.votes],
          ["Match time", selected.match_ms.toFixed(1) + " ms"],
        ].map(([label, value]) => (
          <div key={label}>
            <b>{value}</b>
            <small>{label}</small>
          </div>
        ))}
      </div>
    </div>
  );
  return (
    <>
      <header>
        <div className="bar">
          <Logo />
          <nav>
            {pages.map(([key, label]) => (
              <a
                href={"#" + key}
                aria-current={page === key ? "page" : undefined}
                key={key}
              >
                {label}
              </a>
            ))}
          </nav>
          {browserOnly ? (
            <a
              href="#library"
              className="source"
              aria-label="Choose recognition library"
            >
              {privateMode ? <HardDrive size={16} /> : <Disc3 size={17} />}
              {privateMode
                ? "My library"
                : useCatalog
                  ? "FMA Medium"
                  : "On device"}
              <ChevronRight size={14} />
            </a>
          ) : (
            <div className="health">
              <i className={health === null ? "off" : ""} />
              {health === null
                ? "Connecting"
                : health.toLocaleString("en-US") + " tracks"}
            </div>
          )}
        </div>
      </header>
      <main>
        {browserOnly && page === "library" && (
          <Library
            catalog={hasCatalog}
            personal={privateMode}
            start={(mine) => {
              local.clearReference();
              setReference("");
              setCustom(false);
              setMode("Recording");
              setPrivateMode(mine);
              location.hash = "identify";
            }}
            onRemove={(id) => {
              const track = "private/" + id;
              setHistory((old) =>
                old.filter(
                  (x) =>
                    x.track !== track &&
                    !(x.track?.startsWith("private/") && x.ties),
                ),
              );
              if (
                session?.track === track ||
                (session?.track?.startsWith("private/") && session.ties)
              )
                setSession(null);
            }}
          />
        )}
        {page === "identify" && (
          <>
            <div
              className="methods"
              role="group"
              aria-label="Recognition method"
            >
              {(["Recording", "Melody", "Lyrics"] as const)
                .filter((m) => m !== "Melody" || browserOnly)
                .map((m) => (
                  <button
                    key={m}
                    disabled={busy}
                    aria-pressed={m === mode}
                    onClick={() => {
                      setMode(m);
                      setSelected(null);
                      setError("");
                      setSuggestions(null);
                    }}
                  >
                    {m}
                  </button>
                ))}
            </div>
            {mode === "Lyrics" ? (
              <Lyrics />
            ) : (
              <section
                className={"hero " + phase}
                onDragOver={(e) => {
                  e.preventDefault();
                  if (!needsReference) setDrag(true);
                }}
                onDragLeave={(e) => {
                  if (!e.currentTarget.contains(e.relatedTarget as Node))
                    setDrag(false);
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  setDrag(false);
                  if (!needsReference && e.dataTransfer.files[0])
                    void start(e.dataTransfer.files[0]);
                }}
              >
                {drag && (
                  <div className="drop">Drop a short audio file here</div>
                )}
                <div className="scene">
                  <Waves meter={meter} busy={busy} />
                  <div className="rings">
                    <div className="scale" aria-hidden="true">
                      {Array.from({ length: 96 }, (_, i) => (
                        <i
                          key={i}
                          style={{ transform: "rotate(" + i * 3.75 + "deg)" }}
                        />
                      ))}
                    </div>
                    <button
                      className="record"
                      aria-label={
                        needsReference
                          ? "Add reference"
                          : busy
                            ? "Cancel recognition"
                            : "Start listening"
                      }
                      onClick={() =>
                        busy ? job.current?.abort() : void start()
                      }
                    >
                      {needsReference ? (
                        <Upload />
                      ) : phase === "searching" ? (
                        <LoaderCircle className="spin" />
                      ) : busy ? (
                        <Square fill="currentColor" />
                      ) : (
                        <Mic strokeWidth={1.7} />
                      )}
                    </button>
                  </div>
                </div>
                {selected ? (
                  <>
                    <div aria-live="polite">{info}</div>
                    <div className="actions">
                      <button onClick={() => setSelected(null)}>
                        Try again
                      </button>
                      <a
                        className="primary"
                        href="#explore"
                        onClick={() => setUseExample(false)}
                      >
                        Explore match <ArrowRight size={16} />
                      </a>
                    </div>
                  </>
                ) : (
                  <>
                    <div aria-live="polite">
                      <h1>
                        {phase === "listening"
                          ? "Listening… " + remaining + "s"
                          : phase === "waiting"
                            ? "Allow microphone access"
                            : phase === "searching"
                              ? progress.split("\n")[0] ||
                                "Finding fingerprints…"
                              : melody
                                ? "Sing or hum a tune"
                                : needsReference
                                  ? "Add a reference clip"
                                  : "Tap to identify"}
                      </h1>
                      <p>
                        {melody && !busy
                          ? "Sing one clear melody for 10 seconds. Experimental · " +
                            (privateMode || !hasCatalog
                              ? "My library"
                              : "FMA Medium") +
                            " only."
                          : needsReference
                            ? "Choose 1–40 seconds of audio, then match an excerpt. Your files stay in this tab."
                            : busy
                              ? phase === "searching" && progress.includes("\n")
                                ? progress.split("\n")[1] + " · Tap to cancel."
                                : "Tap the center button to cancel."
                              : "Listen for " +
                                duration +
                                " seconds or upload a short audio clip." +
                                (origin
                                  ? " Audio is sent to " + origin + "."
                                  : "")}
                      </p>
                    </div>
                    <div className="actions">
                      {needsReference ? (
                        <button
                          className="primary"
                          onClick={() => refPicker.current?.click()}
                        >
                          Choose audio
                        </button>
                      ) : (
                        <>
                          <button
                            disabled={busy}
                            onClick={() => file.current?.click()}
                          >
                            <Upload size={17} />
                            Upload audio
                          </button>
                          {!melody && (
                            <button
                              className={"settings " + (adaptive ? "on" : "")}
                              aria-label="Recognition settings"
                              title="Recognition settings"
                              disabled={busy}
                              onClick={() => settings.current?.showModal()}
                            >
                              <SlidersHorizontal size={18} />
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  </>
                )}
                {browserOnly && !melody && (
                  <>
                    <input
                      hidden
                      type="file"
                      ref={refPicker}
                      accept="audio/*"
                      onChange={async (e) => {
                        const f = e.target.files?.[0];
                        e.target.value = "";
                        if (!f) return;
                        setError("");
                        try {
                          await local.addReference(f);
                          setReference(f.name);
                        } catch (e) {
                          setError((e as Error).message);
                        }
                      }}
                    />
                    {privateMode && !busy && !selected && (
                      <div className="alt">
                        {hasCatalog ? (
                          <button onClick={() => setPrivateMode(false)}>
                            Search FMA Medium
                          </button>
                        ) : (
                          <a href="#library">Manage files</a>
                        )}
                      </div>
                    )}
                    {hasCatalog &&
                      !privateMode &&
                      !busy &&
                      !selected &&
                      !reference && (
                        <div className="alt">
                          <button
                            onClick={() => {
                              setCustom(!custom);
                              setError("");
                            }}
                          >
                            {custom
                              ? "Search FMA Medium"
                              : "Use my own reference"}
                          </button>
                        </div>
                      )}
                    {reference && !busy && (
                      <div className="actions">
                        <small style={{ overflowWrap: "anywhere" }}>
                          {reference}
                        </small>
                        <button
                          onClick={() => {
                            local.clearReference();
                            setReference("");
                            setCustom(false);
                            setSelected(null);
                          }}
                        >
                          Remove reference
                        </button>
                      </div>
                    )}
                  </>
                )}
                <input
                  hidden
                  type="file"
                  ref={file}
                  accept="audio/*,.m4a,.webm,.ogg"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void start(f);
                    e.target.value = "";
                  }}
                />
                {melody && suggestions && (
                  <div className="suggestions" aria-live="polite">
                    <h2>
                      {suggestions.length
                        ? "Possible melodies"
                        : "No close melody"}
                    </h2>
                    {suggestions.map((name, i) => (
                      <strong key={i}>{name}</strong>
                    ))}
                    <p>
                      {suggestions.length
                        ? "Experimental suggestions. Check the recording to confirm."
                        : "Try another phrase or switch to Lyrics."}
                    </p>
                  </div>
                )}
              </section>
            )}
          </>
        )}
        {error && (
          <div role="alert">
            {error}
            <button aria-label="Dismiss" onClick={() => setError("")}>
              <X size={16} />
            </button>
          </div>
        )}
        {page === "identify" && (
          <div className="container">
            {history.length > 0 && (
              <div className="recent">
                <div className="heading">
                  <h2>Recent searches</h2>
                  <a href="#history">
                    View history <ArrowRight size={15} />
                  </a>
                </div>
                {history.slice(0, 3).map((item, i) => (
                  <a key={i} className="row" href="#history">
                    <span className="thumb">
                      <AudioLines />
                    </span>
                    <span>
                      <strong>{nameOf(item)}</strong>
                      <small>
                        {item.artist || item.track || "No recording identified"}
                      </small>
                    </span>
                    <small>{item.duration_seconds.toFixed(1)}s</small>
                    <ChevronRight size={17} />
                  </a>
                ))}
              </div>
            )}
            <div className={browserOnly ? "shortcuts" : "shortcuts solo"}>
              {browserOnly && (
                <a className="demo libraryCard" href="#library">
                  <span className="discArt" aria-hidden="true" />
                  <div>
                    <h2>Browse library</h2>
                    <p>
                      {hasCatalog
                        ? "Find a track or index your own files."
                        : "Add your own recordings."}
                    </p>
                  </div>
                  <span className="demoLink">
                    <ArrowUpRight size={19} />
                  </span>
                </a>
              )}
              <a
                className="demo"
                href="#explore"
                onClick={() => setUseExample(true)}
              >
                <div className="demoImage">
                  <svg
                    aria-hidden="true"
                    width="56"
                    height="56"
                    viewBox="0 0 56 56"
                  >
                    {Array.from({ length: 14 }, (_, i) => (
                      <ellipse
                        key={i}
                        cx="28"
                        cy="28"
                        rx="10"
                        ry="25"
                        stroke="currentColor"
                        strokeWidth=".9"
                        fill="none"
                        transform={"rotate(" + (i * 9 - 60) + " 28 28)"}
                      />
                    ))}
                  </svg>
                </div>
                <div>
                  <h2>How matching works</h2>
                  <p>Follow a clip from waveform to match.</p>
                </div>
                <span className="demoLink">
                  Try demo <ArrowUpRight size={17} />
                </span>
              </a>
            </div>
          </div>
        )}
        {page === "history" && (
          <section className="container sub">
            <div className="heading">
              <h1>History</h1>
              {history.length > 0 && (
                <button onClick={() => setConfirm(!confirm)}>
                  <Trash2 size={16} />
                  Clear history
                </button>
              )}
            </div>
            <p>
              Up to 50 recent searches{" "}
              {hosted ? "in this tab" : "on this local server"}. Audio is never
              saved.
            </p>
            {confirm && (
              <div className="confirm">
                Clear all results?
                <button onClick={() => setConfirm(false)}>Cancel</button>
                <button
                  onClick={async () => {
                    try {
                      if (!hosted) await api("/history", { method: "DELETE" });
                      setHistory([]);
                      setSession(null);
                      setSelected(null);
                      setConfirm(false);
                    } catch {
                      setError("Could not clear history.");
                    }
                  }}
                >
                  Clear all
                </button>
              </div>
            )}
            {selected && (
              <div className="panel">
                {info}
                <button onClick={() => setSelected(null)}>Close</button>
              </div>
            )}
            {history.length ? (
              rows(history)
            ) : (
              <div className="empty">
                <History />
                <h2>No searches yet</h2>
                <a href="#identify" className="primary">
                  Identify a song
                </a>
              </div>
            )}
          </section>
        )}
        {page === "explore" && (
          <section className="container sub">
            <div className="heading">
              <h1>Explore</h1>
              {session && (
                <button onClick={() => setUseExample(!useExample)}>
                  {useExample ? "My latest clip" : "Use demo"}
                </button>
              )}
            </div>
            {current ? (
              <Explorer
                key={current === example ? "demo" : "clip"}
                session={current}
                demo={current === example}
              />
            ) : loadingDemo ? (
              <p>Analyzing the demo…</p>
            ) : (
              <a className="primary" href="#identify">
                Identify a clip
              </a>
            )}
          </section>
        )}
      </main>
      <footer>
        <span>
          <Database size={13} />{" "}
          {mode === "Lyrics" ? (
            "On-device dictation"
          ) : browserOnly ? (
            useCatalog ? (
              <a href="/catalog-credits.txt" target="_blank" rel="noreferrer">
                FMA Medium · Defferrard et al.
              </a>
            ) : privateMode ? (
              "My library"
            ) : (
              "Browser preview"
            )
          ) : origin ? (
            "Remote catalog"
          ) : (
            "Local catalog"
          )}
        </span>
        <span>•</span>
        {origin && mode === "Recording"
          ? "Audio sent to recognition server"
          : "Audio stays on this device"}
      </footer>
      <dialog ref={settings}>
        <div className="heading">
          <h2>Recognition settings</h2>
          <button aria-label="Close" onClick={() => settings.current?.close()}>
            <X size={18} />
          </button>
        </div>
        <p>Recording length</p>
        <div className="segments">
          {[3, 5, 10].map((n) => (
            <button
              aria-pressed={n === duration}
              key={n}
              onClick={() => setDuration(n)}
            >
              {n} seconds
            </button>
          ))}
        </div>
        {!browserOnly && (
          <>
            <label>
              <input
                type="checkbox"
                checked={adaptive}
                onChange={(e) => setAdaptive(e.target.checked)}
              />
              Acoustic compensation
            </label>
            <p>
              Try extra matches for noise, pitch and speed changes. This can
              take longer and produce more false matches.
            </p>
          </>
        )}
        {useCatalog && (
          <p>
            Index downloads use up to 75 MB and are cached when storage is
            available.
          </p>
        )}
        <small>Uploads · 1–15 seconds · 8 MiB maximum</small>
        <button className="primary" onClick={() => settings.current?.close()}>
          Done <Check size={16} />
        </button>
      </dialog>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
