// An agent of its own for a test: mock device, temporary folders, a free port.
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { closeSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, openSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test as base, type Page } from "@playwright/test";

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
  private provider?: ChildProcess;
  private readonly home = mkdtempSync(join(tmpdir(), "armlab-e2e-"));
  private readonly env: NodeJS.ProcessEnv = {
    ...process.env, ANTHROPIC_API_KEY: "", ARMLAB_CONFIG_DIR: join(this.home, "config"),
    ARMLAB_DATA_DIR: join(this.home, "data"), ARMLAB_STATE_DIR: join(this.home, "state"),
    HF_HOME: join(this.home, "hf"), HF_TOKEN: "", HUGGING_FACE_HUB_TOKEN: "", // never the login of this computer
  };
  /** What the agent said; a failed test keeps it. */
  readonly log = join(this.home, "agent.log");
  constructor(readonly port: number, private readonly args: string[] = [], cameras: string[] = [], private readonly device: string[] = ["--device", "mock"]) {
    if (!cameras.length) return;
    // The mock device with more cameras.
    const mock = readFileSync(join(import.meta.dirname, "../../armlab/devices/mock.yaml"), "utf8");
    const front = /^ {2}front:\n((?: {4}.*\n)+)/m.exec(mock)!;
    mkdirSync(join(this.home, "config/devices"), { recursive: true });
    writeFileSync(join(this.home, "config/devices/mock.yaml"),
      mock.replace(front[0], front[0] + cameras.map((name) => `  ${name}:\n${front[1]!.replace("mock://front", `mock://${name}`)}`).join("")));
  }

  async start() {
    const log = openSync(this.log, "a");
    this.process = spawn(bin, ["serve", ...this.device, "--no-open", "--port", `${this.port}`, ...this.args], { env: this.env, stdio: ["ignore", log, log] });
    closeSync(log);
    for (let i = 0; i < 400; i++) {
      try { if ((await fetch(`http://127.0.0.1:${this.port}/api/health`)).ok) return; } catch { /* not yet */ }
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    throw new Error("the agent did not start");
  }
  /** The assistant of the panel, with a stand-in for the provider: assistant/tests/fake_provider.py
   * says which words do what. Before start(). False without the packages of assistant/. */
  async assistant(): Promise<boolean> {
    const folder = join(import.meta.dirname, "../../assistant"), packages = join(folder, ".venv");
    if (!existsSync(packages)) return false;
    mkdirSync(join(this.home, "state/assistant"), { recursive: true });
    symlinkSync(packages, join(this.home, "state/assistant/env"));
    const python = join(dirname(bin), "python"), port = await freePort();
    execFileSync(python, ["-c", "from armlab.assistant import setup; setup.mark_installed(setup.source()); setup.save_key('sk-ant-none')"], { env: this.env });
    this.provider = spawn(python, [join(folder, "tests/fake_provider.py"), `${port}`], { stdio: ["ignore", "pipe", "ignore"] });
    await new Promise((resolve) => this.provider!.stdout!.once("data", resolve));
    this.env.ARMLAB_ASSISTANT_URL = `http://127.0.0.1:${port}`;
    return true;
  }
  /** Ends the process of the assistant as a crash would. */
  crashAssistant() { execFileSync("pkill", ["-KILL", "-P", `${this.process!.pid}`, "-f", "arm_lab_assistant"]); }
  signal(name: NodeJS.Signals) { this.process!.kill(name); }
  async kill() {
    const { process } = this;
    if (!process || process.exitCode !== null || process.signalCode !== null) return;
    const gone = new Promise((resolve) => process.once("exit", resolve));
    process.kill("SIGKILL");
    await gone;
  }
  /** A one-time address that pairs a browser, for the panel ("/"), the old one ("/old") or the former address ("/next"). */
  link(path: "/" | "/old" | "/next" = "/") {
    const url = execFileSync(bin, ["panel", "--port", `${this.port}`, "--url"], { env: this.env, encoding: "utf8" }).trim();
    return url.replace(/\/(#pair=)/, `${path}$1`);
  }
  /** A dataset with two cameras, made as in the Python tests. False without LeRobot's packages. */
  dataset(name: string, lengths: number[]): boolean {
    const make = `import sys; from pathlib import Path; from tests.episode_fixture import make_dataset; make_dataset(Path(sys.argv[1]), (${lengths.join(", ")},))`;
    const run = { cwd: join(import.meta.dirname, "../.."), stdio: "ignore" as const };
    const python = join(dirname(bin), "python");
    try { execFileSync(python, ["-c", "import av, pyarrow, pytest"], run); } catch { return false; }
    execFileSync(python, ["-c", make, join(this.home, "data/datasets", name)], run);
    return true;
  }
  /** Whether it simulates an arm. Without MuJoCo a computer without arms gets the demo. */
  simulates(): boolean {
    try { execFileSync(join(dirname(bin), "python"), ["-c", "import mujoco"], { stdio: "ignore" }); return true; } catch { return false; }
  }
  /** A scene of tests/fixtures/scenes, as a file of the user. */
  scene(name: string) {
    mkdirSync(join(this.home, "data/scenes"), { recursive: true });
    copyFileSync(join(import.meta.dirname, "../../tests/fixtures/scenes", `${name}.yaml`), join(this.home, "data/scenes", `${name}.yaml`));
  }
  /** Three made-up trainings with numbers and tries (tests/training_fixture.py). */
  trainings() {
    execFileSync(join(dirname(bin), "python"), ["-m", "tests.training_fixture"], { cwd: join(import.meta.dirname, "../.."), env: this.env, stdio: "ignore" });
  }
  /** Seed a finished job record and optional log file in the temporary agent state. */
  job(record: Record<string, unknown>, log = "") {
    const dir = join(this.home, "state/jobs");
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, `${record.id}.json`), JSON.stringify(record));
    if (log) writeFileSync(join(dir, `${record.id}.log`), log);
  }
  clean() { this.provider?.kill("SIGKILL"); rmSync(this.home, { recursive: true, force: true }); }
}

/** `fault`: what the mock device does wrong. `cameras`: the ones after front. `fresh`:
 * no device yet: the agent runs its simulated arm, and a setup finds made-up arms.
 * `assistant`: the one of the panel is set up (test.use). */
export const test = base.extend<{ agent: Agent; fault: string; cameras: string[]; fresh: boolean; assistant: boolean }>({
  assistant: [false, { option: true }],
  fresh: [false, { option: true }],
  cameras: [[], { option: true }],
  fault: ["", { option: true }],
  agent: async ({ fault, cameras, fresh, assistant }, provide, info) => {
    const agent = new Agent(await freePort(), fault ? ["--mock-fault", fault] : [], cameras, fresh ? ["--mock-setup"] : undefined);
    if (assistant && !(await agent.assistant())) info.skip(true, "needs `uv sync` in assistant/");
    await agent.start();
    await provide(agent);
    await agent.kill();
    if (info.status !== info.expectedStatus && existsSync(agent.log)) {
      writeFileSync(info.outputPath("agent.log"), readFileSync(agent.log));
    }
    agent.clean();
  },
});
/** Said by the browser itself, not by the panel: that a computer without a graphics card draws slowly,
 * and that a page was left before its connection for pictures stood. */
const HARMLESS = /GL Driver Message .*GPU stall|\/ws\/live' failed: WebSocket is closed before the connection is established/;
/** What the page complains about from now on. */
export function problemsOf(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (message) => {
    if (["error", "warning"].includes(message.type()) && !HARMLESS.test(message.text())) problems.push(message.text());
  });
  page.on("pageerror", (error) => problems.push(error.message));
  return problems;
}
export { expect } from "@playwright/test";
