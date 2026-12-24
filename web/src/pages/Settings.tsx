import { Monitor, Moon, Sun } from "lucide-react";
import { setPrefs, usePrefs } from "../state/prefs";
import { setTheme, useTheme } from "../state/theme";
import { text } from "../text/en";
import { Panel, Segmented } from "../ui";
import { NotYet } from "./NotYet";
import css from "./Settings.module.css";

export function Settings() {
  const words = text.settings;
  const graphics = usePrefs((prefs) => prefs.graphics);
  return <>
    <div className={css.form}>
      <Panel title={words.appearance}>
        <div><Segmented label={words.theme} value={useTheme()} onChange={setTheme} options={[
          { value: "auto", label: words.themes.auto, icon: Monitor },
          { value: "light", label: words.themes.light, icon: Sun },
          { value: "dark", label: words.themes.dark, icon: Moon }]} /></div>
        <div><Segmented label={words.graphics} value={graphics} onChange={(next) => setPrefs({ graphics: next })} options={[
          { value: "auto", label: words.graphicsLevels.auto }, { value: "high", label: words.graphicsLevels.high },
          { value: "low", label: words.graphicsLevels.low }]} /></div>
      </Panel>
    </div>
    <NotYet page="settings" />
  </>;
}
