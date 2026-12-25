import { FolderOpen, Plus, X } from "lucide-react";
import { useEffect, useState } from "react";
import { formatBytes } from "../../state/datasetRules";
import { usePanel } from "../../state/panel";
import { loadDatasets, useRecording } from "../../state/recording";
import { change, sectionOf, useSettings, type Key, type SettingsData, type Values } from "../../state/settings";
import { text } from "../../text/en";
import { Button, Field, NumberField } from "../../ui";
import { FolderPicker } from "./FolderPicker";
import { DeviceForm, sameNeeds } from "./SaveBar";
import css from "./Settings.module.css";
import { Trash } from "./Trash";

const words = text.settings;
export interface Part { data: SettingsData; operator: boolean }
/** The value as it is changed here, else as it is saved; and when a new one is used. */
function useValue({ data }: Part) {
  const draft = useSettings((settings) => settings.draft);
  return {
    value: <K extends Key>(key: K) => (key in draft ? draft[key] : data.device.values[key]) as Values[K] | null,
    when: (key: Key, more = "") => [more, sameNeeds(data, sectionOf(key)) ? "" : words[data.device.fields[key].needs]].filter(Boolean).join(" ") || undefined,
    changed: (key: Key) => key in draft,
  };
}

export function Storage(part: Part) {
  const { data, operator } = part, { value, when, changed } = useValue(part);
  const link = usePanel((panel) => panel.link);
  const { datasets, datasetsLoaded, datasetsError } = useRecording();
  const [picking, setPicking] = useState<"write" | "read" | null>(null);
  useEffect(() => { if (link === "open") void loadDatasets(); }, [link]);
  const folder = value("datasets.write_root")!, more = value("datasets.read_roots")!;
  const here = datasetsLoaded && !datasetsError ? datasets.filter((row) => row.root_kind === "write" && !row.linked).length : null;
  const pick = (path: string) => {
    if (picking === "write") change("datasets.write_root", path);
    else if (!more.includes(path)) change("datasets.read_roots", [...more, path]);
    setPicking(null);
  };
  return <>
    <DeviceForm section="storage" data={data} operator={operator}>
      <div className={css.group}>
        <h3>{words.folder}</h3>
        <div className={css.row}><span className={css.path}>{folder}</span><Button size="s" icon={FolderOpen} aria-label={`${words.folder}: ${words.choose}`} onClick={() => setPicking("write")}>{words.choose}</Button></div>
        <p className={css.hint}>{[!changed("datasets.write_root") && data.storage.free_bytes !== null ? `${words.free(formatBytes(data.storage.free_bytes))}.` : "", when("datasets.write_root")].filter(Boolean).join(" ")}</p>
        {changed("datasets.write_root") && <p className={css.note}>{words.folderMoves(here)}</p>}
      </div>
      <div className={css.group}>
        <h3>{words.extra}</h3>
        <p className={css.hint}>{when("datasets.read_roots", words.extraHint)}</p>
        {more.length > 0 ? <ul className={css.list}>{more.map((path) => (
          <li key={path}><span className={css.path}>{path}</span><Button size="s" variant="quiet" icon={X} aria-label={words.remove(path)} onClick={() => change("datasets.read_roots", more.filter((one) => one !== path))} /></li>))}</ul>
          : <p className={css.hint}>{words.none}</p>}
        <div><Button size="s" icon={Plus} onClick={() => setPicking("read")}>{words.add}</Button></div>
      </div>
    </DeviceForm>
    <Trash data={data} operator={operator} />
    {picking && <FolderPicker from={picking === "write" ? folder : ""} operator={operator} onPick={pick} onClose={() => setPicking(null)} />}
  </>;
}

/** Rates that the control loop can keep: whole parts of its own. */
export const rates = (loop: number, now: number) => Array.from({ length: Math.floor(loop) }, (_, n) => n + 1).filter((hz) => loop % hz === 0 && (hz >= 5 || hz === now));
export function Recording(part: Part) {
  const { data, operator } = part, { value, when, changed } = useValue(part);
  const saved = data.device.values["loop.record_hz"];
  return (
    <DeviceForm section="recording" data={data} operator={operator}>
      <Field label={words.rate} hint={when("loop.record_hz")}>
        <select value={value("loop.record_hz")!} onChange={({ target }) => change("loop.record_hz", Number(target.value))}>
          {rates(data.device.teleop_hz, saved).map((hz) => <option key={hz} value={hz}>{hz}</option>)}
        </select></Field>
      {changed("loop.record_hz") && <p className={css.note}>{words.rateNote(saved)}</p>}
      <label className={css.check}>
        <input type="checkbox" checked={value("record.streaming_encode")!} onChange={({ target }) => change("record.streaming_encode", target.checked)} />
        <span>{words.streaming}<small>{when("record.streaming_encode", words.streamingHint)}</small></span></label>
      {data.device.vcodec && <p className={css.hint}>{`${words.codec}: ${data.device.vcodec}`}</p>}
    </DeviceForm>
  );
}

const WIDTHS = [320, 640];
export function Picture(part: Part) {
  const { data, operator } = part, { value, when } = useValue(part);
  const saved = data.device.values["preview.width"];
  return (
    <DeviceForm section="picture" data={data} operator={operator} hint={words.pictureHint}>
      <NumberField label={words.previewFps} value={value("preview.fps")} min={1} max={60} hint={when("preview.fps")} onChange={(fps) => change("preview.fps", fps)} />
      <Field label={words.previewWidth} hint={when("preview.width")}>
        <select value={value("preview.width")!} onChange={({ target }) => change("preview.width", Number(target.value))}>
          {[...new Set([...WIDTHS, saved])].sort((a, b) => a - b).map((width) => <option key={width} value={width}>{`${width} px`}</option>)}
        </select></Field>
      <NumberField label={words.previewQuality} value={value("preview.quality")} min={10} max={100} whole hint={when("preview.quality", words.previewQualityHint)} onChange={(quality) => change("preview.quality", quality)} />
      <Field label={words.during} hint={when("preview.during_recording")}>
        <select value={value("preview.during_recording")!} onChange={({ target }) => change("preview.during_recording", target.value)}>
          {Object.entries(words.modes).map(([mode, label]) => <option key={mode} value={mode}>{label}</option>)}
        </select></Field>
    </DeviceForm>
  );
}
