import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUpRight,
  ArrowRight,
  Search,
  Plus,
  HardDrive,
  Disc3,
  Trash2,
  X,
  ChevronLeft,
  ChevronRight,
  LoaderCircle,
} from "lucide-react";
import { browse, type Track } from "./catalog";
import { entries, importTrack, remove, type Entry } from "./personal";

export function Cover({ code }: { code: string }) {
  let seed = 13;
  for (const c of code) seed = (seed * 31 + c.charCodeAt(0)) >>> 0;
  seed = Math.imul(seed ^ (seed >>> 16), 2654435761) >>> 0;
  const colors = [
    "#78efd4",
    "#ad99ff",
    "#f5a588",
    "#95c6ff",
    "#dfeb84",
    "#ef92bc",
  ];
  return (
    <span
      className={"cover shape" + (seed % 4)}
      aria-hidden="true"
      style={{ color: colors[(seed >>> 3) % colors.length] }}
    >
      <i style={{ transform: "rotate(" + (seed % 180) + "deg)" }} />
    </span>
  );
}
export function musicBrainz(title: string, artist: string, id?: string) {
  if (id && /^[a-f0-9-]{36}$/i.test(id))
    return "https://musicbrainz.org/recording/" + id;
  return (
    "https://musicbrainz.org/search?type=recording&method=indexed&query=" +
    encodeURIComponent([title, artist].filter(Boolean).join(" "))
  );
}
function normalize(text: string) {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}
const pageSize = 20;

