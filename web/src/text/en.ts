// Every word of the panel. Components have no text of their own.
export const text = {
  title: "arm-lab",
  pages: {
    home: "Home", operate: "Operate", record: "Record", run: "Run", datasets: "Datasets",
    training: "Training", scenes: "Scenes", activity: "Activity", diagnostics: "Diagnostics", settings: "Settings",
  },
  nav: "Pages",
  states: {
    DISCONNECTED: "Not connected", CONNECTING: "Connecting", IDLE: "Connected", TELEOP: "Teleop",
    RECORDING: "Recording", RESETTING: "Between episodes", SAVING: "Saving", REPLAY: "Replay",
    PARKING: "Parking", POLICY: "Model running", ERROR: "Error", ESTOP: "Emergency stop",
  } as Record<string, string>,
  estop: {
    label: "E-STOP", sending: "Sending…", confirmed: "Stopped",
    failed: "Not confirmed: press again or cut the power",
    title: "Emergency stop (Space)",
  },
  link: { connecting: "Connecting…", lost: "Connection lost, reconnecting…" },
  control: {
    have: "You have control", other: "Another tab has control", free: "Nobody has control",
    take: "Take control", release: "Release control",
  },
  banner: {
    lost: "Connection lost, reconnecting. Buttons that move the arm are off. E-STOP still tries to reach the agent.",
    estop: "Emergency stop is on. The arm does not move until you unlock it.",
    unlock: "Unlock", unlockWhy: "Take control to unlock.",
    stale: "The control worker does not answer. The arm cannot be moved. Restart the agent.",
    error: "The arm reported a problem.",
    setup: "Setup is running. Finish it in the current panel.",
    version: "The panel and the agent are different versions. Reload the page.",
    updated: "The panel was updated. Reload the page to go on. If this tab has control, the arm stops.",
    reload: "Reload",
  },
  hints: {
    port_swap: "The ports may be swapped: check them in Diagnostics.",
    calib_mismatch: "The calibration file does not match the motors.",
    undervolt: "The supply voltage is low: check the power adapter.",
    overtemp: "A servo is too hot. Let the arm cool down before you move it again.",
    link_lost: "The arm stopped answering: check its cable and power.",
    sim_lost: "The simulation stopped.",
    save_failed: "Writing the dataset failed: check the free disk space.",
  } as Record<string, string>,
  access: {
    opening: "Opening the panel…",
    refusedTitle: "This tab is not paired with the agent",
    refused: "The link was used before, or the agent was restarted. For a new link, run this on the computer where you started the panel:",
    command: "armlab panel",
    remote: "For a remote robot, run armlab connect again.",
    noStop: "This tab cannot stop the arm. Use another open tab, or cut the power.",
    unreachableTitle: "The agent does not answer",
    unreachable: "Check that it is running, then reload this page.",
  },
  current: {
    open: "Current panel", ask: "Open the current panel?",
    warning: "This reloads the page and stops the arm.", go: "Open current panel", stay: "Stay here",
  },
  stage: { hide: "Hide panel", show: "Show panel", cameras: "Cameras", dock: "Controls", side: "Details" },
  empty: {
    title: (page: string) => `${page} is not here yet`,
    text: "This is the new panel, and it grows page by page. Until this page is ready, use the current panel.",
  },
  settings: { appearance: "Appearance", theme: "Theme", themes: { auto: "System", light: "Light", dark: "Dark" } },
  ui: {
    close: "Close", dismiss: "Dismiss", ready: "Ready", notReady: "Not ready",
    range: (min: number, max: number) => `Enter a number from ${min} to ${max}.`,
  },
  errors: {
    net: "The agent did not answer.",
    unknown: "The result is not known. Look at the arm before you try again.",
  },
};
