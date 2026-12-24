import { tabToken } from "./http";

const TIMEOUT_MS = 15_000;
/** When each picture was taken, in seconds since the episode began, and the pictures. */
export interface TakePictures { times: number[]; frames: Blob[] }

/** The preview of the take that waits for a decision. `token`: its `phase_token`. */
export async function takePictures(token: string, gone: AbortSignal): Promise<TakePictures> {
  const response = await fetch(`/api/record/take?token=${encodeURIComponent(token)}`, {
    headers: { "X-Armlab-Tab": tabToken() }, signal: AbortSignal.any([gone, AbortSignal.timeout(TIMEOUT_MS)]),
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.arrayBuffer();
  const view = new DataView(data);
  const parts: ArrayBuffer[] = [];
  for (let at = 0; at < data.byteLength;) { // every part stands behind its length
    const end = at + 4 + view.getUint32(at);
    parts.push(data.slice(at + 4, end));
    at = end;
  }
  const { times } = JSON.parse(new TextDecoder().decode(parts[0])) as { times: number[] };
  return { times, frames: parts.slice(1).map((part) => new Blob([part], { type: "image/jpeg" })) };
}
