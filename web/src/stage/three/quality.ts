export type Graphics = "auto" | "high" | "low";
export type Level = "high" | "medium" | "low";

export const LEVELS: Record<Level, { shadow: number; pixelRatio: number }> = {
  high: { shadow: 2048, pixelRatio: 2 },
  medium: { shadow: 1024, pixelRatio: 1 },
  low: { shadow: 0, pixelRatio: 0.75 },
};
const SLOW_MS = 40; // drawing aims at 33 ms; browsers that save power give no more than that
const PATIENCE_MS = 3000;
const WAITED_MS = 30; // asked for later than this after the last one: the values were slow, not the drawing
const ENOUGH = 3; // pictures
const PAUSE_MS = 500; // nothing moved in between: says nothing about speed

/** The processor draws, not a graphics card: a virtual machine, a remote desktop, a missing driver. */
export const drawnBySoftware = (name: string) => /swiftshader|llvmpipe|softpipe|software|basic render/i.test(name);
/** The name of the graphics card, or of the program that draws in its place. Empty when the browser hides it. */
export function drawer(gl: WebGLRenderingContext | WebGL2RenderingContext): string {
  const names = gl.getExtension("WEBGL_debug_renderer_info");
  return String((names && gl.getParameter(names.UNMASKED_RENDERER_WEBGL)) || gl.getParameter(gl.RENDERER) || "");
}

/** Steps down when drawing stays slow, never up: it would go back and forth. */
export class Quality {
  level: Level;
  /** Whether the light from all around is worth its time. */
  readonly rich: boolean;
  private since = 0;
  private count = 0;
  private spent = 0;
  private last = -Infinity;
  constructor(private readonly graphics: Graphics, software = false) {
    this.level = graphics === "low" || (graphics === "auto" && software) ? "low" : "high";
    this.rich = !software || this.level === "high";
  }

  private restart(now: number) { this.since = now; this.count = this.spent = 0; }

  /** Call after each picture; `asked` is when it was asked for. True when the level changed. */
  drawn(now: number, asked = this.last): boolean {
    if (now - this.last > PAUSE_MS) this.restart(now);
    else if (asked - this.last < WAITED_MS) { this.count++; this.spent += now - this.last; }
    this.last = now;
    if (this.graphics !== "auto" || this.level === "low" || now - this.since < PATIENCE_MS || this.count < ENOUGH) return false;
    const slow = this.spent / this.count > SLOW_MS;
    this.restart(now);
    if (slow) this.level = this.level === "high" ? "medium" : "low";
    return slow;
  }
}
