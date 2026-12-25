import { Monitor, Moon, Sun } from "lucide-react";
import { setPrefs, usePrefs } from "../../state/prefs";
import { setSound, useSound } from "../../state/sounds";
import { setTheme, useTheme } from "../../state/theme";
import { text } from "../../text/en";
import { Panel, Segmented } from "../../ui";
import css from "./Settings.module.css";

const words = text.settings;
export function General() {
  const { graphics, start } = usePrefs();
  const sound = useSound((one) => one.on);
  return (
    <Panel title={words.sections.general}>
      <p className={css.hint}>{words.browser}</p>
      <div className={css.group}><h3>{words.theme}</h3><Segmented label={words.theme} value={useTheme()} onChange={setTheme} options={[
        { value: "auto", label: words.themes.auto, icon: Monitor }, { value: "light", label: words.themes.light, icon: Sun }, { value: "dark", label: words.themes.dark, icon: Moon }]} /></div>
      <div className={css.group}><h3>{words.graphics}</h3><Segmented label={words.graphics} value={graphics} onChange={(next) => setPrefs({ graphics: next })} options={[
        { value: "auto", label: words.graphicsLevels.auto }, { value: "high", label: words.graphicsLevels.high }, { value: "low", label: words.graphicsLevels.low }]} /></div>
      <div className={css.group}><h3>{words.sounds}</h3><Segmented label={words.sounds} value={sound ? "on" : "off"} onChange={(next) => setSound(next === "on")} options={[
        { value: "on", label: words.soundsOn }, { value: "off", label: words.soundsOff }]} /></div>
      <div className={css.group}><h3>{words.start}</h3><Segmented label={words.start} value={start} onChange={(next) => setPrefs({ start: next })} options={[
        { value: "home", label: words.starts.home }, { value: "operate", label: words.starts.operate }]} />
        <p className={css.hint}>{words.startHint}</p></div>
    </Panel>
  );
}
