import { launcherUrl } from "../api/session";
import { switching } from "../state/arm";
import { usePanel } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";

const words = text.changeDevice;

/** Back to the device list of `armlab open`. Leaving a connected arm behind is not offered. */
export function ChangeDevice() {
  const url = launcherUrl();
  const why = usePanel(({ link, status }) => (link !== "open" || !status || status.mode === "setup" ? ""
    : status.transitioning || switching(status) ? words.wait : status.state === "DISCONNECTED" ? "" : words.disconnect));
  if (!url) return <p>{words.other}<br /><code>armlab open --choose</code></p>;
  return why ? <Button why={why}>{words.go}</Button> : <p><a href={url}>{words.go}</a></p>;
}