export function Library({
  catalog,
  personal,
  start,
  onRemove,
}: {
  catalog: boolean;
  personal: boolean;
  start: (privateMode: boolean) => void;
  onRemove: (id: string) => void;
}) {
  const [mine, setMine] = useState(personal || !catalog);
  const [tracks, setTracks] = useState<Track[]>([]);
  const [files, setFiles] = useState<Entry[]>([]);
  const [busy, setBusy] = useState(false);
  const [warning, setWarning] = useState("");
  const [progress, setProgress] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [deleting, setDeleting] = useState("");
  const [retry, setRetry] = useState(0);
  const picker = useRef<HTMLInputElement>(null);
  const job = useRef<AbortController | null>(null);
  const heading = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const token = new AbortController();
    setBusy(true);
    setWarning("");
    const load = mine
      ? entries().then((v) => {
          if (!token.signal.aborted) setFiles(v);
        })
      : browse(token.signal).then((v) => {
          if (!token.signal.aborted) setTracks(v);
        });
    load
      .catch(() => {
        if (!token.signal.aborted)
          setWarning(
            mine
              ? "Browser storage is unavailable. Allow site storage to add files."
              : "Could not load the catalog. Check your connection.",
          );
      })
      .finally(() => {
        if (!token.signal.aborted) setBusy(false);
      });
    return () => {
      token.abort();
      job.current?.abort();
    };
  }, [mine, retry]);
  async function add(items: File[]) {
    if (!items.length || job.current) return;
    const token = new AbortController();
    job.current = token;
    const problems: string[] = [];
    setWarning("");
    setQuery("");
    setPage(0);
    for (const [i, item] of items.entries()) {
      if (token.signal.aborted) break;
      setProgress("Indexing " + (i + 1) + " of " + items.length);
      try {
        const row = await importTrack(item, token.signal);
        setFiles((prev) => [row, ...prev]);
      } catch (e) {
        if (!token.signal.aborted)
          problems.push(item.name + " — " + (e as Error).message);
      }
    }
    if (problems.length)
      setWarning(
        problems.slice(0, 3).join(" · ") +
          (problems.length > 3
            ? " · " + (problems.length - 3) + " more skipped"
            : ""),
      );
    job.current = null;
    setProgress("");
  }
  const rows = useMemo(
    () =>
      mine
        ? files.map((f) => ({
            id: f.id,
            name: f.name,
            artist: "On this device",
            seconds: f.duration,
            mbid: undefined,
          }))
        : tracks.map(([id, name, artist, mbid]) => ({
            id,
            name: name || "FMA " + id,
            artist: artist || "Unknown artist",
            seconds: 0,
            mbid,
          })),
    [mine, files, tracks],
  );
  const filtered = useMemo(() => {
    const terms = normalize(query.trim()).split(/\s+/);
    return query.trim()
      ? rows.filter((t) => {
          const key = normalize(t.name + " " + t.artist + " " + t.id);
          return terms.every((s) => key.includes(s));
        })
      : rows;
  }, [query, rows]);
  const last = Math.max(0, Math.ceil(filtered.length / pageSize) - 1);
  const current = Math.min(last, page);
  function turn(n: number) {
    setPage(n);
    heading.current?.scrollIntoView({ block: "start" });
  }
  function switchTab(next: boolean) {
    setMine(next);
    setDeleting("");
    setQuery("");
    setPage(0);
  }
  return (
    <section className="container sub library">
      <div className="heading">
        <h1>Library</h1>
        <button
          className="launch"
          disabled={busy || !!progress || !rows.length}
          onClick={() => start(mine)}
        >
          Identify <ArrowRight size={16} />
        </button>
      </div>
      <div className="shelf">
        {catalog && (
          <button
            disabled={!!progress}
            aria-pressed={!mine}
            onClick={() => switchTab(false)}
          >
            <Disc3 size={17} />
            FMA Medium
          </button>
        )}
        <button aria-pressed={mine} onClick={() => switchTab(true)}>
          <HardDrive size={17} />
          My library
        </button>
      </div>
      {mine ? (
        <div className="importPanel">
          <div>
            <h2>Index your own recordings</h2>
            <p>
              Choose audio you have permission to use, up to 10 minutes and 64
              MiB each. Only filenames, durations and fingerprints are saved in
              this browser.
            </p>
          </div>
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            accept="audio/*,.wav,.mp3,.m4a,.flac,.ogg"
            onChange={(e) => {
              const items = Array.from(e.target.files ?? []);
              e.target.value = "";
              void add(items);
            }}
          />
          {progress ? (
            <button onClick={() => job.current?.abort()} className="primary">
              <X size={16} />
              Cancel
            </button>
          ) : (
            <button
              className="primary"
              disabled={busy}
              onClick={() => picker.current?.click()}
            >
              <Plus size={18} />
              Add files
            </button>
          )}
        </div>
      ) : (
        <p>
          Search the indexed excerpts by track, artist or FMA ID. Open a result
          to look it up on MusicBrainz.
        </p>
      )}
      {progress && <p role="status">{progress}…</p>}
      {warning && (
        <div className="notice" role="alert">
          {warning}
          <button onClick={() => setRetry((r) => r + 1)}>Reload</button>
        </div>
      )}
      <div ref={heading} className="find">
        <Search size={19} />
        <input
          type="search"
          placeholder={mine ? "Search your files" : "Search library"}
          aria-label="Search library"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setPage(0);
          }}
        />
        <span aria-live="polite">
          {filtered.length.toLocaleString("en-US")}{" "}
          {filtered.length === 1 ? "track" : "tracks"}
        </span>
      </div>
      {busy ? (
        <div className="empty">
          <LoaderCircle className="spin" />
          Loading library…
        </div>
      ) : filtered.length === 0 ? (
        <div className="empty">
          <Disc3 />
          <h2>{query ? "No tracks found" : "No tracks yet"}</h2>
          <p>
            {query
              ? "Try a different name or ID."
              : "Add a recording to match clips against it."}
          </p>
        </div>
      ) : (
        <>
          <div className="tracklist">
            {filtered
              .slice(current * pageSize, (current + 1) * pageSize)
              .map((t) => {
                const label = (
                  <>
                    <Cover code={t.id} />
                    <span className="trackText">
                      <strong>{t.name}</strong>
                      <small>{t.artist}</small>
                    </span>
                  </>
                );
                return mine ? (
                  <div className="song" key={t.id}>
                    {label}
                    {deleting === t.id ? (
                      <>
                        <button onClick={() => setDeleting("")}>Cancel</button>
                        <button
                          className="remove"
                          onClick={async () => {
                            try {
                              await remove(t.id);
                              setFiles((old) =>
                                old.filter((x) => x.id !== t.id),
                              );
                              setDeleting("");
                              onRemove(t.id);
                            } catch {
                              setWarning("Could not remove this recording.");
                            }
                          }}
                        >
                          Remove
                        </button>
                      </>
                    ) : (
                      <>
                        <small>
                          {Math.floor(t.seconds / 60)}:
                          {String(Math.floor(t.seconds % 60)).padStart(2, "0")}
                        </small>
                        <button
                          onClick={() => setDeleting(t.id)}
                          aria-label={"Remove " + t.name}
                        >
                          <Trash2 size={17} />
                        </button>
                      </>
                    )}
                  </div>
                ) : (
                  <a
                    className="song"
                    href={musicBrainz(t.name, t.artist, t.mbid)}
                    key={t.id}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {label}
                    <small>#{t.id}</small>
                    <ArrowUpRight size={17} />
                  </a>
                );
              })}
          </div>
          {last > 0 && (
            <div className="paging">
              <button disabled={!current} onClick={() => turn(current - 1)}>
                <ChevronLeft size={17} />
                Previous
              </button>
              <span>
                {current + 1} / {last + 1}
              </span>
              <button
                disabled={current === last}
                onClick={() => turn(current + 1)}
              >
                Next
                <ChevronRight size={17} />
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
