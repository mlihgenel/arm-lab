/** What the drawn arm does on Home to greet. Only the picture: nothing here reaches an arm. Poses are in
 * the order and the units of the joints (degrees; the gripper in percent, 100 is open). */
export type Pose = readonly number[];
export const GREETING: Pose = [-20, -24, 22, 38, 0, 48];

/** From one pose to the next, each with the seconds it takes. All end where they can be repeated. */
export const MOTIONS = {
  wave: [
    [0.9, [-20, -72, 88, -72, 0, 70]], [0.35, [2, -72, 88, -72, -16, 70]], [0.45, [-42, -72, 88, -72, 16, 70]], [0.45, [2, -72, 88, -72, -16, 70]],
    [0.45, [-42, -72, 88, -72, 16, 70]], [0.35, [-20, -72, 88, -72, 0, 70]], [1.1, GREETING],
  ],
  bow: [[0.7, [-20, -42, 40, 10, 0, 20]], [1, [-20, 2, 14, 62, 0, 20]], [0.5, [-20, 2, 14, 62, 0, 20]], [1.1, GREETING]],
  look: [
    [1, [-70, -45, 65, -10, 0, 30]], [0.4, [-70, -45, 65, -10, 24, 30]], [0.4, [-70, -45, 65, -26, -18, 30]], [1.4, [40, -45, 65, -10, 0, 30]],
    [0.4, [40, -45, 65, -10, -24, 30]], [0.4, [40, -45, 65, -26, 18, 30]], [1.1, GREETING],
  ],
  pick: [
    [0.8, [-45, -20, 8, 66, 0, 90]], [0.7, [-45, 8, 10, 62, 0, 90]], [0.5, [-45, 8, 10, 62, 0, 12]], [0.8, [-45, -20, 8, 70, 0, 12]], [0.9, [20, -20, 8, 70, 0, 12]],
    [0.7, [20, 8, 10, 62, 0, 12]], [0.5, [20, 8, 10, 62, 0, 90]], [0.7, [20, -20, 8, 60, 0, 70]], [1, GREETING],
  ],
  dance: [
    [0.6, [-45, -60, 85, -30, -20, 70]], [0.45, [5, -30, 45, 0, 20, 20]], [0.45, [-45, -60, 85, -30, -20, 70]], [0.45, [5, -30, 45, 0, 20, 20]],
    [0.5, [-20, -70, 88, -60, 28, 70]], [0.45, [-20, -30, 50, -20, -28, 20]], [0.45, [-20, -70, 88, -60, 28, 70]], [0.45, [-20, -30, 50, -20, 0, 70]], [1, GREETING],
  ],
} as const satisfies Record<string, readonly (readonly [seconds: number, pose: Pose])[]>;
export type MotionName = keyof typeof MOTIONS;

// The slow movement: how far each joint goes to both sides, and in how many seconds there and back.
const SWAY: readonly (readonly [far: number, seconds: number])[] = [[10, 13], [4, 9], [5, 11], [7, 7.5], [10, 17], [14, 6]];
const LONGEST_S = 0.1; // between two pictures; a hidden tab draws none, and the arm waits there
const soft = (part: number) => part * part * (3 - 2 * part);

export class Player {
  idle = false;
  playing: MotionName | null = null;
  pose: number[] = [...GREETING];
  private last: number | null = null;
  private swayed = 0; // seconds of the slow movement
  private index = 0;
  private spent = 0; // seconds of the step from `from`
  private from: number[] = [...GREETING];

  play(name: MotionName) { this.playing = name; this.index = this.spent = 0; this.from = [...this.pose]; }
  /** Stands as in the beginning. */
  reset() { this.playing = null; this.swayed = 0; this.last = null; this.pose = [...GREETING]; }

  /** To this moment (in milliseconds). True while there is more to come. */
  step(now: number): boolean {
    const passed = this.last === null ? 0 : Math.min(LONGEST_S, Math.max(0, now - this.last) / 1000);
    this.last = now;
    if (this.playing) this.advance(MOTIONS[this.playing], passed);
    else if (this.idle) {
      this.swayed += passed;
      this.pose = GREETING.map((value, i) => value + SWAY[i]![0] * Math.sin((2 * Math.PI * this.swayed) / SWAY[i]![1]));
    }
    return this.playing !== null || this.idle;
  }
  private advance(steps: readonly (readonly [number, Pose])[], passed: number) {
    this.spent += passed;
    while (this.spent >= steps[this.index]![0]) {
      const [seconds, there] = steps[this.index]!;
      this.spent -= seconds;
      this.from = [...there];
      if (++this.index < steps.length) continue;
      this.playing = null;
      this.swayed = 0;
      this.pose = [...there];
      return;
    }
    const [seconds, there] = steps[this.index]!;
    const part = soft(this.spent / seconds);
    this.pose = there.map((value, i) => this.from[i]! + (value - this.from[i]!) * part);
  }
}
