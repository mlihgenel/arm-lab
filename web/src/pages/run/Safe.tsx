import { useEffect } from "react";
import { text } from "../../text/en";
import { Button, Dialog } from "../../ui";

/** Asked before the model moves the arm for the first time. It goes when that step is over. */
export function Safe({ over, onYes, onClose }: { over: boolean; onYes: () => void; onClose: () => void }) {
  useEffect(() => { if (over) onClose(); }, [over, onClose]);
  return (
    <Dialog title={text.run.safeTitle} onClose={onClose} actions={<>
      <Button onClick={onClose}>{text.record.ask.cancel}</Button>
      <Button variant="primary" onClick={onYes}>{text.run.safeYes}</Button></>}>{text.run.safe}</Dialog>
  );
}
