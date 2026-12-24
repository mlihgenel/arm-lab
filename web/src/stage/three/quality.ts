export type Graphics = "auto" | "high" | "low";
export type Level = "high" | "medium" | "low";

export const LEVELS: Record<Level, { shadow: number; pixelRatio: number }> = {
  high: { shadow: 2048, pixelRatio: 2 },
  medium: { shadow: 1024, pixelRatio: 1 },
  low: { shadow: 0, pixelRatio: 0.75 },
};
const SLOW_MS = 40; // drawing aims at 33 ms; browsers that save power give no more than that
const PATIENCE_MS = 3000;
const PAUSE_MS = 500; // nothing moved in between: says nothing about speed

/** Steps down when drawing stays slow, never up: it would go back and forth. */
export class Quality {
  level: Level;
  private since = 0;
  private count = 0;
  private last = -Infinity;
  constructor(private readonly graphics: Graphics) { this.level = graphics === "low" ? "low" : "high"; }

  /** Call after each picture. True when the level changed. */
  drawn(now: number): boolean {
    if (now - this.last > PAUSE_MS) { this.since = now; this.count = 0; } else this.count++;
    this.last = now;
    if (this.graphics !== "auto" || this.level === "low" || now - this.since < PATIENCE_MS) return false;
    const slow = (now - this.since) / this.count > SLOW_MS;
    this.since = now;
    this.count = 0;
    if (slow) this.level = this.level === "high" ? "medium" : "low";
    return slow;
  }
}
