// How long from the key press until the agent has latched the stop, in both panels, with the arm
// connected and the camera shown. Not part of CI: MEASURE=1 npx playwright test estop-latency
import { expect, test } from "./agent";

test.skip(!process.env.MEASURE, "a measurement, not a check");
const ROUNDS = 10;

for (const panel of ["current", "new"] as const) {
  for (const count of [1, 6]) {
    test(`${panel} panel, ${count} tab(s)`, async ({ context, agent }) => {
      // Six camera streams take all six connections a browser opens to one address, so the request
      // of the current panel never leaves. The new panel has one socket for all its pictures.
      test.fail(panel === "current" && count === 6);
      const tabs = [];
      for (let i = 0; i < count; i++) {
        const page = await context.newPage();
        await page.goto(agent.link(panel === "new" ? "/next" : "/"));
        await page.waitForTimeout(500);
        tabs.push(page);
      }
      const last = tabs.at(-1)!;
      for (const page of tabs) await page.goto(`http://127.0.0.1:${agent.port}${panel === "new" ? "/next#/operate" : "/#/control"}`);
      const first = tabs[0]!; // this one has control
      await first.getByRole("button", { name: "Connect", exact: true }).click();
      await last.waitForTimeout(2500); // connected, pictures and joints arrive
      // The key press and the confirmed answer, read, in the page itself.
      await last.evaluate(() => {
        const w = window as unknown as { took: number[] };
        w.took = [];
        const real = window.fetch;
        let pressed = 0;
        window.addEventListener("keydown", (event) => { if (event.code === "Space") pressed = performance.now(); }, true);
        window.fetch = async (input, init) => {
          const answer = await real(input, init);
          if (String(input).endsWith("/api/estop") && answer.ok) w.took.push(performance.now() - pressed);
          return answer;
        };
      });
      for (let i = 1; i <= ROUNDS; i++) {
        await last.keyboard.press("Space");
        await expect.poll(() => last.evaluate(() => (window as unknown as { took: number[] }).took.length), { timeout: 12_000 }).toBe(i);
        await first.getByRole("button", { name: "Unlock", exact: true }).click();
        await expect(last.getByRole("button", { name: "Unlock", exact: true })).toBeHidden();
      }
      const took = (await last.evaluate(() => (window as unknown as { took: number[] }).took)).sort((a, b) => a - b);
      console.log(`${panel}, ${count} tab(s): median ${took[ROUNDS / 2]!.toFixed(1)} ms, worst ${took.at(-1)!.toFixed(1)} ms`);
    });
  }
}
