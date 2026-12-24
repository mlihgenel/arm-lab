import { useState } from "react";
import { noteTry, WHY, type Result, type Try } from "../../state/rounds";
import { text } from "../../text/en";
import { Button, Dialog, Field } from "../../ui";
import css from "./Round.module.css";

const words = text.round;

/** Why a try did not work: one press. With `known` it corrects a result that was given before. */
export function ResultDialog({ n, attempt, known, over = false, onClose }: { n: number; attempt: string; known?: Try; over?: boolean; onClose: () => void }) {
  const [note, setNote] = useState(known?.note ?? "");
  const [busy, setBusy] = useState(false);
  async function send(result: Result) {
    setBusy(true);
    await noteTry(n, attempt, { ...result, ...(note.trim() && { note: note.trim() }) });
    onClose();
  }
  return (
    <Dialog title={known ? words.fixTitle(n + 1) : words.whyTitle(n + 1)} onClose={onClose}
      actions={<>{!over && <Button variant="quiet" busy={busy} onClick={() => void send({ worked: null })}>{words.noCount}</Button>}
        <Button onClick={onClose}>{text.record.ask.cancel}</Button></>}>
      <div className={css.form}>
        <Field label={words.note}><input type="text" maxLength={500} value={note} onChange={({ target }) => setNote(target.value)} /></Field>
        <div className={css.reasons}>
          {known && <Button busy={busy} onClick={() => void send({ worked: true })}>{text.run.worked}</Button>}
          {WHY.map((why) => <Button key={why} busy={busy} onClick={() => void send({ worked: false, why })}>{words.why[why]}</Button>)}
        </div>
      </div>
    </Dialog>
  );
}
