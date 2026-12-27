import { readFileSync } from "node:fs";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { vi } from "vitest";
import { live } from "../api/live";
import { App } from "../App";
import type { SceneFile } from "../pages/scenes/catalog";
import { edits, useDraft } from "../pages/scenes/useDraft";
import { resetConfig } from "../state/config";
import { resetRecording } from "../state/recording";
import { resetScenes } from "../state/scenes";
import { ack, json, resetPanel, robot, screenWidth } from "./panel";

export const examples = JSON.parse(readFileSync("../tests/fixtures/scene3d.json", "utf8")) as { scene: SceneFile }[];
export const desk = examples.find(({ scene }) => scene.title === "Tidy desk")!.scene;
/** What was sent to the agent, and what it answers when that is not the usual. */
export const net = { posted: [] as { path: string; body: Record<string, unknown> }[], replies: {} as Record<string, () => Response | Promise<Response>> };

export function openDesk() {
  localStorage.clear();
  screenWidth(1366);
  location.hash = "#/scenes/edit/desk";
  net.posted = []; net.replies = {};
  resetConfig(); resetScenes(); resetRecording(); edits.close();
  vi.spyOn(live, "camera").mockReturnValue(() => {});
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "POST") net.posted.push({ path, body: init.body ? JSON.parse(String(init.body)) : null });
    if (net.replies[path]) return net.replies[path]();
    if (path === "/api/robot") return json(robot);
    if (path === "/api/scenes") return json({ scenes: [{ name: "cube", builtin: true, title: "" }, { name: "desk", builtin: false, title: "Tidy desk" }] });
    if (path === "/api/scenes/desk") return json({ name: "desk", builtin: false, revision: "r1", scene: desk });
    if (path.endsWith("/save")) return json({ ok: true, revision: "r2" });
    return path === "/api/cmd" ? ack("x") : json({ ok: true });
  }));
}
export async function show(over: Parameters<typeof resetPanel>[0] = {}) {
  resetPanel({ state: "DISCONNECTED", sim: true, sim_scene: "cube", ...over });
  render(<App />);
  await screen.findByRole("button", { name: "Save" });
}
export const things = () => within(screen.getByRole("group", { name: "Contents" }));
export const details = () => within(screen.getByRole("group", { name: "Details" }));
export const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
export const scene = () => useDraft.getState().scene!;
export const mug = () => scene().objects.find(({ id }) => id === "mug")!;
export const slide = (label: string, value: number) => fireEvent.change(details().getByLabelText(label), { target: { value: String(value) } });
