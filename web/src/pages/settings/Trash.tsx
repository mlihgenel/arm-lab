import { Trash2, Undo2 } from "lucide-react";
import { useState } from "react";
import { formatBytes, formatDay } from "../../state/datasetRules";
import { emptyTrash, restoreEntry, useSettings, type SettingsData, type TrashEntry } from "../../state/settings";
import { text } from "../../text/en";
import { Button, Dialog, Panel } from "../../ui";
import { Said } from "./SaveBar";
import css from "./Settings.module.css";

const words = text.settings;
const size = (rows: TrashEntry[]) => formatBytes(rows.reduce((sum, { bytes }) => sum + bytes, 0));
export function Trash({ data, operator }: { data: SettingsData; operator: boolean }) {
  const busy = useSettings((settings) => settings.busy);
  const [asked, setAsked] = useState<{ rows: TrashEntry[]; root: string } | null>(null); // exactly these, also when the trash changes meanwhile
  const { trash, root } = data.storage, off = !operator || busy !== null;
  return (
    <Panel title={words.trash} actions={trash.length > 0 && <Button size="s" icon={Trash2} disabled={off} onClick={() => setAsked({ rows: trash, root })}>{words.empty}</Button>}>
      <p className={css.hint}>{trash.length ? words.trashHint : words.trashEmpty}</p>
      {trash.length > 0 && <ul className={css.list}>{trash.map((row) => (
        <li key={row.entry}><span>{row.name}<br /><span className={css.hint}>{words.deleted(formatDay(row.deleted_at), formatBytes(row.bytes))}</span></span>
          <Button size="s" icon={Undo2} disabled={off} aria-label={`${words.restore}: ${row.name}`} onClick={() => void restoreEntry(row, root)}>{words.restore}</Button></li>))}</ul>}
      <Said place="trash" />
      {asked && (
        <Dialog title={words.emptyTitle(asked.rows.length)} onClose={() => setAsked(null)} actions={<><Button onClick={() => setAsked(null)}>{words.cancel}</Button>
          <Button variant="danger" disabled={off} onClick={() => { void emptyTrash(asked.rows, asked.root); setAsked(null); }}>{words.emptyYes}</Button></>}>
          <p>{words.emptyText(size(asked.rows))}</p>
          <ul>{asked.rows.map(({ entry, name, bytes }) => <li key={entry}>{`${name} (${formatBytes(bytes)})`}</li>)}</ul>
        </Dialog>
      )}
    </Panel>
  );
}
