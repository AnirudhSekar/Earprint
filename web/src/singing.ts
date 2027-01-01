import { words, sameSong } from "./ranking";
import { enhance } from "./vocal";
import { lookup } from "./words";

export const singingEnabled =
  import.meta.env.VITE_SINGING === "1" && location.hostname === "127.0.0.1";

// Require corroboration from two strong catalog entries with distinct credits
// or a second transcription with steady backing sounds reduced.
export async function singingMatch(audio: Float32Array, signal: AbortSignal) {
  if (!singingEnabled) return [];
  async function candidates(input: Float32Array, strict: boolean) {
    const response = await fetch("/sing", {
      method: "POST",
      redirect: "error",
      headers: { "Content-Type": "application/octet-stream" },
      body: input.slice().buffer,
      signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
    });
    if (!response.ok) throw Error("Local transcription failed");
    const tokens = words(await response.text());
    return tokens.length < 3 ? [] : lookup(tokens, [], signal, strict);
  }
  const first = await candidates(audio, true);
  if (!first.length) return [];
  const artist = (name: string) => name.split(" · ")[1]?.toLowerCase();
  if (
    first
      .slice(1)
      .some(
        (other) =>
          sameSong(first[0], other) &&
          artist(other) &&
          artist(first[0]) &&
          artist(other) !== artist(first[0]),
      )
  )
    return [first[0]];
  const second = await candidates(enhance(audio), false);
  return second.length && sameSong(first[0], second[0]) ? [first[0]] : [];
}
