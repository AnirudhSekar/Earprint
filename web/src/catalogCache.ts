export type Asset = { file: string; sha256: string; bytes: number };
let opening: Promise<IDBDatabase> | undefined;

async function transact<T>(
  mode: IDBTransactionMode,
  action: (s: IDBObjectStore) => IDBRequest<T>,
) {
  try {
    opening ??= new Promise((resolve, reject) => {
      const request = indexedDB.open("earprint-public-catalog", 1);
      request.onupgradeneeded = () =>
        request.result.createObjectStore("assets");
      request.onerror = request.onblocked = () =>
        reject(Error("Storage unavailable"));
      request.onsuccess = () => resolve(request.result);
    });
    const db = await opening;
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction("assets", mode);
      const request = action(tx.objectStore("assets"));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = tx.onerror = () => reject(tx.error);
    });
  } catch {
    // Private browsing, denied storage and full quotas must not prevent a search.
    return undefined;
  }
}

export async function prune(assets: Asset[]) {
  const live = new Set(assets.map((a) => a.sha256));
  const keys = await transact("readonly", (s) => s.getAllKeys());
  for (const key of keys ?? [])
    if (!live.has(String(key)))
      await transact("readwrite", (s) => s.delete(key));
}

async function valid(buffer: ArrayBuffer, asset: Asset) {
  if (buffer.byteLength !== asset.bytes) return false;
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", buffer));
  return (
    Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("") ===
    asset.sha256
  );
}
export async function download(asset: Asset, signal: AbortSignal) {
  signal.throwIfAborted();
  const stored = await transact("readonly", (s) => s.get(asset.sha256));
  if (stored instanceof ArrayBuffer && (await valid(stored, asset)))
    return stored;
  const buffer = await retrieve(asset, signal, true);
  if (!(await valid(buffer, asset)))
    throw Error("Catalog verification failed. Reload and retry.");
  await transact("readwrite", (s) => s.put(buffer, asset.sha256));
  return buffer;
}

async function retrieve(
  asset: Asset,
  signal: AbortSignal,
  retry: boolean,
): Promise<ArrayBuffer> {
  try {
    const response = await fetch("/catalog/" + asset.file, {
      cache: "no-store",
      signal,
    });
    if (!response.ok) {
      if (response.status < 500)
        throw Error("Catalog unavailable. Reload and retry.");
      throw new TypeError("Catalog temporarily unavailable.");
    }
    return await response.arrayBuffer();
  } catch (error) {
    signal.throwIfAborted();
    if (!retry || !(error instanceof TypeError)) throw error;
    await new Promise((resolve) => setTimeout(resolve, 200));
    return retrieve(asset, signal, false);
  }
}
