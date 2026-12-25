import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { json } from "../test/panel";
import { useEpisodes, useJoints } from "./episodes";

let waiting: Record<string, (answer: Response) => void>;
beforeEach(() => {
  waiting = {};
  vi.stubGlobal("fetch", vi.fn((path: string) => new Promise((done) => { waiting[path] = done; })));
});
afterEach(() => { vi.unstubAllGlobals(); });
const answer = (path: string, body: unknown) => act(async () => { waiting[path]!(body instanceof ArrayBuffer ? new Response(body) : json(body)); });
const none = new Float32Array(0).buffer;

test("values of an episode that was left are never those of the one that is shown", async () => {
  const { result, rerender } = renderHook(({ index }) => useJoints("d", index), { initialProps: { index: 0 } });
  rerender({ index: 1 });
  await answer("/api/episodes/1?dataset_id=d", { index: 1 });
  await answer("/api/episodes/1/frames?dataset_id=d", none);
  await waitFor(() => expect(result.current.joints?.detail.index).toBe(1));
  await answer("/api/episodes/0?dataset_id=d", { index: 0 }); // late
  await answer("/api/episodes/0/frames?dataset_id=d", none);
  expect(result.current.joints?.detail.index).toBe(1);
  rerender({ index: 2 });
  expect(result.current.joints).toBeNull(); // not those of episode 1
});

test("a list of a dataset that was left does not fill the new one, nor is it read on", async () => {
  const page = (total: number, offset: number) => ({ total, offset, fps: 30, cameras: [], quality_known: true, episodes: [{ index: offset }] });
  const { result, rerender } = renderHook(({ of }) => useEpisodes(of), { initialProps: { of: "old" } });
  rerender({ of: "new" });
  await answer("/api/episodes?dataset_id=new&offset=0", page(1, 0));
  await waitFor(() => expect(result.current.total).toBe(1));
  await answer("/api/episodes?dataset_id=old&offset=0", page(7, 0));
  expect(result.current.total).toBe(1);
  expect(Object.keys(waiting).filter((path) => path.includes("offset=1"))).toEqual([]);
});
