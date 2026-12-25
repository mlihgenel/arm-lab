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

const page = (total: number, offset: number, of = offset) => ({ total, offset, fps: 30, cameras: [], quality_known: true, episodes: [{ index: of }] });
const asks = () => Object.keys(waiting);

test("a list of a dataset that was left does not fill the new one", async () => {
  const { result, rerender } = renderHook(({ of }) => useEpisodes(of, "1"), { initialProps: { of: "old" } });
  rerender({ of: "new" });
  await answer("/api/episodes?dataset_id=new&around=0", page(1, 0));
  await waitFor(() => expect(result.current.total).toBe(1));
  await answer("/api/episodes?dataset_id=old&around=0", page(7, 0));
  expect(result.current.total).toBe(1);
  rerender({ of: "third" });
  expect(result.current).toMatchObject({ rows: [], ready: false }); // nor is its own list shown for the next one
  expect(asks()).toContain("/api/episodes?dataset_id=third&around=0");
});

test("of a large dataset only the page of the asked episode is read", async () => {
  const { result, rerender } = renderHook(({ asked }) => useEpisodes("d", asked), { initialProps: { asked: "90001" } });
  await answer("/api/episodes?dataset_id=d&around=90000", page(100_000, 90_000));
  await waitFor(() => expect(result.current.rows).toEqual([{ index: 90_000 }]));
  expect(asks()).toHaveLength(1);
  rerender({ asked: "1" });
  await answer("/api/episodes?dataset_id=d&around=0", page(100_000, 0));
  await waitFor(() => expect(result.current.rows).toEqual([{ index: 0 }]));
  expect(asks()).toHaveLength(2);
});

test("an episode that is not there, or no number, is asked for once", async () => {
  const { result, rerender } = renderHook(({ asked }) => useEpisodes("d", asked), { initialProps: { asked: "77" } });
  await answer("/api/episodes?dataset_id=d&around=76", page(1, 0));
  await waitFor(() => expect(result.current.total).toBe(1));
  expect(result.current.ready).toBe(true);
  for (const asked of ["9007199254740993", "-1", "x", "0"]) {
    rerender({ asked });
    expect(result.current.ready).toBe(true); // the first page is there already
  }
  expect(asks()).toHaveLength(1);
});
