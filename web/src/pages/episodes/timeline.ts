export interface Moment { frame: number; playing: boolean; rate: number }

const LONGEST_STEP_MS = 100; // after a pause of the browser it goes on from where it was
const FAR_S = 0.15; // a camera this far from the first one jumps to it; a nearer one catches up
const CATCH_UP = 0.25;

/** The one time of an episode. The first video that plays gives it, and the other videos, the arm
 * and the charts follow. Without a video it is a clock of its own. */
export class Timeline {
  now: Moment = { frame: 0, playing: false, rate: 1 };
  private at = 0; // seconds
  private last = 0;
  private drawn = 0;
  private leader: HTMLVideoElement | undefined; // the video that gives the time
  private readonly videos: HTMLVideoElement[] = [];
  private readonly listeners = new Set<() => void>();

  constructor(readonly frames: number, readonly fps: number) {}

  readonly subscribe = (tell: () => void) => {
    this.listeners.add(tell);
    return () => { this.listeners.delete(tell); };
  };
  private set(change: Partial<Moment>) {
    const next = { ...this.now, ...change };
    if (next.frame === this.now.frame && next.playing === this.now.playing && next.rate === this.now.rate) return;
    this.now = next;
    for (const tell of this.listeners) tell();
  }

  /** A video that is ready joins at the moment that is shown. */
  follow(video: HTMLVideoElement): () => void {
    this.videos.push(video);
    video.playbackRate = this.now.rate;
    video.currentTime = this.at;
    if (this.now.playing) this.start(video);
    return () => {
      this.videos.splice(this.videos.indexOf(video), 1);
      video.pause();
    };
  }
  private start(video: HTMLVideoElement) {
    video.play().catch(() => { /* the clock goes on without it */ });
  }

  play() {
    if (this.now.playing) return;
    if (this.now.frame >= this.frames - 1) this.seek(0);
    this.set({ playing: true });
    this.last = performance.now();
    this.videos.forEach((video) => this.start(video));
    this.drawn = requestAnimationFrame(this.tick);
  }
  pause() {
    cancelAnimationFrame(this.drawn);
    this.videos.forEach((video) => video.pause());
    this.set({ playing: false });
    this.seek(this.now.frame); // all of them on the same frame
  }
  toggle() { if (this.now.playing) this.pause(); else this.play(); }

  seek(frame: number) {
    const wanted = Math.min(this.frames - 1, Math.max(0, Math.round(frame)));
    this.at = (wanted + 0.5) / this.fps; // the middle of the frame: rounding cannot give its neighbour
    for (const video of this.videos) video.currentTime = this.at;
    this.set({ frame: wanted });
  }
  setRate(rate: number) {
    for (const video of this.videos) video.playbackRate = rate;
    this.set({ rate });
  }
  close() {
    cancelAnimationFrame(this.drawn);
    this.videos.forEach((video) => video.pause());
    this.now = { ...this.now, playing: false };
  }

  private readonly tick = (now: number) => {
    const { rate } = this.now;
    const step = Math.min(LONGEST_STEP_MS, Math.max(0, now - this.last)) / 1000;
    this.last = now;
    const playing = this.videos.filter((video) => !video.paused && !video.ended && !video.error && video.readyState > 0);
    const first = playing.shift();
    if (first && first.playbackRate !== rate) first.playbackRate = rate; // it may have been catching up
    // The one before it ended, failed or left: this one goes on from there, and never back.
    if (first && first !== this.leader && first.currentTime < this.at - 0.5 / this.fps) first.currentTime = this.at;
    this.leader = first;
    this.at = first ? first.currentTime : this.at + step * rate;
    for (const video of playing) {
      const behind = this.at - video.currentTime;
      const speed = Math.abs(behind) < 0.5 / this.fps ? rate : rate * (1 + Math.sign(behind) * CATCH_UP);
      if (Math.abs(behind) > FAR_S && !video.seeking) video.currentTime = this.at;
      else if (video.playbackRate !== speed) video.playbackRate = speed;
    }
    const frame = Math.min(this.frames - 1, Math.floor(this.at * this.fps + 1e-3));
    this.set({ frame });
    if (frame >= this.frames - 1) this.pause();
    else this.drawn = requestAnimationFrame(this.tick);
  };
}
