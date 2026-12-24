// An agent of its own for a test: mock device, temporary folders, a free port.
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test as base } from "@playwright/test";

const bin = process.env.ARMLAB_BIN ?? join(import.meta.dirname, "../../.venv/bin/armlab");

function freePort(): Promise<number> {
  return new Promise((resolve) => {
    const server = createServer().listen(0, "127.0.0.1", () => {
      const { port } = server.address() as { port: number };
      server.close(() => resolve(port));
    });
  });
}

export class Agent {
  private process?: ChildProcess;
  private readonly home = mkdtempSync(join(tmpdir(), "armlab-e2e-"));
  private readonly env = {
    ...process.env, ARMLAB_CONFIG_DIR: join(this.home, "config"),
    ARMLAB_DATA_DIR: join(this.home, "data"), ARMLAB_STATE_DIR: join(this.home, "state"),
  };
  constructor(readonly port: number, private readonly args: string[] = []) {}

  async start() {
    this.process = spawn(bin, ["serve", "--device", "mock", "--no-open", "--port", `${this.port}`, ...this.args], { env: this.env, stdio: "ignore" });
    for (let i = 0; i < 400; i++) {
      try { if ((await fetch(`http://127.0.0.1:${this.port}/api/health`)).ok) return; } catch { /* not yet */ }
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    throw new Error("the agent did not start");
  }
  signal(name: NodeJS.Signals) { this.process!.kill(name); }
  async kill() {
    const { process } = this;
    if (!process || process.exitCode !== null || process.signalCode !== null) return;
    const gone = new Promise((resolve) => process.once("exit", resolve));
    process.kill("SIGKILL");
    await gone;
  }
  /** A one-time address that pairs a browser, for the new panel ("/next") or the current one ("/"). */
  link(path: "/next" | "/" = "/next") {
    const url = execFileSync(bin, ["panel", "--port", `${this.port}`, "--url"], { env: this.env, encoding: "utf8" }).trim();
    return url.replace(/\/(#pair=)/, `${path}$1`);
  }
  clean() { rmSync(this.home, { recursive: true, force: true }); }
}

/** `fault`: what the mock device does wrong (test.use). */
export const test = base.extend<{ agent: Agent; fault: string }>({
  fault: ["", { option: true }],
  agent: async ({ fault }, provide) => {
    const agent = new Agent(await freePort(), fault ? ["--mock-fault", fault] : []);
    await agent.start();
    await provide(agent);
    await agent.kill();
    agent.clean();
  },
});
export { expect } from "@playwright/test";
