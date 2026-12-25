import { useState, type ReactNode } from "react";
import { changedIn, discard, loadSettings, saveFile, saveSection, saveWhy, SECTIONS, useSettings, type Section, type SettingsData } from "../../state/settings";
import { text } from "../../text/en";
import { Button, Panel } from "../../ui";
import css from "./Settings.module.css";

const words = text.settings;
/** What was said about the last change of this part of the page. */
export function Said({ place }: { place: Section | "training" | "trash" }) {
  const said = useSettings((settings) => settings.said);
  if (said?.place !== place) return null;
  return (
    <p role={said.tone === "ok" ? "status" : "alert"} className={said.tone === "ok" ? css.good : css.bad}>{said.text}
      {said.reload && <> <Button size="s" onClick={() => void loadSettings().then((read) => { if (read) useSettings.setState({ said: null }); })}>{words.reload}</Button></>}</p>
  );
}

/** What all settings of a section need, to be said once for them; null where they differ. */
export function sameNeeds(data: SettingsData, section: Section) {
  const [first, ...others] = new Set(SECTIONS[section].map((key) => data.device.fields[key].needs));
  return others.length ? null : first!;
}
/** Settings of the device that are saved together. */
export function DeviceForm({ section, data, operator, hint, children }: { section: Section; data: SettingsData; operator: boolean; hint?: string; children: ReactNode }) {
  const { draft, moved, busy, failed } = useSettings();
  const [round, setRound] = useState(0); // a new one forgets what was typed
  const locks = Object.values(data.device.fields).map(({ locked }) => locked);
  const barred = locks.every(Boolean) ? locks[0]! : null;
  const changed = changedIn(draft, section), needs = sameNeeds(data, section);
  const why = changed.length > 0 ? saveWhy({ data, draft }, section, operator) : null;
  const off = !changed.length || failed || why !== null || busy !== null || changed.some((key) => draft[key] === null);
  return (
    <Panel title={words.sections[section]}>
      <p className={css.hint}>{[hint, words.device, needs && words[needs]].filter(Boolean).join(" ")}</p>
      {data.device.changed_on_disk && <div className={css.note}><p>{words.changedOnDisk}</p><Button size="s" disabled={!operator || failed || barred !== null || busy !== null} onClick={() => void saveFile(section)}>{words.useFile}</Button></div>}
      {(barred || !operator) && <p className={css.note}>{barred ?? text.why.control}</p>}
      <fieldset key={round} className={css.fields} disabled={!operator || barred !== null || busy !== null}>{children}</fieldset>
      {moved.some((key) => changed.includes(key as never)) && <p role="status" className={css.note}>{words.moved(moved.filter((key) => changed.includes(key as never)).map((key) => words.keys[key]).join(", "))}</p>}
      <div className={css.save}>
        <Button variant={off ? "default" : "primary"} disabled={off} onClick={() => void saveSection(section)}>{busy === section ? words.saving : words.save}</Button>
        {changed.length > 0 && <Button variant="quiet" disabled={busy !== null} onClick={() => { discard(section); setRound(round + 1); }}>{words.discard}</Button>}
        {why && !barred && operator && <p className={css.hint}>{why}</p>}
        <Said place={section} />
      </div>
    </Panel>
  );
}
