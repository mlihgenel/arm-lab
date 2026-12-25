/** The words of the episode viewer. */
export const episodes = {
  title: (number: number) => `Episode ${number}`,
  list: "Episodes", datasets: "Datasets", dataset: "Dataset",
  before: "Previous episode", after: "Next episode",
  loading: "Reading the episodes…", reading: "Reading the joint values…",
  failed: "The episodes cannot be shown", again: "Try again",
  missing: (number: string) => `There is no episode ${number}.`,
  none: "This dataset has no episode.",
  preparing: "Preparing the video…", unplayable: "This browser cannot play the video.", noCamera: "Recorded without a camera.",
  other: "Recorded with other joints than this arm has.",
  play: "Play", pause: "Pause", time: "Time", speed: "Speed", rate: (rate: number) => `${rate}×`,
  at: (now: number, end: number) => `${now.toFixed(2)} / ${end.toFixed(2)} s`,
  seconds: (seconds: number) => `${seconds.toFixed(1)} s`,
  command: "Command", measured: "Measured", arm: "3D view",
  keys: "K plays, ← → one frame, with Shift one second, ↑ ↓ another episode",
  unknown: "This dataset does not say how well its episodes were recorded.",
  short: { timing: "Timing", arm_still: "Arm still", gripper_still: "Gripper still", missing_file: "File missing" },
  long: {
    timing: "Some frames came late or are missing.", arm_still: "The arm never moved.",
    gripper_still: "The gripper never moved.", missing_file: "A data or video file of this episode is missing.",
  },
  success: "In the bin", failure: "Not in the bin",
};
