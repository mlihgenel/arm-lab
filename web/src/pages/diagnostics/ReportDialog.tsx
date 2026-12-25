import { useRef, useState } from "react";
import { text } from "../../text/en";
import { Button, Dialog } from "../../ui";
import css from "./Diagnostics.module.css";

const words = text.diagnostics.report;
/** Shows what is about to be given away; only the person sends it. */
export function ReportDialog({ said, onClose }: { said: string; onClose: () => void }) {
  const field = useRef<HTMLTextAreaElement>(null);
  const [copied, setCopied] = useState<boolean | null>(null);
  const copy = async () => { try { await navigator.clipboard.writeText(said); setCopied(true); } catch { setCopied(false); field.current?.select(); } };
  return (
    <Dialog title={words.title} onClose={onClose} actions={<><Button onClick={onClose}>{words.close}</Button><Button variant="primary" onClick={() => void copy()}>{copied ? words.copied : words.copy}</Button></>}>
      <p>{words.hint}</p>
      <textarea ref={field} className={css.report} aria-label={words.title} readOnly value={said} rows={14} />
      {copied === false && <p role="alert">{words.manual}</p>}
    </Dialog>
  );
}
